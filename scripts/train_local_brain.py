"""CF-072: validate measured training exports, then optionally train local LoRA adapters.

Import/export is a separate step. No automatic download, provider dispatch, synthetic
preference generation, runtime calibration, or Ollama base-only export occurs here.
"""

from __future__ import annotations

import argparse
import gc
import importlib.metadata
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from computeflow.research.brain_dataset import (
    PIPELINE_VERSION,
    RECOMMENDED_OPENSOURCE_DATASETS,
    action_identity,
    file_sha256,
    normalize_record,
    prompt_hash,
    required_text,
    template_hash,
)


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _messages(messages: list, roles: list[str]) -> None:
    if not isinstance(messages, list) or len(messages) != len(roles):
        raise ValueError("Malformed conversation")
    for message, role in zip(messages, roles, strict=True):
        if set(message) != {"role", "content"} or message["role"] != role:
            raise ValueError("Invalid conversation roles/fields")
        required_text(message["content"], "message content")


def validate_dataset(dataset_dir: Path, *, run_dpo: bool = False) -> dict:
    """Offline preflight: verify hashes, examples, known objectives and split isolation."""
    manifest = json.loads((dataset_dir / "dataset_manifest.json").read_text())
    if manifest.get("dataset_version") != PIPELINE_VERSION:
        raise ValueError("Legacy/unverified training export; prepare brain-training-v2 data")
    if manifest.get("objective") not in {"routing", "decomposition"}:
        raise ValueError("Unknown training objective")
    expected = {
        f"{kind}_{split}.jsonl"
        for kind in ("sft", "dpo")
        for split in ("train", "calibration", "development")
    }
    if set(manifest.get("files", {})) != expected:
        raise ValueError("Incomplete or unexpected export file set")
    seen_prompt, seen_template = {}, {}
    for split in ("train", "calibration", "development"):
        stats = manifest["splits"][split]
        for kind, count_key in (("sft", "sft_examples"), ("dpo", "dpo_pairs")):
            filename = f"{kind}_{split}.jsonl"
            file = dataset_dir / filename
            if file.is_symlink() or file_sha256(file) != manifest["files"][filename]:
                raise ValueError("Training file SHA-256 mismatch")
            rows = _rows(file)
            if len(rows) != stats[count_key] or (kind == "sft" and not rows):
                raise ValueError("Training example count mismatch or empty split")
            if run_dpo and split in {"train", "development"} and kind == "dpo" and not rows:
                raise ValueError(
                    "DPO requested without measured train/development preference pairs"
                )
            for row in rows:
                if kind == "sft":
                    if set(row) != {"messages"}:
                        raise ValueError("Unexpected SFT fields")
                    _messages(row["messages"], ["system", "user", "assistant"])
                    prompt, completions = row["messages"][:2], [row["messages"][2:]]
                else:
                    if set(row) != {"prompt", "chosen", "rejected"}:
                        raise ValueError("Unexpected DPO fields")
                    prompt, completions = row["prompt"], [row["chosen"], row["rejected"]]
                    _messages(prompt, ["system", "user"])
                    for completion in completions:
                        _messages(completion, ["assistant"])
                    if row["chosen"] == row["rejected"]:
                        raise ValueError("Identical preference alternatives")
                public = json.loads(prompt[1]["content"])
                request = required_text(public.get("request"), "request")
                keys = (
                    {"request", "candidate_actions"}
                    if manifest["objective"] == "routing"
                    else {"request"}
                )
                if set(public) != keys:
                    raise ValueError("Unexpected prompt fields; scores/answers are forbidden")
                for key, seen in (
                    (prompt_hash(request), seen_prompt),
                    (template_hash(request), seen_template),
                ):
                    if key in seen and seen[key] != split:
                        raise ValueError("Cross-split prompt/template overlap")
                    seen[key] = split
                for completion in completions:
                    target = json.loads(completion[0]["content"])
                    if manifest["objective"] == "routing":
                        candidates = public["candidate_actions"]
                        if len(candidates) < 2 or any(action_identity(c) != c for c in candidates):
                            raise ValueError("Invalid candidate actions")
                        if action_identity(target) != target or target not in candidates:
                            raise ValueError("Target action is outside the candidate fleet")
                    else:
                        if set(target) != {"subtasks"} or not target["subtasks"]:
                            raise ValueError("Invalid decomposition target")
                        checked = normalize_record(
                            {"task_id": "preflight", "split": "train", "prompt": request, **target},
                            {
                                "source_id": "preflight",
                                "dataset": "preflight",
                                "payload_sha256": "preflight",
                                "objective": "decomposition",
                            },
                        )
                        if checked["subtasks"] != target["subtasks"]:
                            raise ValueError("Unexpected decomposition annotation fields")
    if run_dpo and manifest["objective"] != "routing":
        raise ValueError("No measured decomposition preferences; use SFT only")
    return manifest


def validate_environment() -> dict[str, str]:
    receipt = json.loads((REPO_ROOT / "docs/training/SOURCES_2026-11-09.json").read_text())
    versions = {}
    for package in receipt["packages"]:
        try:
            installed = importlib.metadata.version(package["name"])
        except importlib.metadata.PackageNotFoundError as exc:
            raise ValueError(
                "Missing training environment; run uv sync --project training --locked"
            ) from exc
        if installed != package["version"]:
            raise ValueError(f"Training version mismatch: {package['name']}; use the training lock")
        versions[package["name"]] = installed
    return versions


def validate_model_source(path: Path) -> dict:
    source = json.loads(path.read_text())
    for key in (
        "model_id",
        "revision",
        "origin",
        "license",
        "verified_date",
        "selection_rationale",
    ):
        required_text(source.get(key), key)
    if not re.fullmatch(r"[a-f0-9]{40}", source["revision"]):
        raise ValueError("Base model requires an exact Hub commit revision")
    return source


def check_sequence_lengths(tokenizer, dataset_dir: Path, max_length: int, run_dpo: bool) -> None:
    """Reject truncation of prompts/labels before optimization begins."""
    if not tokenizer.chat_template:
        raise ValueError("A reviewed model chat template is required")
    for split in ("train", "development"):
        for kind in ("sft", "dpo") if run_dpo else ("sft",):
            for row in _rows(dataset_dir / f"{kind}_{split}.jsonl"):
                conversations = (
                    [row["messages"]]
                    if kind == "sft"
                    else [row["prompt"] + row[key] for key in ("chosen", "rejected")]
                )
                for messages in conversations:
                    tokens = tokenizer.apply_chat_template(
                        messages, tokenize=True, add_generation_prompt=False
                    )
                    if len(tokens) + 16 > max_length:
                        raise ValueError(
                            "Example exceeds max_length; increase it or curate a new revision"
                        )


def run_lora_sft_and_dpo(
    dataset_dir: Path,
    output_model_dir: Path,
    model_source: dict,
    *,
    epochs: int = 1,
    batch_size: int = 1,
    learning_rate: float = 2e-4,
    lora_r: int = 16,
    lora_alpha: int = 32,
    run_dpo: bool = False,
    max_length: int = 2048,
    max_steps: int = -1,
    seed: int = 42,
    force_cpu: bool = False,
    logging_steps: int = 10,
    eval_steps: int | None = None,
    callbacks: list | None = None,
    environment_lock: Path | None = None,
    gradient_checkpointing: bool = False,
) -> dict:
    manifest = validate_dataset(dataset_dir, run_dpo=run_dpo)
    versions = validate_environment()
    if epochs < 1 or batch_size < 1 or max_length < 64 or max_steps == 0 or max_steps < -1:
        raise ValueError("Invalid training limits")
    if logging_steps < 1 or (eval_steps is not None and eval_steps < 1):
        raise ValueError("Logging/evaluation intervals must be positive")
    if output_model_dir.exists():
        raise FileExistsError("Use a new model output directory; existing training is preserved")
    import torch
    from datasets import Dataset
    from peft import LoraConfig, PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainerCallback, set_seed
    from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer

    set_seed(seed)
    base_model, revision = model_source["model_id"], model_source["revision"]
    tokenizer = AutoTokenizer.from_pretrained(
        base_model, revision=revision, trust_remote_code=False
    )
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    check_sequence_lengths(tokenizer, dataset_dir, max_length, run_dpo)
    use_bf16 = not force_cpu and torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if use_bf16 else torch.float32

    def load_base():
        return AutoModelForCausalLM.from_pretrained(
            base_model, revision=revision, dtype=dtype, trust_remote_code=False
        )

    def sft_data(split):
        return Dataset.from_list(
            [
                {"prompt": r["messages"][:-1], "completion": r["messages"][-1:]}
                for r in _rows(dataset_dir / f"sft_{split}.jsonl")
            ]
        )

    common = {
        "num_train_epochs": epochs,
        "per_device_train_batch_size": batch_size,
        "per_device_eval_batch_size": 1,
        "gradient_accumulation_steps": 4,
        "max_steps": max_steps,
        "max_length": max_length,
        "seed": seed,
        "data_seed": seed,
        "bf16": use_bf16,
        "fp16": False,
        "report_to": "none",
        "push_to_hub": False,
        "logging_steps": logging_steps,
        "save_strategy": "no",
        "eval_strategy": "steps" if eval_steps is not None else "no",
        "eval_steps": eval_steps,
        "gradient_checkpointing": gradient_checkpointing,
        "dataloader_num_workers": 0,
        "use_cpu": force_cpu,
        "dataloader_pin_memory": False,
    }
    output_model_dir.mkdir(parents=True)
    sft_out, dpo_out = output_model_dir / "sft_lora_adapter", output_model_dir / "dpo_lora_adapter"
    receipt = {
        "status": "training",
        "objective": manifest["objective"],
        "model_source": model_source,
        "versions": versions,
        "dataset_manifest_sha256": file_sha256(dataset_dir / "dataset_manifest.json"),
        "training_lock_sha256": file_sha256(REPO_ROOT / "training/uv.lock"),
        "environment_lock_sha256": file_sha256(environment_lock or REPO_ROOT / "training/uv.lock"),
        "trainer_source_sha256": file_sha256(Path(__file__)),
        "runtime_packages": {
            dist.metadata["Name"]: dist.version
            for dist in importlib.metadata.distributions()
            if dist.metadata["Name"]
        },
        "epochs": epochs,
        "batch_size": batch_size,
        "max_length": max_length,
        "max_steps": max_steps,
        "seed": seed,
        "run_dpo": run_dpo,
        "force_cpu": force_cpu,
        "logging_steps": logging_steps,
        "eval_steps": eval_steps,
        "learning_rate": learning_rate,
        "lora_r": lora_r,
        "lora_alpha": lora_alpha,
        "gradient_checkpointing": gradient_checkpointing,
        "scope": "offline local training; held-out development loss is not final task quality",
    }
    receipt_path = output_model_dir / "training_receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")

    class MetricsHistory(TrainerCallback):
        def __init__(self, stage):
            self.stage = stage
            self.path = output_model_dir / f"history_{stage}.jsonl"

        def on_log(self, args, state, control, logs=None, **kwargs):
            # Numeric aggregate metrics only: no requests, answers, targets or credentials.
            import math

            row = {"stage": self.stage, "step": state.global_step, "epoch": state.epoch}
            row.update(
                {
                    key: value
                    for key, value in (logs or {}).items()
                    if isinstance(value, (int, float)) and math.isfinite(value)
                }
            )
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")

    def stage_callbacks(stage):
        return [MetricsHistory(stage), *(callbacks or [])]

    try:
        model = load_base()
        trainer = SFTTrainer(
            model=model,
            callbacks=stage_callbacks("sft"),
            processing_class=tokenizer,
            train_dataset=sft_data("train"),
            eval_dataset=sft_data("development"),
            peft_config=LoraConfig(
                r=lora_r,
                lora_alpha=lora_alpha,
                lora_dropout=0.05,
                bias="none",
                task_type="CAUSAL_LM",
                target_modules="all-linear",
            ),
            args=SFTConfig(
                output_dir=str(sft_out),
                learning_rate=learning_rate,
                completion_only_loss=True,
                **common,
            ),
        )
        receipt["device"] = str(trainer.args.device)
        train_result = trainer.train()
        receipt["sft_train_metrics"] = train_result.metrics
        receipt["sft_development_metrics"] = trainer.evaluate()
        trainer.save_model(str(sft_out))
        tokenizer.save_pretrained(sft_out)
        del trainer, model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        if run_dpo:
            # Reload the saved SFT adapter exactly once, trainable; no second PEFT wrapping.
            model = PeftModel.from_pretrained(load_base(), sft_out, is_trainable=True)
            # TRL 1.17 rejects PEFT reference models. Merge a separate SFT copy so the
            # frozen reference is the SFT policy, rather than the unadapted base.
            reference = PeftModel.from_pretrained(load_base(), sft_out).merge_and_unload()
            reference.requires_grad_(False)
            reference.eval()
            dpo_trainer = DPOTrainer(
                model=model,
                callbacks=stage_callbacks("dpo"),
                ref_model=reference,
                processing_class=tokenizer,
                train_dataset=Dataset.from_list(_rows(dataset_dir / "dpo_train.jsonl")),
                eval_dataset=Dataset.from_list(_rows(dataset_dir / "dpo_development.jsonl")),
                args=DPOConfig(output_dir=str(dpo_out), learning_rate=5e-5, beta=0.1, **common),
            )
            receipt["dpo_train_metrics"] = dpo_trainer.train().metrics
            receipt["dpo_development_metrics"] = dpo_trainer.evaluate()
            dpo_trainer.save_model(str(dpo_out))
            tokenizer.save_pretrained(dpo_out)
        receipt["status"] = "completed"
        receipt["adapter_dir"] = "dpo_lora_adapter" if run_dpo else "sft_lora_adapter"
        receipt["artifact_hashes"] = {
            str(p.relative_to(output_model_dir)): file_sha256(p)
            for p in sorted(output_model_dir.rglob("*"))
            if p.is_file() and p != receipt_path
        }
    except Exception:
        receipt["status"] = "failed"
        # Avoid persisting exception text, which can include source records or auth headers.
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
        raise
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path)
    parser.add_argument("--model-source", type=Path)
    parser.add_argument("--output-model-dir", type=Path)
    parser.add_argument("--run-lora-training", action="store_true")
    parser.add_argument("--run-dpo", action="store_true")
    parser.add_argument(
        "--cpu", action="store_true", help="Force CPU training, including on Apple Silicon"
    )
    parser.add_argument("--check-environment", action="store_true")
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--max-length", type=int, default=2048)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--list-recommended-datasets", action="store_true")
    args = parser.parse_args(argv)
    if args.list_recommended_datasets:
        print(json.dumps(RECOMMENDED_OPENSOURCE_DATASETS, indent=2))
        return 0
    if args.check_environment:
        print(json.dumps(validate_environment(), indent=2))
        if not args.dataset_dir:
            return 0
    if not args.dataset_dir:
        parser.error("--dataset-dir is required; import using --source-manifest first")
    manifest = validate_dataset(args.dataset_dir, run_dpo=args.run_dpo)
    if not args.run_lora_training:
        print(
            json.dumps({"status": "validated_not_trained", "splits": manifest["splits"]}, indent=2)
        )
        return 0
    if not args.model_source or not args.output_model_dir:
        parser.error("Training requires --model-source and a new --output-model-dir")
    source = validate_model_source(args.model_source)
    receipt = run_lora_sft_and_dpo(
        args.dataset_dir,
        args.output_model_dir,
        source,
        epochs=args.epochs,
        batch_size=args.batch_size,
        run_dpo=args.run_dpo,
        max_length=args.max_length,
        max_steps=args.max_steps,
        seed=args.seed,
        force_cpu=args.cpu,
    )
    print(
        json.dumps({"status": receipt["status"], "adapter_dir": receipt["adapter_dir"]}, indent=2)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

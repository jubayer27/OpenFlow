"""Train the ComputeFlow Local Routing Brain (`LocalRoutingBrainModel`) on imported open-source datasets.

Workflow:
1. Imports real open-source datasets via HuggingFace (`--hf-dataset`, e.g.,
   `withmartian/routerbench`, `NPULH/LLMRouterBench`, `microsoft/TaskBench`)
   or local files (`--input-file`, `.json` / `.jsonl` / `.parquet` / `.csv`).
2. Fits the empirical `LocalBrainArtifact` (`brain_artifact.json`) with Wilson 95%
   confidence bounds and converts the imported rows into BARD-SR SFT & Signed-Gain DPO
   format.
3. Fine-tunes a small Local Routing Brain LLM (`Qwen/Qwen2.5-0.5B-Instruct`,
   `Qwen/Qwen2.5-1.5B-Instruct`, or `Qwen/Qwen3-0.6B` / `1.7B`) using LoRA SFT + DPO.
4. Saves the unified `LocalRoutingBrainModel` directory (`brain_artifact.json`,
   `brain_config.json`, LoRA adapters, and Ollama `Modelfile`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from computeflow.local_brain import (
    DEFAULT_BRAIN_SYSTEM_PROMPT,
    LocalRoutingBrainModel,
    load_brain_artifact,
)
from computeflow.research.brain_dataset import (
    RECOMMENDED_OPENSOURCE_DATASETS,
    import_opensource_datasets,
    prepare_imported_dataset_for_training,
)


def write_ollama_modelfile(output_dir: Path, base_ollama_model: str = "qwen2.5:1.5b") -> Path:
    """Write a ready-to-use Ollama Modelfile for serving `computeflow-brain:latest` locally."""
    output_dir.mkdir(parents=True, exist_ok=True)
    modelfile_path = output_dir / "Modelfile"
    content = f"""# ComputeFlow BARD-SR Local Routing Brain Modelfile
# Build with: ollama create computeflow-brain -f {modelfile_path}
FROM {base_ollama_model}

PARAMETER temperature 0.0
PARAMETER top_p 0.9
PARAMETER num_ctx 4096
PARAMETER num_predict 512

SYSTEM \"\"\"{DEFAULT_BRAIN_SYSTEM_PROMPT}\"\"\"
"""
    modelfile_path.write_text(content, encoding="utf-8")
    return modelfile_path


def run_lora_sft_and_dpo(
    dataset_dir: Path,
    output_model_dir: Path,
    base_model: str,
    *,
    epochs: int = 1,
    batch_size: int = 4,
    learning_rate: float = 2e-4,
    lora_r: int = 16,
    lora_alpha: int = 32,
    run_dpo: bool = True,
) -> dict[str, str]:
    """Run Stage 1 LoRA SFT + Stage 2 Signed-Gain DPO on the imported dataset."""
    try:
        import torch
        from datasets import load_dataset
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments
        from trl import DPOConfig, DPOTrainer, SFTTrainer
    except ImportError as exc:
        raise RuntimeError(
            "Fine-tuning requires `torch`, `transformers`, `datasets`, `peft`, and `trl`. "
            "Install them with:\n"
            "  .venv/bin/pip install torch transformers datasets peft trl accelerate"
        ) from exc

    device = (
        "cuda"
        if torch.cuda.is_available()
        else ("mps" if torch.backends.mps.is_available() else "cpu")
    )

    sft_file = str(dataset_dir / "sft_train.jsonl")
    dpo_file = str(dataset_dir / "dpo_pairs.jsonl")

    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        torch_dtype=torch.float16 if device in ("cuda", "mps") else torch.float32,
        trust_remote_code=True,
    )

    peft_config = LoraConfig(
        r=lora_r,
        lora_alpha=lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )

    sft_ds = load_dataset("json", data_files=sft_file, split="train")
    sft_out = output_model_dir / "sft_lora_adapter"
    sft_args = TrainingArguments(
        output_dir=str(sft_out),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        gradient_accumulation_steps=4,
        learning_rate=learning_rate,
        logging_steps=50,
        save_strategy="epoch",
        fp16=(device == "cuda"),
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        train_dataset=sft_ds,
        peft_config=peft_config,
        args=sft_args,
    )
    trainer.train()
    trainer.save_model(str(sft_out))
    tokenizer.save_pretrained(str(sft_out))

    dpo_out = output_model_dir / "dpo_lora_adapter"
    if run_dpo:
        dpo_ds = load_dataset("json", data_files=dpo_file, split="train")
        dpo_args = DPOConfig(
            output_dir=str(dpo_out),
            num_train_epochs=1,
            per_device_train_batch_size=max(1, batch_size // 2),
            gradient_accumulation_steps=4,
            learning_rate=5e-5,
            beta=0.1,
            logging_steps=50,
            save_strategy="epoch",
            report_to="none",
        )
        dpo_model = get_peft_model(model, peft_config)
        dpo_trainer = DPOTrainer(
            model=dpo_model,
            ref_model=None,
            args=dpo_args,
            train_dataset=dpo_ds,
            processing_class=tokenizer,
        )
        dpo_trainer.train()
        dpo_trainer.save_model(str(dpo_out))

    return {
        "device": device,
        "base_model": base_model,
        "sft_adapter_dir": str(sft_out),
        "dpo_adapter_dir": str(dpo_out) if run_dpo else "skipped",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import open-source datasets and train the ComputeFlow Local Routing Brain."
    )
    parser.add_argument(
        "--hf-dataset",
        action="append",
        default=[],
        help="HuggingFace dataset ID to import (e.g., withmartian/routerbench, NPULH/LLMRouterBench, microsoft/TaskBench)",
    )
    parser.add_argument(
        "--input-file",
        action="append",
        type=Path,
        default=[],
        help="Local open-source dataset file (.json, .jsonl, .parquet, .csv) to import",
    )
    parser.add_argument(
        "--split",
        type=str,
        default="train",
        help="HuggingFace split to load (default: train)",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Optional cap on imported rows per source",
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=REPO_ROOT / "experiments" / "datasets" / "imported-brain-data",
        help="Directory to write imported & normalized SFT/DPO JSONL files",
    )
    parser.add_argument(
        "--output-model-dir",
        type=Path,
        default=REPO_ROOT / "experiments" / "models" / "local-brain",
        help="Directory to save the LocalRoutingBrainModel, adapters, and Modelfile",
    )
    parser.add_argument(
        "--base-model",
        type=str,
        default="Qwen/Qwen2.5-0.5B-Instruct",
        help="HuggingFace base model ID for LoRA SFT + DPO fine-tuning",
    )
    parser.add_argument(
        "--run-lora-training",
        action="store_true",
        help="Run HuggingFace LoRA SFT + Signed-Gain DPO after importing datasets",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=1,
        help="Number of training epochs for SFT",
    )
    parser.add_argument(
        "--list-recommended-datasets",
        action="store_true",
        help="Print recommended 50K+ open-source datasets and exit",
    )
    args = parser.parse_args(argv)

    if args.list_recommended_datasets:
        print(json.dumps(RECOMMENDED_OPENSOURCE_DATASETS, indent=2))
        return 0

    if not args.hf_dataset and not args.input_file:
        parser.error(
            "Specify at least one open-source dataset via --hf-dataset <id> or --input-file <path> "
            "(or pass --list-recommended-datasets)."
        )

    records, sources = import_opensource_datasets(
        hf_datasets=args.hf_dataset,
        local_files=args.input_file,
        hf_split=args.split,
        max_rows_per_source=args.max_rows,
    )
    manifest = prepare_imported_dataset_for_training(records, sources, args.dataset_dir)
    artifact = load_brain_artifact(str(args.dataset_dir / "brain_artifact.json"))

    brain_model = LocalRoutingBrainModel(brain_artifact=artifact)
    brain_model.save_pretrained(str(args.output_model_dir))
    modelfile_path = write_ollama_modelfile(args.output_model_dir)

    receipt: dict[str, object] = {
        "status": "imported_and_calibrated",
        "dataset_manifest": manifest,
        "model_dir": str(args.output_model_dir),
        "ollama_modelfile": str(modelfile_path),
    }

    if args.run_lora_training:
        lora_info = run_lora_sft_and_dpo(
            dataset_dir=args.dataset_dir,
            output_model_dir=args.output_model_dir,
            base_model=args.base_model,
            epochs=args.epochs,
        )
        receipt["status"] = "lora_trained"
        receipt["lora_training"] = lora_info

    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

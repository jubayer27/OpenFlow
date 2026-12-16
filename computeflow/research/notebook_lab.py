"""CF-076 notebook diagnostics and reservation-backed local selector evaluation.

Development-only aggregate exports; never reads hidden final labels or providers.
"""

from __future__ import annotations

import gc
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.ledger import BudgetLedger
from computeflow.research.brain_dataset import canonical, file_sha256, prompt_hash


def metric_rows(model_dir: Path) -> list[dict]:
    path = model_dir / "history_sft.jsonl"
    if not path.exists():
        return []  # A final loss is not a learning curve.
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def dataset_overview(dataset_dir: Path) -> dict:
    from scripts.train_local_brain import validate_dataset

    manifest = validate_dataset(dataset_dir)
    counts = []
    distribution = {}
    for split, stats in manifest["splits"].items():
        counts.append({"split": split, **{k: v for k, v in stats.items() if k != "skipped"}})
        targets = []
        for line in (dataset_dir / f"sft_{split}.jsonl").read_text().splitlines():
            target = json.loads(json.loads(line)["messages"][-1]["content"])
            targets.append(target.get("model_id", "decomposition"))
        distribution[split] = dict(Counter(targets))
    return {
        "counts": counts,
        "target_distribution": distribution,
        "skipped": {k: v["skipped"] for k, v in manifest["splits"].items()},
        "manifest_sha256": file_sha256(dataset_dir / "dataset_manifest.json"),
        "scope": manifest["scope"],
    }


def evaluation_cases(dataset_dir: Path, max_examples: int = 10) -> list[dict]:
    from scripts.train_local_brain import validate_dataset

    manifest = validate_dataset(dataset_dir)
    if manifest["objective"] != "routing":
        raise ValueError("Model-choice evaluation requires routing examples")
    if not 1 <= max_examples <= 10:
        raise ValueError("Notebook evaluation is capped at 10 tasks / 20 paired calls")
    rows = [
        json.loads(line)
        for line in (dataset_dir / "sft_development.jsonl").read_text().splitlines()
        if line.strip()
    ]
    cases = []
    for row in rows[:max_examples]:
        public = json.loads(row["messages"][1]["content"])
        # The callback receives only these messages. Target stays in the external scorer.
        cases.append(
            {
                "messages": row["messages"][:2],
                "task_hash": prompt_hash(public["request"]),
                "candidates": public["candidate_actions"],
                "target": json.loads(row["messages"][-1]["content"]),
            }
        )
    return cases


def parse_choice(text: str, candidates: list[dict]) -> dict | None:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1])
    try:
        action = json.loads(text)
    except (ValueError, TypeError):
        return None
    return action if isinstance(action, dict) and action in candidates else None


def reserved_decision(
    messages: list[dict],
    candidates: list[dict],
    *,
    ledger: BudgetLedger,
    descriptor: ModelDescriptor,
    input_tokens: int,
    max_new_tokens: int,
    generate: Callable[[], tuple[str, int]],
    action_id: str,
) -> dict:
    """Reserve exact tokenized input + output cap before invoking the model callback."""
    if input_tokens < 1 or max_new_tokens < 1:
        raise ValueError("Token reservation must be positive")
    plan = Plan(
        model_id=descriptor.id,
        tier="local",
        estimated_input_tokens=input_tokens,
        max_output_tokens=max_new_tokens,
        reserved_tokens=input_tokens + max_new_tokens,
        reserved_micro_usd=0,
        reason="notebook_development_choice",
        estimate_status="tokenized_local_input",
        selection_basis="offline_development",
    )
    if not ledger.reserve(action_id, plan):
        return {
            "status": "budget_exhausted",
            "choice": None,
            "latency_ms": None,
            "input_tokens": 0,
            "output_tokens": 0,
        }
    start = time.perf_counter()
    try:
        response, output_tokens = generate()
        if type(output_tokens) is not int or output_tokens < 0:
            raise ValueError("Invalid observed output usage")
    except BaseException as exc:
        ledger.settle(action_id, None, descriptor)
        if not isinstance(exc, Exception):
            raise
        return {
            "status": "generation_error_unknown_usage",
            "choice": None,
            "latency_ms": 1000 * (time.perf_counter() - start),
            "input_tokens": None,
            "output_tokens": None,
        }
    ledger.settle(
        action_id, Usage(input_tokens=input_tokens, output_tokens=output_tokens), descriptor
    )
    if output_tokens > max_new_tokens:
        return {
            "status": "output_cap_violation",
            "choice": None,
            "latency_ms": 1000 * (time.perf_counter() - start),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
    choice = parse_choice(response, candidates)
    return {
        "status": "valid_choice" if choice is not None else "invalid_choice",
        "choice": choice,
        "latency_ms": 1000 * (time.perf_counter() - start),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }


def summarize_decisions(rows: list[dict]) -> list[dict]:
    arms = sorted({row["arm"] for row in rows})
    summaries = []
    for arm in arms:
        selected = [row for row in rows if row["arm"] == arm]
        n = len(selected)
        valid = sum(row["status"] == "valid_choice" for row in selected)
        correct = sum(row["correct"] for row in selected)
        times = [r["latency_ms"] for r in selected if r["latency_ms"] is not None]
        unknown = sum(r["input_tokens"] is None for r in selected)
        summaries.append(
            {
                "arm": arm,
                "tasks": n,
                "correct": correct,
                "model_choice_accuracy": correct / n if n else None,
                "valid_output_rate": valid / n if n else None,
                "mean_local_decision_latency_ms": sum(times) / len(times) if times else None,
                "unknown_usage_actions": unknown,
                "known_token_subtotal": sum(
                    (r["input_tokens"] or 0) + (r["output_tokens"] or 0) for r in selected
                ),
                "total_tokens": None
                if unknown
                else sum(r["input_tokens"] + r["output_tokens"] for r in selected),
            }
        )
    return summaries


def evaluate_local_selector(
    dataset_dir: Path,
    model_dir: Path,
    *,
    output_dir: Path,
    max_examples: int = 10,
    max_new_tokens: int = 128,
    max_total_tokens: int = 20000,
    include_base: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Generate decisions on development inputs only; target JSON is never sent to model."""
    from computeflow.research.brain_dataset import verify_training_receipt

    receipt = verify_training_receipt(model_dir)
    if receipt["objective"] != "routing":
        raise ValueError("Requires a trained routing selector")
    if not 1 <= max_new_tokens <= 512 or max_total_tokens < 1:
        raise ValueError("Invalid local evaluation caps")
    if output_dir.exists():
        raise FileExistsError("Use a fresh evaluation directory")
    cases = evaluation_cases(dataset_dir, max_examples)
    if not cases:
        raise ValueError("No development tasks")
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    source = receipt["model_source"]
    tokenizer = AutoTokenizer.from_pretrained(
        model_dir / receipt["adapter_dir"], trust_remote_code=False
    )
    device = (
        "cuda"
        if torch.cuda.is_available()
        else ("mps" if torch.backends.mps.is_available() else "cpu")
    )
    base = AutoModelForCausalLM.from_pretrained(
        source["model_id"],
        revision=source["revision"],
        dtype=torch.float32,
        trust_remote_code=False,
    )
    model = base.to(device).eval()
    arms = ["base", "adapter"] if include_base else ["adapter"]
    ledger = BudgetLedger(
        ComputeBudget(
            max_model_calls=len(cases) * len(arms),
            max_total_tokens=max_total_tokens,
            max_cost_usd=0,
            max_latency_ms=None,
        )
    )
    descriptor = ModelDescriptor(
        id=source["model_id"] + "@" + source["revision"],
        provider="local",
        tier="local",
        context_limit=int(model.config.max_position_embeddings),
        output_limit=max_new_tokens,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="local-no-api-charge-excludes-hardware",
        synthetic=False,
    )
    output_dir.mkdir(parents=True)
    rows = []
    try:
        for arm in arms:
            if arm == "adapter":
                model = (
                    PeftModel.from_pretrained(base, model_dir / receipt["adapter_dir"])
                    .to(device)
                    .eval()
                )
            for index, case in enumerate(cases):
                # Explicit non-thinking formatting; identical for both compared arms.
                text = tokenizer.apply_chat_template(
                    case["messages"],
                    tokenize=False,
                    add_generation_prompt=True,
                    enable_thinking=False,
                )
                inputs = tokenizer(text, add_special_tokens=False, return_tensors="pt").to(device)
                tokens = inputs["input_ids"].shape[1]
                if tokens + max_new_tokens > descriptor.context_limit:
                    raise ValueError("Evaluation input exceeds context; no truncation permitted")

                def generate(model=model, inputs=inputs, tokens=tokens):
                    with torch.inference_mode():
                        output = model.generate(
                            **inputs,
                            max_new_tokens=max_new_tokens,
                            do_sample=False,
                            pad_token_id=tokenizer.eos_token_id,
                        )
                    tail = output[0, tokens:]
                    return tokenizer.decode(tail, skip_special_tokens=True), int(tail.shape[0])

                decision = reserved_decision(
                    case["messages"],
                    case["candidates"],
                    ledger=ledger,
                    descriptor=descriptor,
                    input_tokens=tokens,
                    max_new_tokens=max_new_tokens,
                    generate=generate,
                    action_id=f"{arm}:{index}",
                )
                correct = decision["choice"] == case["target"]
                # No raw prompts, answers or final-evaluation labels in exports.
                row = {
                    "arm": arm,
                    "task_hash": case["task_hash"],
                    "correct": correct,
                    "target_model": case["target"]["model_id"],
                    "predicted_model": (decision["choice"] or {}).get("model_id", "<invalid>"),
                    **{k: v for k, v in decision.items() if k != "choice"},
                }
                rows.append(row)
                (output_dir / "decisions.json").write_text(json.dumps(rows, indent=2) + "\n")
                if progress:
                    progress(len(rows), len(cases) * len(arms))
        report = {
            "status": "completed",
            "split": "development",
            "summary": summarize_decisions(rows),
            "ledger": asdict(ledger.snapshot()),
            "device": device,
            "max_new_tokens": max_new_tokens,
            "enable_thinking": False,
            "dataset_manifest_sha256": file_sha256(dataset_dir / "dataset_manifest.json"),
            "training_receipt_sha256": file_sha256(model_dir / "training_receipt.json"),
            "scope": "Development-only model-choice agreement on eligible supervised examples; not downstream task success or final-paper evaluation. No cloud API charge; local compute costs excluded.",
        }
        (output_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    except BaseException:
        (output_dir / "report.json").write_text(
            json.dumps(
                {
                    "status": "interrupted_or_failed",
                    "split": "development",
                    "completed_decisions": len(rows),
                    "ledger": asdict(ledger.snapshot()),
                    "scope": "Partial development diagnostic; no completed accuracy claim.",
                },
                indent=2,
            )
            + "\n"
        )
        raise
    finally:
        del model, base
        gc.collect()
        if device == "mps":
            torch.mps.empty_cache()
        elif device == "cuda":
            torch.cuda.empty_cache()


def training_majority_decisions(dataset_dir: Path, max_examples: int = 10) -> list[dict]:
    """Choose a constant action from training labels only; never tune it on development."""
    cases = evaluation_cases(dataset_dir, max_examples)
    train = [
        json.loads(line)
        for line in (dataset_dir / "sft_train.jsonl").read_text().splitlines()
        if line.strip()
    ]
    counts = Counter(canonical(json.loads(r["messages"][-1]["content"])) for r in train)
    action = json.loads(min(counts, key=lambda key: (-counts[key], key)))
    rows = []
    for case in cases:
        valid = action in case["candidates"]
        rows.append(
            {
                "arm": "train-majority",
                "task_hash": case["task_hash"],
                "correct": valid and action == case["target"],
                "target_model": case["target"]["model_id"],
                "predicted_model": action["model_id"] if valid else "<invalid>",
                "status": "valid_choice" if valid else "invalid_choice",
                "generated": False,
                "latency_ms": None,
                "input_tokens": 0,
                "output_tokens": 0,
            }
        )
    return rows

"""CLI research workflow; demo execution is always labeled synthetic and cannot support claims."""

import argparse
import asyncio
import json
from pathlib import Path

from computeflow.contracts import ComputeBudget
from computeflow.registry import MODELS
from computeflow.research.analysis import analyze
from computeflow.research.contracts import (
    BudgetArm,
    DatasetManifest,
    ResearchProtocol,
    ResearchTask,
)
from computeflow.research.data import digest, file_hash, load_dataset
from computeflow.research.runner import fit_study, load_protocol, preview, run_study, write_json


def init_demo(directory: Path) -> None:
    if directory.exists():
        raise ValueError("Demo destination must not exist")
    directory.mkdir(mode=0o700, parents=True)
    tasks, labels = [], {}
    for split, count in (("train", 3), ("calibration", 3), ("pilot", 1), ("test", 3)):
        for index in range(count):
            task_id = f"{split}-{index}"
            tasks.append(ResearchTask(id=task_id, split=split, family="extraction",
                expected_format="json", mock_scenario="format_failure" if index == 1 else "success",
                prompt=f"Extract product name and category as JSON: ComputeFlow is a router. Record {task_id}."))
            labels[task_id] = {"name": "ComputeFlow", "category": "router"}
    write_json(directory / "public.json", [t.model_dump() for t in tasks])
    write_json(directory / "labels.private.json", labels)
    manifest = DatasetManifest(synthetic=True, source="locally generated engineering fixture",
        source_revision="research-smoke-v1", license="CC0 synthetic engineering fixture",
        public_file="public.json", public_sha256=file_hash(directory / "public.json"),
        labels_file="labels.private.json", labels_sha256=file_hash(directory / "labels.private.json"))
    write_json(directory / "dataset.json", manifest.model_dump())
    protocol = ResearchProtocol(name="Synthetic research-pipeline acceptance — not paper evidence",
        dataset_manifest="dataset.json", model_snapshot=list(MODELS), output_allowances=[128, 512],
        budgets=[BudgetArm(id="low", constraints=ComputeBudget(max_cost_usd="0.005", max_model_calls=2,
                    max_verification_calls=2, max_total_tokens=4096)),
                 BudgetArm(id="high", constraints=ComputeBudget(max_cost_usd="0.02", max_model_calls=3,
                    max_verification_calls=3, max_total_tokens=4096))],
        global_max_cost_usd="5.0", minimum_cell_tasks=1, minimum_test_tasks=2,
        bootstrap_samples=200, frozen=True,
        quality_equivalence_margin=0.01, power_decision="Synthetic pipeline smoke only; not a power analysis")
    write_json(directory / "protocol.json", protocol.model_dump(mode="json"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-demo")
    init.add_argument("directory", type=Path)
    check = sub.add_parser("preview")
    check.add_argument("protocol", type=Path)
    check.add_argument("--stage", choices=("collect", "evaluate"), default="collect")
    for command in ("collect", "evaluate"):
        run = sub.add_parser(command)
        run.add_argument("protocol", type=Path)
        run.add_argument("directory", type=Path)
        run.add_argument("--database-url")
        run.add_argument("--quality", type=Path)
    fit = sub.add_parser("fit")
    fit.add_argument("collection", type=Path)
    fit.add_argument("destination", type=Path)
    analysis = sub.add_parser("analyze")
    analysis.add_argument("study", type=Path)
    analysis.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "init-demo":
        init_demo(args.directory)
        result = {"synthetic": True, "protocol": str(args.directory / "protocol.json"),
                  "notice": "Engineering acceptance only; no live calls or scientific advantage"}
    elif args.command == "preview":
        protocol = load_protocol(args.protocol)
        manifest, tasks, _ = load_dataset(args.protocol.parent / protocol.dataset_manifest)
        if manifest.synthetic != (protocol.execution_mode == "mock"):
            raise ValueError("Dataset evidence kind mismatch")
        result = preview(protocol, tasks, args.stage)
        result["protocol_sha256"] = digest(protocol.model_dump(mode="json"))
    elif args.command in ("collect", "evaluate"):
        result = asyncio.run(run_study(args.protocol, args.directory, args.command,
                                      args.database_url, args.quality))
    elif args.command == "fit":
        result = fit_study(args.collection, args.destination)
    else:
        report = analyze(args.study, args.destination)
        result = {"synthetic": report["synthetic"],
                  "claims": [{"status": c["status"], "budget": c["budget_id"]} for c in report["claims"]],
                  "report": str(args.destination / "CLAIM_REPORT.md")}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

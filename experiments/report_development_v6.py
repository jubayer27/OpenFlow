"""Descriptive reports from complete v6 development; never main-study claims."""
import csv
import json
import statistics
from collections import Counter
from pathlib import Path

from computeflow.research.analysis import (
    calibration_metrics,
    paired_comparison,
    quantile,
    validate_observations,
)
from computeflow.research.data import file_hash, numeric
from computeflow.research.runner import verify_bundle, write_json

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-development-v6"


def metrics(rows):
    usage = [r["result"]["usage"] for r in rows]
    known = [u for u in usage if u is not None and u["known"]]
    format_failures = 0
    for row in rows:
        try:
            numeric(row["result"]["answer"])
        except (ValueError, TypeError):
            format_failures += 1
    latency = [r["result"]["elapsed_ms"] for r in rows]
    controller = [r["controller_ms"] for r in rows]
    return {"tasks": len(rows), "success": statistics.mean(r["score"] for r in rows),
        "coverage": statistics.mean(r["result"]["status"] == "completed" for r in rows),
        "input_tokens_known": sum(u["input_tokens"] for u in known),
        "output_tokens_known": sum(u["output_tokens"] for u in known),
        "reasoning_tokens_normalized": sum(u["reasoning_tokens"] for u in known),
        "reasoning_category_notice": "This adapter revision normalizes a missing reasoning category to zero; do not claim zero hidden reasoning. Input/output/total usage is separately validated.",
        "mean_provider_total_tokens": statistics.mean(u["input_tokens"] + u["output_tokens"] for u in known)
            if len(known) == len(rows) else None,
        "unknown_usage": len(rows) - len(known),
        "latency_p50_ms": statistics.median(latency), "latency_p95_ms": quantile(latency, .95),
        "controller_p50_ms": statistics.median(controller), "controller_p95_ms": quantile(controller, .95),
        "model_calls": sum(r["result"]["budget"]["model_calls"] for r in rows),
        "failure_statuses": dict(Counter(r["result"]["status"] for r in rows if r["result"]["status"] != "completed")),
        "decimal_format_failures": format_failures,
        "reservation_violations": sum(bool(r["result"]["violations"]) for r in rows),
        "unsupported_plan_rows": sum(any(p.get("estimate_status") == "insufficient_calibration"
                                         for p in r["result"]["plans"]) for r in rows)}


def main():
    summary = json.loads((RUN / "DEVELOPMENT_RESULTS.json").read_text())
    collection = RUN / "development/0/collection"
    evaluation = RUN / "policy-evaluation/development/0/collection"
    for path in (collection, evaluation):
        verify_bundle(path)
    fitting = json.loads((collection / "observations.json").read_text())
    rows = json.loads((evaluation / "observations.json").read_text())
    validate_observations(fitting)
    validate_observations(rows)
    table = []
    for model in sorted({r["model_id"] for r in fitting}):
        for cap in (512, 2048):
            group = [r for r in fitting if r["model_id"] == model and r["allowance"] == cap]
            table.append({"system": model, "output_cap": cap, **metrics(group)})
    policy_table = [{"system": system, **metrics([r for r in rows if r["system"] == system])}
                    for system in ("research-full", "static-router-v0")]
    paired = paired_comparison(rows, "research-full", "static-router-v0", "free", 20000, 20261015)
    report = {"study_phase": "development", "not_confirmatory": True,
        "notice": "Descriptive held-out development evidence; settings and policies cannot be tuned on official-test outcomes. No dollar or main-study efficiency claim.",
        "train_calibration_action_table": table, "heldout_development_policy_table": policy_table,
        "paired_development_contrast": paired,
        "heldout_prediction_calibration": calibration_metrics([r for r in rows if r["system"] == "research-full"]),
        "power_planning": summary,
        "collection_checksum_sha256": file_hash(collection / "checksums.json"),
        "evaluation_checksum_sha256": file_hash(evaluation / "checksums.json")}
    write_json(RUN / "DEVELOPMENT_METRICS.json", report)
    for name, table_rows in (("DEVELOPMENT_ACTIONS.csv", table), ("DEVELOPMENT_POLICIES.csv", policy_table)):
        with (RUN / name).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(table_rows[0]))
            writer.writeheader()
            writer.writerows(table_rows)
    lines = ["# NVIDIA v6 development results", "", report["notice"], "",
        "| Policy | Independent tasks | Success | Coverage | Mean provider tokens | P50/P95 latency ms | Unknown usage |",
        "|---|---:|---:|---:|---:|---:|---:|"]
    for r in policy_table:
        lines.append(f"| {r['system']} | {r['tasks']} | {r['success']:.3f} | {r['coverage']:.3f} | "
                     f"{r['mean_provider_total_tokens']:.2f} | {r['latency_p50_ms']:.0f}/{r['latency_p95_ms']:.0f} | {r['unknown_usage']} |")
    lines += ["", (f"Fresh paired discordance: {summary['discordant_tasks']}/{summary['independent_tasks']}; "
              f"one-sided 95% Wilson upper {summary['discordance_upper_one_sided_95_wilson']:.4f}."),
              (f"Provisional normal planning approximation requires {summary['required_tasks_approximation']} independent tasks; "
              f"GSM8K sufficiency under that approximation: {summary['gsm8k_1319_meets_approximation']}."),
              "Margin, planning alternative, bootstrap behavior and independent reviewer decisions remain prerequisites to confirmatory freeze.",
              "No official-test calls were made. Provider-token totals are not money, energy, or GPU compute measurements."]
    (RUN / "DEVELOPMENT_REPORT.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({"report": str(RUN / "DEVELOPMENT_REPORT.md"), "paired_tasks": paired["paired_tasks"]}))


if __name__ == "__main__":
    main()

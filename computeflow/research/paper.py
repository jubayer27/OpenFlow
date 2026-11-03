"""Paper tables and auditable calculations from scored observations; no generated results."""

import csv
from pathlib import Path


def export_paper(report: dict, destination: Path) -> None:
    table = report["table"]
    contrasts = []
    for comparison in report["comparisons"]:
        q, c = comparison["quality"], comparison["cost_usd"]
        tokens = comparison["provider_tokens"]
        contrasts.append({"budget": comparison["budget_id"], "comparator": comparison["comparator"],
            "paired_tasks": comparison["paired_tasks"], "quality_delta": q["delta"],
            "quality_ci_low": q["ci"][0] if q["ci"] else None,
            "quality_ci_high": q["ci"][1] if q["ci"] else None,
            "provider_token_delta": tokens["delta"],
            "provider_token_ci_low": tokens["ci"][0] if tokens["ci"] else None,
            "provider_token_ci_high": tokens["ci"][1] if tokens["ci"] else None,
            "unknown_token_tasks": comparison["unknown_token_tasks"],
            "recorded_cost_delta_usd": c["delta"],
            "recorded_cost_ci_low": c["ci"][0] if c["ci"] else None,
            "recorded_cost_ci_high": c["ci"][1] if c["ci"] else None,
            "confidence_level": comparison["confidence_level"]})
    with (destination / "comparisons.csv").open("w", newline="") as output:
        if contrasts:
            writer = csv.DictWriter(output, fieldnames=list(contrasts[0]))
            writer.writeheader()
            writer.writerows(contrasts)
    def number(value):
        return "NA" if value is None else f"{value:.6f}"
    lines = ["# Paper comparison and calculations", "",
        "**SYNTHETIC DEMONSTRATION — DO NOT REPORT AS RESEARCH RESULTS.**" if report["synthetic"]
        else "Declared live observations; provenance requires review. Consult CLAIM_REPORT.md.", "",
        "| System | Budget | Tasks | Success | Coverage | Mean provider tokens | P95 latency ms | Mean controller ms | Unknown usage |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for row in table:
        lines.append(f"| {row['system']} | {row['budget_id']} | {row['tasks']} | "
                     f"{number(row['task_success'])} | {number(row['coverage'])} | "
                     f"{number(row.get('mean_provider_total_tokens'))} | {number(row['p95_latency_ms'])} | "
                     f"{number(row.get('mean_controller_ms'))} | {row.get('unknown_usage_rows', 'NA')} |")
    lines.extend(["", "Calculations (all repeats belong to their original task):", "",
        "- Success uses the complete scheduled grid; incomplete group rates are NA. Abstentions and failures score zero. Observed-only diagnostics are not scheduled success.",
        "- Coverage = completed outcomes / all outcomes; conditional success uses completed outcomes only.",
        "- Provider-reported total tokens = input tokens + output tokens; reasoning tokens are a subset of output and are not added twice. If any row in a scheduled system arm has unknown usage, the arm mean is NA.",
        "- Paired quality and token differences use the same independent task clusters; any unknown paired token usage suppresses the token estimate and interval.",
        "- Recorded USD fields remain in the machine-readable receipt for reconciliation only. They are not a cash-savings result without verified billing evidence.",
        "- Bootstrap resamples independent task clusters with replacement, keeping repeats together. Primary intervals use Bonferroni across metrics and budget arms; other intervals are exploratory.",
        "- Support requires quality CI lower bound ≥ −prespecified margin and provider-token CI upper bound < 0, plus every evidence gate. Unsupported and inconclusive results must also be reported.",
        "", "Exact paired effects and intervals: comparisons.csv. Raw calculations: report.json. Aggregate metrics: table.csv.",
        "Do not infer novelty, generalization to other workloads, audited billing, or user satisfaction from these tables."])
    (destination / "PAPER_TABLES.md").write_text("\n".join(lines) + "\n")

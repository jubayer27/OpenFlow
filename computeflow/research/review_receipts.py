"""Reproduce synthetic review receipts without dispatching providers."""

import argparse
import itertools
import json
import math
import statistics
from pathlib import Path

from computeflow.research.analysis import paired_comparison
from computeflow.research.retained import audit_retained
from computeflow.research.runner import write_json


def exact_empirical_interval(values: list[float], alpha: float) -> list[float]:
    if not 2 <= len(values) <= 6 or not 0 < alpha < 1 or any(not math.isfinite(v) for v in values):
        raise ValueError("Exact diagnostic requires 2–6 finite task differences and valid alpha")
    means = sorted(sum(sample) / len(values) for sample in itertools.product(values, repeat=len(values)))

    def percentile(q):
        position = (len(means) - 1) * q
        lo, hi = math.floor(position), math.ceil(position)
        return means[lo] + (means[hi] - means[lo]) * (position - lo)

    return [percentile(alpha / 2), percentile(1 - alpha / 2)]


def reproduce(demo: Path, archive: Path, destination: Path) -> None:
    if destination.exists():
        raise ValueError("Review destination must not exist")
    receipt = audit_retained(demo / "evaluation", demo / "protocol.json", demo / "quality.json",
                             demo / "collection", archive)
    if not receipt["synthetic"]:
        raise ValueError("This sensitivity example is restricted to synthetic demonstration data")
    rows = json.loads((demo / "evaluation/observations.json").read_text())
    protocol = json.loads((demo / "protocol.json").read_text())
    alpha = .05 / (2 * len(protocol["budgets"]))
    sensitivity = []
    for arm in protocol["budgets"]:
        pair = [r for r in rows if r["budget_id"] == arm["id"] and r["system"] in {
            "research-full", protocol["primary_comparator"]}]
        quality, costs = [], []
        for task in sorted({r["task_id"] for r in pair}):
            full = [r for r in pair if r["task_id"] == task and r["system"] == "research-full"]
            base = [r for r in pair if r["task_id"] == task and r["system"] == protocol["primary_comparator"]]
            if not full or {r["repeat"] for r in full} != {r["repeat"] for r in base}:
                raise ValueError("Exact diagnostic requires complete paired repeats")
            quality.append(statistics.mean(r["score"] for r in full) - statistics.mean(r["score"] for r in base))
            costs.append((statistics.mean(r["result"]["cost_micro_usd"] for r in full)
                          - statistics.mean(r["result"]["cost_micro_usd"] for r in base)) / 1e6)
        exact = {"quality": exact_empirical_interval(quality, alpha),
                 "cost_usd": exact_empirical_interval(costs, alpha)}
        for draws in (200, 2000, 10000):
            for seed in (42, 43, 44):
                comparison = paired_comparison(pair, "research-full", protocol["primary_comparator"],
                                               arm["id"], draws, seed, alpha)
                sensitivity.append({"budget": arm["id"], "seed": seed, "draws": draws,
                    "expected_tail_draws": draws * alpha / 2, "paired_tasks": len(quality),
                    "quality_ci": comparison["quality"]["ci"], "cost_ci": comparison["cost_usd"]["ci"],
                    "exact_empirical_intervals": exact, "constant_quality": len(set(quality)) == 1,
                    "constant_cost": len(set(costs)) == 1})
    destination.mkdir(mode=0o700, parents=True)
    write_json(destination / "retained-artifact-receipt.json", receipt)
    write_json(destination / "synthetic-bootstrap-sensitivity.json", {
        "synthetic": True, "scientific_coverage_established": False,
        "notice": "Exact enumeration checks the empirical resampling distribution only, not population coverage or real task independence. No actual pilot decisions.",
        "comparisons": sensitivity})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("demo", "archive", "destination"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    reproduce(args.demo, args.archive, args.destination)


if __name__ == "__main__":
    main()

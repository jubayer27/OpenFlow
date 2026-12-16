"""Offline cost and acceptance analysis for paired daily workflow receipts."""

from __future__ import annotations

import random
from collections import defaultdict
from math import ceil
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Arm = Literal["fixed_strong", "low_cost_fallback", "openflow"]
ARMS: tuple[Arm, ...] = ("fixed_strong", "low_cost_fallback", "openflow")


class WorkflowOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    accepted: bool
    billed_micro_usd: int | None = Field(ge=0)
    elapsed_ms: float = Field(ge=0, allow_inf_nan=False)


class WorkflowPair(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    task_id: str = Field(min_length=1)
    group_id: str = Field(min_length=1)
    outcomes: dict[Arm, WorkflowOutcome]


def _percentile(values: list[float], fraction: float) -> float:
    return sorted(values)[max(0, ceil(fraction * len(values)) - 1)]


def _summary(rows: list[WorkflowOutcome]) -> dict:
    accepted = sum(row.accepted for row in rows)
    known_costs = [row.billed_micro_usd for row in rows if row.billed_micro_usd is not None]
    missing = len(rows) - len(known_costs)
    total = sum(known_costs) if missing == 0 else None
    latency = [row.elapsed_ms for row in rows]
    return {
        "attempted": len(rows),
        "accepted": accepted,
        "acceptance_rate": accepted / len(rows),
        "unknown_cost_count": missing,
        "known_charge_subtotal_micro_usd": sum(known_costs),
        "total_billed_micro_usd": total,
        "micro_usd_per_acceptable_completion": total / accepted
        if total is not None and accepted
        else None,
        "p50_elapsed_ms": _percentile(latency, 0.50),
        "p95_elapsed_ms": _percentile(latency, 0.95),
    }


def _interval(draws: list[float], expected: int) -> list[float] | None:
    # An undefined cost in any draw leaves the interval undefined.
    if len(draws) != expected:
        return None
    return [_percentile(draws, 0.025), _percentile(draws, 0.975)]


def evaluate_daily_workflows(
    workflows: list[WorkflowPair], *, draws: int = 5000, seed: int = 139
) -> dict:
    """Aggregate end-to-end paired outcomes and resample related tasks together.

    Cost inputs must describe reconciled charges for the entire workflow. None
    is an unresolved charge; zero must represent an accounted zero charge.
    """
    if not workflows or draws < 1:
        raise ValueError("Require paired workflows and at least one bootstrap draw")
    if len({row.task_id for row in workflows}) != len(workflows):
        raise ValueError("Task IDs must be unique")
    if any(set(row.outcomes) != set(ARMS) for row in workflows):
        raise ValueError("Every workflow must have an outcome for all three arms")

    counts: dict[str, dict[Arm, list[int]]] = defaultdict(lambda: {arm: [0, 0] for arm in ARMS})
    sizes: dict[str, int] = defaultdict(int)
    for row in workflows:
        sizes[row.group_id] += 1
        for arm in ARMS:
            outcome = row.outcomes[arm]
            aggregate = counts[row.group_id][arm]
            aggregate[0] += int(outcome.accepted)
            if outcome.billed_micro_usd is not None:
                aggregate[1] += outcome.billed_micro_usd

    summaries = {arm: _summary([row.outcomes[arm] for row in workflows]) for arm in ARMS}
    baselines = ("low_cost_fallback", "fixed_strong")
    comparison = {
        arm: {
            "acceptance_rate_delta_95_ci": None,
            "cost_per_completion_delta_micro_usd_95_ci": None,
        }
        for arm in baselines
    }
    groups = sorted(counts)
    if len(groups) > 1:
        randomizer = random.Random(seed)
        acceptance_draws: dict[str, list[float]] = {arm: [] for arm in baselines}
        cost_draws: dict[str, list[float]] = {arm: [] for arm in baselines}
        for _ in range(draws):
            sample = randomizer.choices(groups, k=len(groups))
            size = sum(sizes[group] for group in sample)
            accepted = {arm: sum(counts[group][arm][0] for group in sample) for arm in ARMS}
            for baseline in baselines:
                acceptance_draws[baseline].append(
                    (accepted["openflow"] - accepted[baseline]) / size
                )
                if any(
                    summaries[arm]["micro_usd_per_acceptable_completion"] is None
                    or accepted[arm] == 0
                    for arm in ("openflow", baseline)
                ):
                    continue
                cost_draws[baseline].append(
                    sum(counts[group]["openflow"][1] for group in sample) / accepted["openflow"]
                    - sum(counts[group][baseline][1] for group in sample) / accepted[baseline]
                )
        for baseline in baselines:
            comparison[baseline] = {
                "acceptance_rate_delta_95_ci": _interval(acceptance_draws[baseline], draws),
                "cost_per_completion_delta_micro_usd_95_ci": _interval(cost_draws[baseline], draws),
            }
    for baseline in baselines:
        openflow_cost = summaries["openflow"]["micro_usd_per_acceptable_completion"]
        baseline_cost = summaries[baseline]["micro_usd_per_acceptable_completion"]
        comparison[baseline]["acceptance_rate_delta"] = (
            summaries["openflow"]["acceptance_rate"] - summaries[baseline]["acceptance_rate"]
        )
        comparison[baseline]["cost_per_completion_delta_micro_usd"] = (
            None
            if openflow_cost is None or baseline_cost is None
            else openflow_cost - baseline_cost
        )
    return {
        "schema": "openflow-daily-workflow-evaluation-v1",
        "tasks": len(workflows),
        "independent_groups": len(groups),
        "bootstrap_seed": seed,
        "bootstrap_draws": draws if len(groups) > 1 else 0,
        "arms": summaries,
        "openflow_minus_baseline": comparison,
    }

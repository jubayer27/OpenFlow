"""Offline paired evaluation harness for general-chat routing validation.

OpenFlow v1.1 explicitly distinguishes externally validated structured domains
(math, coding, extraction, multiple-choice) from open-ended general chat.
This module provides a strictly offline, leakage-free paired evaluation &
calibration harness so operators/researchers can evaluate general-chat routing
against independent human or blinded rubric scores without fabricating metrics.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatEvalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=128)
    category: Literal["explanation", "summarization", "writing", "brainstorming", "instruction", "other"] = "other"
    baseline_passed: bool
    candidate_passed: bool
    baseline_score: float = Field(ge=0.0, le=1.0)
    candidate_score: float = Field(ge=0.0, le=1.0)
    baseline_tokens: int = Field(ge=0)
    candidate_tokens: int = Field(ge=0)
    baseline_micro_usd: int = Field(ge=0)
    candidate_micro_usd: int = Field(ge=0)
    baseline_usage_known: bool = True
    candidate_usage_known: bool = True
    scorer_kind: Literal["human_blinded", "external_rubric_judge"] = "human_blinded"


def _mcnemar_exact_two_sided(rescued: int, harmed: int) -> float:
    n = rescued + harmed
    if n == 0:
        return 1.0
    k = min(rescued, harmed)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2.0 * tail)


def _wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 1.0)
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, round(center - margin, 6)), min(1.0, round(center + margin, 6)))


def evaluate_general_chat_panel(
    items: list[ChatEvalItem],
    *,
    baseline_name: str,
    candidate_name: str,
    min_independent_groups: int = 30,
) -> dict[str, Any]:
    """Compute paired win/loss, exact McNemar p, cost/token deltas, and readiness gate."""
    if not items:
        raise ValueError("Evaluation panel must contain at least one scored item")
    if len({item.prompt_id for item in items}) != len(items):
        raise ValueError("Duplicate prompt_id values are not allowed in paired evaluation")

    n = len(items)
    groups = {item.group_id for item in items}
    base_pass = sum(1 for it in items if it.baseline_passed)
    cand_pass = sum(1 for it in items if it.candidate_passed)
    rescued = sum(1 for it in items if (not it.baseline_passed) and it.candidate_passed)
    harmed = sum(1 for it in items if it.baseline_passed and (not it.candidate_passed))
    p_val = _mcnemar_exact_two_sided(rescued, harmed)

    known_base = [it for it in items if it.baseline_usage_known]
    known_cand = [it for it in items if it.candidate_usage_known]
    all_usage_known = len(known_base) == n and len(known_cand) == n

    base_mean_tok = sum(it.baseline_tokens for it in known_base) / len(known_base) if known_base else None
    cand_mean_tok = sum(it.candidate_tokens for it in known_cand) / len(known_cand) if known_cand else None
    base_mean_usd = sum(it.baseline_micro_usd for it in known_base) / len(known_base) if known_base else None
    cand_mean_usd = sum(it.candidate_micro_usd for it in known_cand) / len(known_cand) if known_cand else None

    per_category: dict[str, dict[str, Any]] = {}
    for cat in sorted({it.category for it in items}):
        sub = [it for it in items if it.category == cat]
        per_category[cat] = {
            "n": len(sub),
            "baseline_pass_rate": round(sum(it.baseline_passed for it in sub) / len(sub), 4),
            "candidate_pass_rate": round(sum(it.candidate_passed for it in sub) / len(sub), 4),
            "mean_score_delta": round(
                sum(it.candidate_score - it.baseline_score for it in sub) / len(sub), 4
            ),
        }

    blockers: list[str] = []
    if len(groups) < min_independent_groups:
        blockers.append(f"insufficient_independent_groups:{len(groups)}<{min_independent_groups}")
    if not all_usage_known:
        blockers.append("incomplete_usage_accounting")
    if cand_pass < base_pass:
        blockers.append("candidate_trails_baseline_pass_rate")
    if harmed > rescued:
        blockers.append("net_negative_paired_rescue_harm")

    report = {
        "schema": "openflow-general-chat-eval-v1",
        "baseline_name": baseline_name,
        "candidate_name": candidate_name,
        "n_items": n,
        "n_independent_groups": len(groups),
        "scorer_kinds": sorted({it.scorer_kind for it in items}),
        "baseline_pass_rate": round(base_pass / n, 6),
        "baseline_pass_wilson95": list(_wilson_ci(base_pass, n)),
        "candidate_pass_rate": round(cand_pass / n, 6),
        "candidate_pass_wilson95": list(_wilson_ci(cand_pass, n)),
        "pass_rate_delta_pp": round((cand_pass - base_pass) / n * 100.0, 4),
        "mean_rubric_score_delta": round(
            sum(it.candidate_score - it.baseline_score for it in items) / n, 6
        ),
        "paired_rescues": rescued,
        "paired_harms": harmed,
        "mcnemar_exact_p": round(p_val, 8),
        "all_usage_known": all_usage_known,
        "baseline_mean_tokens": round(base_mean_tok, 2) if base_mean_tok is not None else None,
        "candidate_mean_tokens": round(cand_mean_tok, 2) if cand_mean_tok is not None else None,
        "baseline_mean_micro_usd": round(base_mean_usd, 2) if base_mean_usd is not None else None,
        "candidate_mean_micro_usd": round(cand_mean_usd, 2) if cand_mean_usd is not None else None,
        "per_category": per_category,
        "general_chat_validated": len(blockers) == 0,
        "readiness_blockers": blockers,
    }
    report["receipt_sha256"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return report

"""Step-level micro-routing, prefix-preserving handoff, and selective synthesis.

Implements the two core mechanisms of OpenFlow v0.80:
1. Signed-gain micro-routing conditioned on tri-state step verification
   ('truncated', 'unverified_bare', 'equation_mismatch', 'format_invalid', 'step_verified').
2. Harm-free Selective Step-Verified Synthesis (Phi_synth), which prevents
   an escalated call from overwriting a verified initial derivation with a
   collapsed or truncated response.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig, TaskProfile
from computeflow.learned_controller import (
    CandidateContinuationAction,
    ContinuationController,
    ContinuationState,
)
from computeflow.planner import estimate_tokens, plan
from computeflow.tools import synthesize_and_normalize
from computeflow.verifiers import (
    StepState,
    StepVerificationResult,
    extract_verified_prefix_steps,
)

# Out-of-fold empirical net gains on the 80-task NVIDIA v6 panel:
# truncated: +0.625, unverified_bare: +0.194, equation_mismatch: +0.350,
# format_invalid: +0.500, step_verified: -0.056 (negative -> halt!)
DEFAULT_STATE_SIGNED_GAIN: dict[StepState, float] = {
    "truncated": 0.625,
    "format_invalid": 0.500,
    "equation_mismatch": 0.350,
    "unverified_bare": 0.194,
    "step_verified": -0.056,
}


class MicroRouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["stop", "expand_cap", "handoff_model", "resample_step_structured"]
    state: StepState
    estimated_signed_gain: float
    next_plan: Plan | None = None
    preserved_prefix_steps: list[str] = Field(default_factory=list)
    reason: str


def build_step_structured_prompt(
    original_prompt: str,
    *,
    task_family: str | None = None,
    expected_format: str = "text",
    preserved_prefix_steps: list[str] | None = None,
) -> str:
    """Construct a prefix-preserving step-completion or step-decomposition prompt.

    Used for live or interactive compound execution when the initial attempt
    collapsed to a bare 1-line guess or truncated mid-derivation.
    """
    if expected_format == "json" or task_family == "extraction":
        if "json" not in original_prompt.lower():
            return f"{original_prompt.rstrip()}\nReturn only a valid JSON object."
        return original_prompt

    is_math = task_family in ("math", "reasoning") or "####" in original_prompt
    if not is_math:
        return original_prompt

    prefix_block = ""
    if preserved_prefix_steps:
        joined = "\n".join(f"Step {i + 1}: {s}" for i, s in enumerate(preserved_prefix_steps))
        prefix_block = (
            "\nVerified intermediate steps so far:\n"
            f"{joined}\n"
            "Continue from these steps, verify the arithmetic, and complete the derivation.\n"
        )
    else:
        prefix_block = (
            "\nSolve this problem step by step, writing each intermediate calculation on its own line "
            "before giving the final numeric answer after ####.\n"
        )
    return f"{original_prompt.rstrip()}\n{prefix_block}".rstrip()


def decide_micro_route(
    task_profile: TaskProfile,
    budget: ComputeBudget,
    models: tuple[ModelDescriptor, ...],
    policy: PolicyConfig,
    previous_plan: Plan,
    verification: StepVerificationResult,
    *,
    original_prompt: str | None = None,
    expected_format: str = "text",
    previous_answer: str | None = None,
    routing_priority: str = "balanced",
    latency_estimates_ms: dict[str, dict[str, float | int]] | None = None,
    learned_controller: ContinuationController | None = None,
    initial_selector_prob: float = 0.5,
    escalation_selector_prob: float = 0.5,
) -> MicroRouteDecision:
    """Decide whether to stop, expand token cap, or hand off to a stronger model."""
    state = verification.state
    # Paper v1.1 Section III.D: fast-pool confidence upgrade transition.
    # When a small-tier output passes structural verification but the calibrated
    # escalation confidence margin exceeds 0.05, re-classify to low_confidence_small
    # so the learned dual-head continuation controller can evaluate an upgrade.
    effective_state: str = state
    if (
        learned_controller is not None
        and state == "step_verified"
        and previous_plan.tier == "small"
        and (escalation_selector_prob - initial_selector_prob) >= 0.05
    ):
        effective_state = "low_confidence_small"
    signed_gain = DEFAULT_STATE_SIGNED_GAIN.get(state, 0.0)
    if learned_controller is not None and effective_state != "step_verified":
        rem_micro_usd = (
            int(budget.max_cost_usd * 1_000_000)
            if budget.max_cost_usd is not None
            else 1_000_000
        )
        ctrl_state = ContinuationState(
            verifier_state=effective_state,
            task_family=task_profile.family,
            step_count=verification.step_count,
            has_delimiter=verification.has_delimiter,
            equation_mismatch_count=verification.equation_mismatch_count,
            remaining_tokens=budget.max_total_tokens or 4096,
            remaining_micro_usd=rem_micro_usd,
            remaining_calls=budget.max_model_calls,
            initial_tier=previous_plan.tier,
            prompt_length_chars=len(original_prompt) if original_prompt else 0,
            initial_selector_prob=initial_selector_prob,
            escalation_selector_prob=escalation_selector_prob,
        )
        candidates = [
            CandidateContinuationAction(action="stop"),
            CandidateContinuationAction(
                action="expand_cap",
                target_tier=previous_plan.tier,
                target_max_tokens=max(2048, previous_plan.max_output_tokens * 2),
                estimated_tokens=max(2048, previous_plan.max_output_tokens * 2),
                estimated_micro_usd=previous_plan.reserved_micro_usd,
            ),
            CandidateContinuationAction(
                action="handoff_worker",
                target_tier="large",
                target_max_tokens=2048,
                estimated_tokens=2048,
                estimated_micro_usd=max(previous_plan.reserved_micro_usd, 1000),
            ),
        ]
        learned_est = learned_controller.recommend(ctrl_state, candidates)
        signed_gain = learned_est.expected_signed_gain
        if learned_est.action == "stop":
            return MicroRouteDecision(
                action="stop",
                state=state,
                estimated_signed_gain=signed_gain,
                next_plan=None,
                reason=f"learned_controller_stop:{learned_est.controller_id}",
            )

    if effective_state == "step_verified" or signed_gain <= policy.minimum_quality_gain:
        return MicroRouteDecision(
            action="stop",
            state=state,
            estimated_signed_gain=signed_gain,
            next_plan=None,
            reason="step_verified_halt_no_positive_escalation_gain",
        )

    prefix_steps = extract_verified_prefix_steps(previous_answer)
    step_profile = task_profile
    if original_prompt is not None:
        next_prompt = build_step_structured_prompt(
            original_prompt,
            task_family=task_profile.family,
            expected_format=expected_format,
            preserved_prefix_steps=prefix_steps,
        )
        step_profile = task_profile.model_copy(
            update={
                "context_tokens": max(
                    task_profile.context_tokens, estimate_tokens(next_prompt)
                )
            }
        )
    elif prefix_steps:
        extra_tokens = estimate_tokens("\n".join(prefix_steps)) + 32
        step_profile = task_profile.model_copy(
            update={"context_tokens": task_profile.context_tokens + extra_tokens}
        )

    current_model = next((m for m in models if m.id == previous_plan.model_id), None)
    tiers = ("small", "medium", "large")
    current_tier = previous_plan.tier if previous_plan.tier in tiers else "small"

    # Case 1: Reasoning-token / length truncation -> expand cap first (or upgrade tier + cap)
    if state == "truncated" and policy.adaptive_tokens:
        target_allowance = policy.escalation_output_allowance or max(
            2048, previous_plan.max_output_tokens * 4
        )
        if current_model is not None:
            target_allowance = min(current_model.output_limit, target_allowance)
        desired_tier = current_tier
        # If the small/medium model already exhausted a high cap, upgrade tier too
        if (
            target_allowance <= previous_plan.max_output_tokens
            and policy.escalation_enabled
            and current_tier != "large"
        ):
            desired_tier = tiers[tiers.index(current_tier) + 1]
            target_allowance = policy.escalation_output_allowance or 2048

        candidate = plan(
            step_profile,
            budget,
            models,
            policy,
            desired_tier=desired_tier,
            output_allowance=target_allowance,
            revision=previous_plan.revision + 1,
            routing_priority=routing_priority,
            latency_estimates_ms=latency_estimates_ms,
        )
        if candidate is not None and (
            candidate.model_id != previous_plan.model_id
            or candidate.max_output_tokens > previous_plan.max_output_tokens
        ):
            candidate.reason = "micro_route_cap_expansion_after_truncation"
            candidate.selection_basis = "compound_signed_gain_truncation_recovery"
            return MicroRouteDecision(
                action="expand_cap",
                state=state,
                estimated_signed_gain=signed_gain,
                next_plan=candidate,
                preserved_prefix_steps=prefix_steps,
                reason=candidate.reason,
            )

    # Case 2: Unverified bare answer, equation mismatch, or format failure
    # Try upgrading model tier and/or expanding output allowance to encourage full step derivation
    target_allowance = policy.escalation_output_allowance or max(
        2048, previous_plan.max_output_tokens * 4
    )
    desired_tier = current_tier
    if policy.escalation_enabled and current_tier != "large":
        desired_tier = tiers[tiers.index(current_tier) + 1]

    candidate = plan(
        step_profile,
        budget,
        models,
        policy,
        desired_tier=desired_tier,
        output_allowance=target_allowance,
        revision=previous_plan.revision + 1,
        routing_priority=routing_priority,
        latency_estimates_ms=latency_estimates_ms,
    )
    if candidate is None and policy.escalation_enabled and desired_tier == "medium":
        candidate = plan(
            step_profile,
            budget,
            models,
            policy,
            desired_tier="large",
            output_allowance=target_allowance,
            revision=previous_plan.revision + 1,
            routing_priority=routing_priority,
            latency_estimates_ms=latency_estimates_ms,
        )
    if candidate is not None and (
        candidate.model_id != previous_plan.model_id
        or candidate.max_output_tokens != previous_plan.max_output_tokens
    ):
        action_kind: Literal["handoff_model", "resample_step_structured"] = (
            "handoff_model"
            if candidate.model_id != previous_plan.model_id
            else "resample_step_structured"
        )
        candidate.reason = f"micro_route_{action_kind}_after_{state}"
        candidate.selection_basis = f"compound_signed_gain_{state}"
        return MicroRouteDecision(
            action=action_kind,
            state=state,
            estimated_signed_gain=signed_gain,
            next_plan=candidate,
            preserved_prefix_steps=prefix_steps,
            reason=candidate.reason,
        )

    return MicroRouteDecision(
        action="stop",
        state=state,
        estimated_signed_gain=signed_gain,
        next_plan=None,
        reason="no_feasible_escalation_action_in_budget",
    )


def selective_step_verified_synthesis(
    prompt: str,
    candidates: list[tuple[str | None, StepVerificationResult]],
    *,
    expected_format: str = "text",
    task_family: str | None = None,
    apply_normalization: bool = True,
) -> tuple[str | None, int, str]:
    """Select and normalize the best candidate response using Phi_synth.

    Returns (final_answer, selected_index, selection_reason).
    Guarantees that a later unverified bare guess or truncated attempt never
    overwrites an earlier step-verified or format-valid answer.
    """
    if not candidates:
        return None, -1, "no_candidates"

    def _rank_key(idx_item: tuple[int, tuple[str | None, StepVerificationResult]]) -> tuple:
        idx, (ans, ver) = idx_item
        has_ans = ans is not None and bool(ans.strip())
        state_rank = {
            "step_verified": 4,
            "unverified_bare": 2,
            "equation_mismatch": 1,
            "format_invalid": 0,
            "truncated": -1,
        }.get(ver.state, 0)
        return (
            has_ans,
            state_rank,
            int(ver.strict_format_valid or ver.normalized_format_valid),
            round(ver.confidence, 4),
            # If states tie at step_verified or unverified_bare, prefer the earlier candidate (zero harm);
            # if initial was truncated, prefer the later attempt.
            -idx if state_rank >= 2 else idx,
        )

    best_idx, (best_ans, best_ver) = max(enumerate(candidates), key=_rank_key)
    if best_ans is None:
        return None, best_idx, "all_candidates_empty"

    if apply_normalization:
        normalized = synthesize_and_normalize(
            prompt, best_ans, expected_format=expected_format, task_family=task_family
        )
    else:
        normalized = best_ans

    if best_idx == 0 and len(candidates) > 1:
        reason = f"retained_initial_{best_ver.state}_rejected_unverified_escalation"
    elif best_idx > 0:
        reason = f"accepted_escalated_{best_ver.state}_at_step_{best_idx + 1}"
    else:
        reason = f"single_step_{best_ver.state}"
    return normalized, best_idx, reason

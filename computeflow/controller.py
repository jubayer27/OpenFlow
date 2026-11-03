"""Bounded adaptive mock controller; hidden evaluation never enters runtime state."""

import asyncio
import hashlib
import json
import time
from dataclasses import asdict
from uuid import uuid4

from computeflow import live_provider
from computeflow.contracts import (
    ExecuteRequest,
    ExecuteResult,
    PolicyConfig,
    RequestStatus,
    Usage,
    UtilityEstimate,
)
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.generation import current_settings
from computeflow.planner import plan, profile
from computeflow.policies import ensure_defaults
from computeflow.provider import MockProvider
from computeflow.registry import catalog
from computeflow.research.data import digest
from computeflow.research.quality import QualityArtifact, response_estimate, select_action
from computeflow.storage import Store


def create_request(request: ExecuteRequest, store: Store) -> str:
    request_id = str(uuid4())
    digest = hashlib.sha256(request.prompt.encode()).hexdigest()
    # Prompt is transient; only its hash and nonsecret configuration are retained.
    config = request.model_dump(mode="json", exclude={"prompt", "messages", "metadata"})
    store.create(request_id, digest, config)
    store.event(
        request_id,
        "accepted",
        {
            "prompt_sha256": digest,
            "policy": request.policy,
            "constraints": config["constraints"],
            "synthetic": request.execution_mode == "mock",
        },
    )
    return request_id


async def execute(
    request: ExecuteRequest,
    store: Store,
    request_id: str | None = None,
    started_at: float | None = None,
    quality_artifact: QualityArtifact | None = None,
    initial_output_allowance: int | None = None,
) -> ExecuteResult:
    if request.execution_mode == "live" and (
        request.constraints.max_cost_usd is None or request.constraints.accounting_mode != "best_effort"
    ):
        raise ValueError("Live requests require an explicit cost cap and best_effort accounting")
    started_at = started_at if started_at is not None else time.monotonic()
    ensure_defaults(store)
    stored_policy = store.get_policy(request.policy)
    if stored_policy is None:
        raise ValueError("Unknown policy revision")
    policy = PolicyConfig.model_validate(stored_policy["config"])
    if policy.routing_mode == "calibrated" and (
        quality_artifact is None or policy.quality_artifact_sha256 != quality_artifact.sha256
    ):
        raise ValueError("Calibrated policy requires its exact frozen quality artifact")
    if initial_output_allowance is not None and initial_output_allowance < 1:
        raise ValueError("Initial output allowance must be positive")
    task_profile = profile(request.prompt)
    if request.task_family is not None:
        task_profile = task_profile.model_copy(update={"family": request.task_family})
    models = tuple(
        model
        for model in catalog(store, request.execution_mode)
        if request.model_pool is None or model.id in request.model_pool
    )
    if quality_artifact is not None and (
        quality_artifact.synthetic != (request.execution_mode == "mock")
        or quality_artifact.model_snapshot_sha256 != digest(sorted(
            [m.model_dump() for m in models], key=lambda m: m["id"]))
    ):
        raise ValueError("Quality artifact evidence/model snapshot mismatch")
    request_id = request_id or create_request(request, store)
    ledger = DurableBudgetLedger(request.constraints, store, request_id)
    store.set_status(request_id, "planning")
    store.event(request_id, "profiled", task_profile.model_dump())
    store.event(
        request_id,
        "policy_snapshot",
        {
            "id": request.policy,
            "checksum": stored_policy["checksum"],
            "config": policy.model_dump(),
            "routing_priority": request.routing_priority,
            "models": [model.model_dump() for model in models],
        },
    )
    deadline = (
        None
        if request.constraints.max_latency_ms is None
        else started_at + request.constraints.max_latency_ms / 1000
    )
    plans = []
    evaluations = []
    answer = None
    aggregate_usage = Usage(input_tokens=0, output_tokens=0)
    unknown_usage = False
    reported_costs_only = True
    status = RequestStatus.ABSTAINED
    stop_reason = "no_feasible_plan"
    latency_estimates_ms = store.recent_model_latency_stats()
    selected = select_action(
        quality_artifact, task_profile, ledger.remaining_budget(), models, policy
    ) if policy.routing_mode == "calibrated" else plan(
        task_profile,
        ledger.remaining_budget(),
        models,
        policy,
        routing_priority=request.routing_priority,
        latency_estimates_ms=latency_estimates_ms,
        output_allowance=initial_output_allowance,
    )
    active_action = None
    active_model = None

    try:
        for step in range(policy.max_steps):
            if deadline is not None and time.monotonic() >= deadline:
                status, stop_reason = (
                    RequestStatus.DEADLINE_EXCEEDED,
                    "deadline_expired_before_dispatch",
                )
                break
            if selected is None:
                status, stop_reason = RequestStatus.BUDGET_EXHAUSTED, "no_feasible_action"
                break
            action_id = str(uuid4())
            if not ledger.reserve(action_id, selected):
                status, stop_reason = RequestStatus.BUDGET_EXHAUSTED, "reservation_rejected"
                break
            plans.append(selected)
            model = next(model for model in models if model.id == selected.model_id)
            active_action, active_model = action_id, model
            store.event(request_id, "planned", selected.model_dump())
            store.event(
                request_id,
                "reserved",
                {
                    "action_id": action_id,
                    "plan_revision": selected.revision,
                    "budget": asdict(ledger.snapshot()),
                },
            )
            store.set_status(request_id, "executing")
            store.event(
                request_id,
                "dispatch_started",
                {
                    "action_id": action_id,
                    "model_id": model.id,
                    "elapsed_ms": (time.monotonic() - started_at) * 1000,
                },
            )
            timeout = None if deadline is None else max(0, deadline - time.monotonic())
            try:
                dispatch_started = time.monotonic()
                generation = (
                    MockProvider().generate(
                        request.prompt,
                        selected.max_output_tokens,
                        model_id=model.id,
                        scenario=request.mock_scenario,
                        expected_format=request.expected_format,
                        attempt=step + 1,
                    ) if model.synthetic else live_provider.generate(
                        store, model, request.prompt, selected.max_output_tokens,
                        **({"messages": request.messages} if request.messages is not None else {}),
                    )
                )
                observation = await asyncio.wait_for(generation, timeout=timeout)
            except TimeoutError:
                ledger.settle(action_id, None, model)
                active_action = None
                unknown_usage = True
                status, stop_reason = (
                    RequestStatus.DEADLINE_EXCEEDED,
                    "local_deadline_exceeded_usage_unknown",
                )
                store.event(
                    request_id,
                    "deadline_exceeded",
                    {"action_id": action_id, "usage_status": "unknown"},
                )
                break
            ledger.settle(action_id, observation.usage, model)
            action_latency_ms = round((time.monotonic() - dispatch_started) * 1000, 2)
            active_action = None
            if observation.usage is None or not observation.usage.known:
                unknown_usage = True
            else:
                aggregate_usage.input_tokens += observation.usage.input_tokens
                aggregate_usage.output_tokens += observation.usage.output_tokens
                aggregate_usage.reasoning_tokens += observation.usage.reasoning_tokens
                reported_costs_only &= observation.usage.reported_cost_micro_usd is not None
            if observation.answer is not None:
                answer = observation.answer
            store.event(
                request_id,
                "settled",
                {
                    "action_id": action_id,
                    "model_id": model.id,
                    "finish_reason": observation.finish_reason,
                    "error": observation.error,
                    "latency_ms": action_latency_ms,
                    "usage": observation.usage.model_dump() if observation.usage else None,
                    "budget": asdict(ledger.snapshot()),
                },
            )
            trigger = observation.error or (
                "truncation" if observation.finish_reason == "length" else None
            )
            if observation.error:
                estimate = UtilityEstimate(
                    validity="invalid", signal="provider_error", failure_category="provider_failure"
                )
            elif observation.finish_reason == "length":
                estimate = UtilityEstimate(
                    validity="invalid",
                    signal="finish_reason_length",
                    failure_category="insufficient_tokens",
                )
            elif (
                request.expected_format == "json"
                and policy.verification_enabled
                and (
                    policy.verification_mode == "always"
                    or selected.quality_lower is None
                    or selected.quality_lower < policy.quality_target
                )
                and ledger.reserve_verification()
            ):
                store.event(
                    request_id,
                    "verification_started",
                    {
                        "kind": "local_json_parse",
                        "model_call": False,
                        "budget": asdict(ledger.snapshot()),
                    },
                )
                try:
                    json.loads(observation.answer or "")
                except (ValueError, TypeError):
                    trigger = "format_failure"
                    estimate = UtilityEstimate(
                        validity="invalid", signal="json_parse", failure_category="format_failure"
                    )
                else:
                    estimate = UtilityEstimate(validity="valid", signal="json_parse")
            else:
                estimate = UtilityEstimate(validity="unchecked", signal="finish_reason_stop")
            if policy.routing_mode == "calibrated":
                signal = (
                    "error" if observation.error else "length"
                    if observation.finish_reason == "length" else "json_invalid"
                    if estimate.validity == "invalid" else "json_valid"
                    if estimate.validity == "valid" else "stop"
                )
                prediction = response_estimate(quality_artifact, task_profile, selected, signal)
                if prediction is not None:
                    estimate.quality_hat = prediction.probability
                    estimate.quality_lower, estimate.quality_upper = prediction.lower, prediction.upper
                    estimate.uncertainty = prediction.upper - prediction.lower
                    estimate.calibration_revision = quality_artifact.sha256
                elif selected.quality_hat is not None:
                    estimate.quality_hat = selected.quality_hat
                    estimate.quality_lower, estimate.quality_upper = 0.0, 1.0
                    estimate.calibration_revision = quality_artifact.sha256
            evaluations.append(estimate)
            store.event(request_id, "estimated", estimate.model_dump())
            if ledger.snapshot().violations:
                status, stop_reason = RequestStatus.ABSTAINED, "provider_exceeded_reservation"
                break
            if observation.error and current_settings().stop_on_provider_error:
                status, stop_reason = RequestStatus.PROVIDER_FAILED, "study_stopped_after_provider_error"
                break
            if unknown_usage and (
                request.constraints.accounting_mode == "strict" or request.execution_mode == "live"
            ):
                status = (
                    RequestStatus.PROVIDER_FAILED if observation.error else RequestStatus.COMPLETED
                )
                stop_reason = "usage_unknown_no_further_dispatch"
                break
            if policy.routing_mode == "calibrated":
                current = (
                    (0.0, 0.0, 0.0) if observation.answer is None or signal == "json_invalid"
                    else (estimate.quality_hat or 0.0,
                          estimate.quality_lower or 0.0,
                          estimate.quality_upper if estimate.quality_upper is not None else 1.0)
                )
                next_plan = select_action(
                    quality_artifact, task_profile, ledger.remaining_budget(), models, policy,
                    previous=selected, signal=signal, revision=len(plans) + 1,
                    current_quality=current,
                ) if step + 1 < policy.max_steps else None
                if next_plan is None:
                    status = RequestStatus.COMPLETED if answer is not None and not trigger else (
                        RequestStatus.PROVIDER_FAILED if observation.error else RequestStatus.ABSTAINED
                    )
                    stop_reason = "calibrated_stop_no_justified_feasible_gain"
                    break
                next_plan.reason = f"conditional_gain_after_{signal}"
                store.event(request_id, "replanned", {
                    "reason": next_plan.reason, "previous": selected.model_dump(),
                    "next": next_plan.model_dump(), "estimate_status": next_plan.estimate_status,
                    "reservation_admitted": False,
                })
                selected = next_plan
                continue
            if not trigger:
                status = RequestStatus.COMPLETED
                stop_reason = (
                    "format_valid_correctness_unmeasured"
                    if estimate.validity == "valid"
                    else "completed_unverified"
                )
                break
            if policy.routing_mode in ("static", "always_small", "always_medium", "always_large"):
                status = (
                    RequestStatus.PROVIDER_FAILED if observation.error else RequestStatus.ABSTAINED
                )
                stop_reason = f"static_policy_stopped:{trigger}"
                break
            tier = selected.tier
            allowance = selected.max_output_tokens
            if trigger == "truncation" and policy.adaptive_tokens:
                allowance = min(model.output_limit, allowance * 2)
                if allowance == selected.max_output_tokens:
                    selected = None
                    continue
            elif policy.escalation_enabled:
                tiers = ("small", "medium", "large")
                if tier == "large":
                    selected = None
                    continue
                tier = tiers[tiers.index(tier) + 1]
                if policy.escalation_output_allowance is not None:
                    allowance = policy.escalation_output_allowance
            else:
                selected = None
                continue
            next_plan = plan(
                task_profile,
                ledger.remaining_budget(),
                models,
                policy,
                desired_tier=tier,
                output_allowance=allowance,
                revision=len(plans) + 1,
                routing_priority=request.routing_priority,
                latency_estimates_ms=latency_estimates_ms,
            )
            if next_plan:
                next_plan.reason = trigger
                store.event(
                    request_id,
                    "replanned",
                    {
                        "reason": trigger,
                        "previous": selected.model_dump(),
                        "next": next_plan.model_dump(),
                        "estimate_status": "heuristic_uncalibrated",
                        "reservation_admitted": False,
                    },
                )
            selected = next_plan
        else:
            status, stop_reason = RequestStatus.ABSTAINED, "controller_step_cap"
    except asyncio.CancelledError:
        if active_action is not None:
            ledger.settle(active_action, None, active_model)
            unknown_usage = True
        status, stop_reason = (
            RequestStatus.CANCELLED,
            "cancelled_usage_unknown" if unknown_usage else "cancelled",
        )
    except Exception:  # noqa: BLE001 - terminal boundary must preserve uncertain dispatched usage.
        if active_action is not None:
            ledger.settle(active_action, None, active_model)
            unknown_usage = True
        status, stop_reason = (
            RequestStatus.FAILED,
            "internal_error_usage_unknown" if unknown_usage else "internal_error",
        )
    snapshot = ledger.snapshot()
    result = ExecuteResult(
        request_id=request_id,
        trace_id=request_id,
        status=status,
        answer=answer,
        stop_reason=stop_reason,
        profile=task_profile,
        initial_plan=plans[0] if plans else None,
        final_plan=plans[-1] if plans else None,
        usage=None if unknown_usage else aggregate_usage,
        cost_micro_usd=snapshot.consumed_micro_usd,
        budget=asdict(snapshot),
        elapsed_ms=round((time.monotonic() - started_at) * 1000, 2),
        plans=plans,
        evaluations=evaluations,
        violations=snapshot.violations,
        policy_revision=request.policy,
        synthetic=request.execution_mode == "mock",
        cost_basis="synthetic_prices" if request.execution_mode == "mock" else (
            "unknown" if unknown_usage else "provider_reported" if reported_costs_only and plans
            else "user_price_estimate"
        ),
        uncertainty="mock response is not externally scored" if request.execution_mode == "mock"
        else "Routing/token estimates and user prices are unverified; remote billing is not guaranteed",
    )
    store.event(
        request_id,
        "finished",
        {
            "status": status,
            "stop_reason": stop_reason,
            "elapsed_ms": result.elapsed_ms,
            "budget": result.budget,
        },
    )
    store.finish(request_id, status, result.model_dump_json())
    return result

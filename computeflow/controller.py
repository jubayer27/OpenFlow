"""Bounded adaptive mock controller; hidden evaluation never enters runtime state."""

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from uuid import uuid4

from computeflow import live_provider
from computeflow.contracts import (
    ChatMessage,
    ExecuteRequest,
    ExecuteResult,
    PolicyConfig,
    RequestStatus,
    ToolCall,
    Usage,
    UtilityEstimate,
    context_text,
    count_message_images,
    message_text,
)
from computeflow.dag import compile_workflow_dag
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.generation import current_settings, patient_http
from computeflow.learned_controller import get_runtime_continuation_controller
from computeflow.learned_selector import InitialSelectorBridge
from computeflow.local_brain import (
    SubTaskDAGPlan,
    allocate_bard_sr,
    resolve_node_output_harm_free,
    verify_and_plan_surgical_repair,
)
from computeflow.micro_router import (
    build_step_structured_prompt,
    decide_micro_route,
    selective_step_verified_synthesis,
)
from computeflow.planner import (
    estimate_cost,
    estimate_tokens,
    estimate_tool_schema_tokens,
    missing_price,
    plan,
    profile,
    reservation_input_tokens,
)
from computeflow.policies import ensure_defaults
from computeflow.provider import MockProvider
from computeflow.registry import catalog
from computeflow.research.data import digest
from computeflow.research.quality import QualityArtifact, response_estimate, select_action
from computeflow.storage import Store
from computeflow.task_router import analyze
from computeflow.verifiers import StepVerificationResult, verify_step_structure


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
    initial_selector: InitialSelectorBridge | None = None,
    *,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
) -> ExecuteResult:
    if request.execution_mode == "live" and (
        request.constraints.max_cost_usd is None or request.constraints.accounting_mode != "best_effort"
    ):
        raise ValueError("Live requests require an explicit cost cap and best_effort accounting")
    initial_output_allowance = initial_output_allowance or request.max_output_tokens
    started_at = started_at if started_at is not None else time.monotonic()
    ensure_defaults(store)
    stored_policy = store.get_policy(request.policy)
    if stored_policy is None:
        raise ValueError("Unknown policy revision")
    policy = PolicyConfig.model_validate(stored_policy["config"])
    if policy.initial_selector_sha256 is not None:
        if request.execution_mode != "mock":
            raise ValueError("Historical initial-selector integration is offline-only")
        if (
            initial_selector is None
            or initial_selector.artifact_sha256 != policy.initial_selector_sha256
            or initial_selector.bindings_sha256 != policy.initial_selector_bindings_sha256
        ):
            raise ValueError("Compound policy requires its exact selector and worker bindings")
    elif initial_selector is not None:
        raise ValueError("Selector injection requires an explicitly pinned compound policy")
    if policy.routing_mode == "calibrated" and (
        quality_artifact is None or policy.quality_artifact_sha256 != quality_artifact.sha256
    ):
        raise ValueError("Calibrated policy requires its exact frozen quality artifact")
    if initial_output_allowance is not None and initial_output_allowance < 1:
        raise ValueError("Initial output allowance must be positive")
    user_prompt_text = message_text(request.messages[-1]) if request.messages else request.prompt
    image_count = count_message_images(request.messages)
    requires_vision = image_count > 0
    requires_tools = bool(request.tools and request.tool_choice != "none")
    task_analysis = (
        analyze(user_prompt_text)
        if policy.routing_mode in ("task_aware", "compound", "bard_sr")
        else None
    )
    task_profile = (
        task_analysis.to_profile().model_copy(
            update={"context_tokens": estimate_tokens(request.prompt)}
        )
        if task_analysis
        else profile(request.prompt)
    )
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
    if task_analysis is not None:
        # Prompt-free category/score explanation only.
        store.event(request_id, "task_analysis", task_analysis.model_dump())
    active_prompt = request.prompt
    workflow_dag = (
        compile_workflow_dag(task_profile, request.constraints)
        if policy.routing_mode == "compound"
        else None
    )
    if workflow_dag is not None:
        if request.messages is None or task_profile.family != "general" or request.expected_format == "json":
            active_prompt = build_step_structured_prompt(
                user_prompt_text,
                task_family=task_profile.family,
                expected_format=request.expected_format,
            )
            task_profile = task_profile.model_copy(
                update={
                    "context_tokens": max(
                        task_profile.context_tokens, estimate_tokens(active_prompt)
                    )
                }
            )
        store.event(request_id, "dag_compiled", workflow_dag.model_dump())
    bard_dag: SubTaskDAGPlan | None = None
    if policy.routing_mode == "bard_sr":
        bard_dag = allocate_bard_sr(
            user_prompt_text,
            request.constraints,
            models,
            policy,
            expected_format=request.expected_format,
            task_family_override=request.task_family,
            quality_floor=min(0.65, policy.quality_target * 0.7),
        )
        # Emit prompt-free sub-task DAG allocation receipt
        store.event(
            request_id,
            "bard_sr_allocated",
            {
                "brain_version": bard_dag.brain_version,
                "decomposition_source": bard_dag.decomposition_source,
                "is_multi_node": bard_dag.is_multi_node,
                "node_count": len(bard_dag.nodes),
                "nodes": [
                    {
                        "node_id": n.node_id,
                        "family": n.family,
                        "difficulty": n.difficulty,
                        "criticality": n.criticality,
                        "verifier_kind": n.verifier_kind,
                        "depends_on": n.depends_on,
                    }
                    for n in bard_dag.nodes
                ],
                "assignments": {
                    k: v.model_dump() for k, v in bard_dag.assignments.items()
                },
                "aggregate_quality_lower": bard_dag.aggregate_quality_lower,
                "quality_floor_satisfied": bard_dag.quality_floor_satisfied,
                "abstain_reason": bard_dag.abstain_reason,
            },
        )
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
    compound_candidates: list[tuple[str | None, StepVerificationResult]] = []
    answer = None
    collected_tool_calls: list[ToolCall] = []
    aggregate_usage = Usage(input_tokens=0, output_tokens=0)
    unknown_usage = False
    reported_costs_only = True
    last_provider_error = None
    status = RequestStatus.ABSTAINED
    stop_reason = "no_feasible_plan"
    latency_estimates_ms = store.recent_model_latency_stats()
    initial_models = (
        tuple(m for m in models if m.id == request.preferred_initial_model_id)
        if request.preferred_initial_model_id
        else models
    )
    selected = (
        select_action(
            quality_artifact, task_profile, ledger.remaining_budget(), initial_models, policy
        )
        if policy.routing_mode == "calibrated"
        else (
            bard_dag.assignments[bard_dag.nodes[0].node_id].primary_plan
            if (
                policy.routing_mode == "bard_sr"
                and bard_dag is not None
                and bard_dag.quality_floor_satisfied
                and bard_dag.nodes
            )
            else None
        )
        if policy.routing_mode == "bard_sr"
        else plan(
            task_profile,
            ledger.remaining_budget(),
            initial_models,
            policy,
            routing_priority=request.routing_priority,
            latency_estimates_ms=latency_estimates_ms,
            output_allowance=initial_output_allowance,
            requires_tools=requires_tools,
            requires_vision=requires_vision,
            image_count=image_count,
            tools=request.tools,
        )
    )
    active_action = None
    active_model = None
    selector_stop_reason = None
    if initial_selector is not None:
        if deadline is not None and time.monotonic() >= deadline:
            selected = None
            selector_stop_reason = "deadline_expired_before_selector"
        else:
            selector_result = initial_selector.select(
                request.prompt, task_profile, ledger.remaining_budget(), models, policy, ledger,
                lambda event, payload: store.event(request_id, event, payload),
                output_allowance=initial_output_allowance,
                routing_priority=request.routing_priority, latency_estimates_ms=latency_estimates_ms,
            )
            selected = selector_result.plan
            unknown_usage = selector_result.usage_unknown
            selector_stop_reason = selector_result.reason if selected is None else None
    bard_node_idx = 0
    bard_node_candidates: dict[str, list[tuple[str | None, StepVerificationResult]]] = {}
    bard_completed_outputs: list[tuple[str, str]] = []
    if policy.routing_mode == "bard_sr" and bard_dag is not None:
        if not bard_dag.quality_floor_satisfied:
            stop_reason = bard_dag.abstain_reason or "insufficient_budget_for_quality_floor"
        elif bard_dag.nodes:
            first_node = bard_dag.nodes[0]
            active_prompt = build_step_structured_prompt(
                first_node.sub_prompt,
                task_family=first_node.family,
                expected_format=first_node.expected_format,
            )

    try:
        for step in range(policy.max_steps):
            if deadline is not None and time.monotonic() >= deadline:
                status, stop_reason = (
                    RequestStatus.DEADLINE_EXCEEDED,
                    "deadline_expired_before_dispatch",
                )
                break
            if selected is None:
                if selector_stop_reason is not None:
                    status, stop_reason = RequestStatus.ABSTAINED, selector_stop_reason
                    break
                if (
                    policy.routing_mode == "bard_sr"
                    and bard_dag is not None
                    and not bard_dag.quality_floor_satisfied
                ):
                    status = RequestStatus.ABSTAINED
                    stop_reason = (
                        bard_dag.abstain_reason
                        or "insufficient_budget_for_quality_floor"
                    )
                else:
                    status, stop_reason = RequestStatus.BUDGET_EXHAUSTED, "no_feasible_action"
                break
            model = next(model for model in models if model.id == selected.model_id)
            # Preserve conversation roles/history while actually sending the controller's
            # current subtask/repair instruction. Reserve the entire dispatched payload.
            dispatch_prompt = active_prompt
            if policy.routing_mode == "bard_sr" and bard_completed_outputs:
                dispatch_prompt = "".join(
                    f"Prior accepted output from {title}:\n{output}\n\n"
                    for title, output in bard_completed_outputs
                ) + active_prompt
            dispatch_messages = request.messages
            if request.messages is not None and dispatch_prompt != request.prompt:
                if policy.routing_mode == "compound" and request.messages[-1].role == "user":
                    dispatch_messages = [
                        *request.messages[:-1],
                        ChatMessage(role="user", content=dispatch_prompt),
                    ]
                else:
                    dispatch_messages = [
                        *request.messages,
                        ChatMessage(role="user", content=dispatch_prompt),
                    ]
            dispatch_text = context_text(dispatch_messages) if dispatch_messages else dispatch_prompt
            if policy.routing_mode == "bard_sr" and initial_output_allowance is not None:
                selected = selected.model_copy(update={
                    "max_output_tokens": min(initial_output_allowance, model.output_limit)
                })
            tool_bound = estimate_tool_schema_tokens(request.tools, synthetic=model.synthetic)
            input_bound = (
                reservation_input_tokens(profile(dispatch_text), model)
                + image_count * model.max_tokens_per_image
                + tool_bound
            )
            if input_bound + selected.max_output_tokens > model.context_limit:
                status, stop_reason = RequestStatus.BUDGET_EXHAUSTED, "full_context_exceeds_worker_limit"
                break
            selected = selected.model_copy(update={
                "estimated_input_tokens": input_bound,
                "reserved_tokens": input_bound + selected.max_output_tokens,
                "reserved_micro_usd": estimate_cost(model, input_bound, selected.max_output_tokens),
            })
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
                    # Prompt-free node pointer so the dashboard flow view can
                    # light up the correct sub-task lane in real time.
                    **(
                        {"node_id": bard_dag.nodes[bard_node_idx].node_id}
                        if policy.routing_mode == "bard_sr"
                        and bard_dag is not None
                        and bard_node_idx < len(bard_dag.nodes)
                        else {}
                    ),
                },
            )
            timeout = None if deadline is None else max(0, deadline - time.monotonic())
            try:
                dispatch_started = time.monotonic()
                extra_live_kwargs: dict[str, object] = {}
                if request.ollama_reasoning_effort is not None:
                    extra_live_kwargs["ollama_reasoning_effort"] = request.ollama_reasoning_effort
                if dispatch_messages is not None:
                    extra_live_kwargs["messages"] = dispatch_messages
                if request.tools is not None:
                    extra_live_kwargs["tools"] = request.tools
                if request.tool_choice is not None:
                    extra_live_kwargs["tool_choice"] = request.tool_choice
                if stream:
                    extra_live_kwargs["stream"] = True
                if on_delta is not None:
                    extra_live_kwargs["on_delta"] = on_delta
                extra_mock_kwargs: dict[str, object] = {}
                if request.tools is not None:
                    extra_mock_kwargs["tools"] = request.tools
                if request.tool_choice is not None:
                    extra_mock_kwargs["tool_choice"] = request.tool_choice
                if on_delta is not None:
                    extra_mock_kwargs["on_delta"] = on_delta
                generation = (
                    MockProvider().generate(
                        dispatch_prompt,
                        selected.max_output_tokens,
                        model_id=model.id,
                        scenario=request.mock_scenario,
                        expected_format=request.expected_format,
                        attempt=step + 1,
                        **extra_mock_kwargs,
                    ) if model.synthetic else live_provider.generate(
                        store, model, dispatch_prompt, selected.max_output_tokens,
                        **extra_live_kwargs,
                    )
                )
                with patient_http():
                    observation = await asyncio.wait_for(generation, timeout=timeout)
                last_provider_error = observation.error or missing_price(
                    model, observation.usage
                )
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
            if observation.tool_calls:
                if not ledger.reserve_tool(len(observation.tool_calls)):
                    status, stop_reason = RequestStatus.BUDGET_EXHAUSTED, "tool_call_budget_exhausted"
                    store.event(
                        request_id,
                        "tool_calls_rejected",
                        {"requested": len(observation.tool_calls), "budget": asdict(ledger.snapshot())},
                    )
                    break
                collected_tool_calls = list(observation.tool_calls)
                store.event(
                    request_id,
                    "tool_calls_emitted",
                    {
                        "action_id": action_id,
                        "count": len(collected_tool_calls),
                        "names": [tc.function.name for tc in collected_tool_calls],
                        "budget": asdict(ledger.snapshot()),
                    },
                )
            store.event(
                request_id,
                "settled",
                {
                    "action_id": action_id,
                    "model_id": model.id,
                    "finish_reason": observation.finish_reason,
                    "error": observation.error,
                    "reported_model_id": observation.reported_model_id,
                    "latency_ms": action_latency_ms,
                    "usage": observation.usage.model_dump() if observation.usage else None,
                    "budget": asdict(ledger.snapshot()),
                },
            )
            if collected_tool_calls and not observation.error:
                if unknown_usage and (
                    request.constraints.accounting_mode == "strict" or request.execution_mode == "live"
                ):
                    status, stop_reason = RequestStatus.COMPLETED, "usage_unknown_no_further_dispatch"
                else:
                    status, stop_reason = RequestStatus.COMPLETED, "tool_calls_dispatched"
                break
            trigger = observation.error or (
                "truncation" if observation.finish_reason == "length" else None
            )
            step_verification: StepVerificationResult | None = None
            bard_repair_plan = None
            bard_repair_prompt = active_prompt
            if policy.routing_mode in ("compound", "bard_sr"):
                if (
                    policy.verification_enabled
                    and request.constraints.max_verification_calls > 0
                    and ledger.reserve_verification()
                ):
                    store.event(
                            request_id,
                            "verification_started",
                            {
                                "kind": "discriminative_step_structure",
                                "model_call": False,
                                "budget": asdict(ledger.snapshot()),
                            },
                        )
                if policy.routing_mode == "bard_sr" and bard_dag is not None and bard_node_idx < len(bard_dag.nodes):
                    curr_node = bard_dag.nodes[bard_node_idx]
                    curr_assign = bard_dag.assignments[curr_node.node_id]
                    step_verification, bard_repair_plan, bard_repair_prompt = (
                        verify_and_plan_surgical_repair(
                            curr_node,
                            curr_assign,
                            observation.answer,
                            observation.finish_reason,
                            ledger.remaining_budget(),
                            models,
                            error=observation.error,
                            reasoning_tokens=(
                                observation.usage.reasoning_tokens if observation.usage else 0
                            ),
                            revision=len(plans) + 1,
                        )
                    )
                    bard_node_candidates.setdefault(curr_node.node_id, []).append(
                        (observation.answer, step_verification)
                    )
                    # Prompt-free, answer-free verification receipt for the flow view.
                    store.event(
                        request_id,
                        "subtask_verified",
                        {
                            "node_id": curr_node.node_id,
                            "attempt": len(bard_node_candidates[curr_node.node_id]),
                            "model_id": model.id,
                            "state": step_verification.state,
                            "confidence": step_verification.confidence,
                            "repair_planned": bard_repair_plan is not None
                            and step_verification.state != "step_verified",
                        },
                    )
                else:
                    ver_family = task_profile.family
                    if (
                        request.messages is not None
                        and request.expected_format == "text"
                        and ver_family == "coding"
                        and "def " not in user_prompt_text
                        and "```" not in (observation.answer or "")
                    ):
                        ver_family = "general"
                    step_verification = verify_step_structure(
                        user_prompt_text,
                        observation.answer,
                        observation.finish_reason,
                        error=observation.error,
                        expected_format=request.expected_format,
                        task_family=ver_family,
                        reasoning_tokens=(
                            observation.usage.reasoning_tokens if observation.usage else 0
                        ),
                    )
                compound_candidates.append((observation.answer, step_verification))
                trigger = (
                    None
                    if step_verification.state == "step_verified"
                    else step_verification.state
                )
                estimate = UtilityEstimate(
                    validity=step_verification.validity,
                    quality_hat=step_verification.confidence,
                    uncertainty=round(1.0 - step_verification.confidence, 4),
                    signal=step_verification.signal,
                    failure_category=step_verification.failure_category,
                )
            elif observation.error:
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
            if (
                policy.routing_mode == "bard_sr"
                and bard_dag is not None
                and step_verification is not None
                and bard_node_idx < len(bard_dag.nodes)
            ):
                curr_node = bard_dag.nodes[bard_node_idx]
                node_cands = bard_node_candidates.get(curr_node.node_id, [])
                # If node is unverified, we haven't repaired this node yet, and surgical repair is feasible:
                if (
                    step_verification.state != "step_verified"
                    and len(node_cands) == 1
                    and bard_repair_plan is not None
                    and step + 1 < policy.max_steps
                ):
                    active_prompt = bard_repair_prompt
                    store.event(
                        request_id,
                        "replanned",
                        {
                            "reason": bard_repair_plan.reason,
                            "node_id": curr_node.node_id,
                            "micro_route_action": "surgical_node_repair",
                            "previous": selected.model_dump(),
                            "next": bard_repair_plan.model_dump(),
                            "estimate_status": "bard_sr_surgical_repair",
                            "reservation_admitted": False,
                        },
                    )
                    selected = bard_repair_plan
                    continue

                # Resolve current sub-task node via harm-free Phi_synth
                node_ans, node_best_idx, node_synth_reason = resolve_node_output_harm_free(
                    curr_node, node_cands
                )
                store.event(
                    request_id,
                    "subtask_resolved",
                    {
                        "node_id": curr_node.node_id,
                        "selected_attempt_index": node_best_idx,
                        "reason": node_synth_reason,
                        "attempt_count": len(node_cands),
                    },
                )
                if node_ans is not None:
                    bard_completed_outputs.append((curr_node.title, node_ans))
                    answer = (
                        node_ans
                        if len(bard_dag.nodes) == 1 or request.expected_format == "json"
                        else "\n\n".join(f"[{title}]\n{out}" for title, out in bard_completed_outputs)
                    )

                # Advance to next sub-task node if any remain
                if bard_node_idx + 1 < len(bard_dag.nodes) and step + 1 < policy.max_steps:
                    bard_node_idx += 1
                    next_node = bard_dag.nodes[bard_node_idx]
                    next_assign = bard_dag.assignments.get(next_node.node_id)
                    if next_assign is None:
                        status, stop_reason = RequestStatus.ABSTAINED, f"missing_assignment_{next_node.node_id}"
                        break
                    active_prompt = build_step_structured_prompt(
                        f"Now complete {next_node.title}: {next_node.sub_prompt}",
                        task_family=next_node.family,
                        expected_format=next_node.expected_format,
                    )
                    selected = next_assign.primary_plan.model_copy(
                        update={"revision": len(plans) + 1}
                    )
                    continue

                # All sub-task nodes completed
                best_ver = (
                    node_cands[node_best_idx][1]
                    if 0 <= node_best_idx < len(node_cands)
                    else step_verification
                )
                if answer is not None and best_ver.state in ("step_verified", "unverified_bare"):
                    status = RequestStatus.COMPLETED
                    stop_reason = f"bard_sr_{node_synth_reason}"
                else:
                    status = (
                        RequestStatus.PROVIDER_FAILED
                        if observation.error
                        else RequestStatus.ABSTAINED
                    )
                    stop_reason = f"bard_sr_unverified_{best_ver.state}"
                break
            if policy.routing_mode == "compound" and step_verification is not None:
                learned_ctrl = get_runtime_continuation_controller(
                    policy.continuation_controller_family,
                    policy.continuation_controller_revision,
                )
                decision = (
                    decide_micro_route(
                        task_profile,
                        ledger.remaining_budget(),
                        models,
                        policy,
                        selected,
                        step_verification,
                        original_prompt=user_prompt_text,
                        expected_format=request.expected_format,
                        previous_answer=observation.answer,
                        routing_priority=request.routing_priority,
                        latency_estimates_ms=latency_estimates_ms,
                        learned_controller=learned_ctrl,
                    )
                    if step + 1 < policy.max_steps
                    else None
                )
                if decision is None or decision.action == "stop" or decision.next_plan is None:
                    synth_ans, synth_idx, synth_reason = selective_step_verified_synthesis(
                        user_prompt_text,
                        compound_candidates,
                        expected_format=request.expected_format,
                        task_family=task_profile.family,
                    )
                    if synth_ans is not None:
                        answer = synth_ans
                    store.event(
                        request_id,
                        "compound_synthesized",
                        {
                            "selected_step_index": synth_idx,
                            "reason": synth_reason,
                            "candidate_count": len(compound_candidates),
                        },
                    )
                    best_ver = (
                        compound_candidates[synth_idx][1]
                        if 0 <= synth_idx < len(compound_candidates)
                        else step_verification
                    )
                    if answer is not None and (
                        best_ver.state in ("step_verified", "unverified_bare")
                        or (request.messages is not None and not observation.error)
                    ):
                        status = RequestStatus.COMPLETED
                        stop_reason = f"compound_{synth_reason}"
                    else:
                        status = (
                            RequestStatus.PROVIDER_FAILED
                            if observation.error
                            else RequestStatus.ABSTAINED
                        )
                        stop_reason = decision.reason if decision else "compound_step_cap"
                    break
                active_prompt = build_step_structured_prompt(
                    user_prompt_text,
                    task_family=task_profile.family,
                    expected_format=request.expected_format,
                    preserved_prefix_steps=decision.preserved_prefix_steps,
                )
                store.event(
                    request_id,
                    "replanned",
                    {
                        "reason": decision.reason,
                        "micro_route_action": decision.action,
                        "estimated_signed_gain": decision.estimated_signed_gain,
                        "preserved_prefix_steps": len(decision.preserved_prefix_steps),
                        "previous": selected.model_dump(),
                        "next": decision.next_plan.model_dump(),
                        "estimate_status": "compound_signed_gain",
                        "reservation_admitted": False,
                    },
                )
                selected = decision.next_plan
                continue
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
                requires_tools=requires_tools,
                requires_vision=requires_vision,
                image_count=image_count,
                tools=request.tools,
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
        if (
            policy.routing_mode == "compound"
            and compound_candidates
            and status in (RequestStatus.ABSTAINED, RequestStatus.BUDGET_EXHAUSTED)
            and not ledger.snapshot().violations
            and not stop_reason.startswith("compound_")
        ):
            synth_ans, synth_idx, synth_reason = selective_step_verified_synthesis(
                user_prompt_text,
                compound_candidates,
                expected_format=request.expected_format,
                task_family=task_profile.family,
            )
            if synth_ans is not None:
                answer = synth_ans
            best_ver = (
                compound_candidates[synth_idx][1]
                if 0 <= synth_idx < len(compound_candidates)
                else compound_candidates[-1][1]
            )
            if answer is not None and best_ver.state in ("step_verified", "unverified_bare"):
                store.event(
                    request_id,
                    "compound_synthesized",
                    {
                        "selected_step_index": synth_idx,
                        "reason": f"fallback_{synth_reason}",
                        "candidate_count": len(compound_candidates),
                    },
                )
                status = RequestStatus.COMPLETED
                stop_reason = f"compound_fallback_{synth_reason}"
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
        provider_error=last_provider_error,
        status=status,
        answer=answer,
        tool_calls=collected_tool_calls,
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

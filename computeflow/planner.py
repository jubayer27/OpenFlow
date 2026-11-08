"""Deterministic initial profiling and admission-aware model choice."""

from math import ceil

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig, TaskProfile


def estimate_tokens(text: str) -> int:
    # Conservative local heuristic for the mock adapter; real adapters need provider tokenizers.
    return max(1, ceil(len(text.encode("utf-8")) / 3))


def profile(prompt: str) -> TaskProfile:
    lower = prompt.lower()
    code = any(word in lower for word in ("code", "bug", "python", "function", "program"))
    math = any(word in lower for word in ("prove", "equation", "calculate", "math"))
    structured = any(word in lower for word in ("json", "extract", "schema"))
    difficulty = min(1.0, 0.15 + min(len(prompt) / 4000, 0.3) + 0.3 * code + 0.25 * math)
    family = "coding" if code else "math" if math else "extraction" if structured else "general"
    estimate = 512 if code else 256 if math else 128
    return TaskProfile(
        family=family,
        difficulty=round(difficulty, 3),
        context_tokens=estimate_tokens(prompt),
        output_token_estimate=estimate,
    )


def estimate_cost(model: ModelDescriptor, input_tokens: int, output_tokens: int) -> int:
    return (input_tokens * model.input_micro_usd_per_1k + 999) // 1000 + (
        output_tokens * model.output_micro_usd_per_1k + 999
    ) // 1000


def reservation_input_tokens(profile_: TaskProfile, model: ModelDescriptor) -> int:
    """Live byte-envelope estimate plus configurable chat-template overhead.

    This is a best-effort estimate, not a certified bound on arbitrary providers.
    The profile's ceil(UTF-8 bytes / 3) remains the inexpensive difficulty feature.
    Multiplication by three restores at least the original byte count; the added
    overhead covers observed chat-template tokens without learning from test labels.
    Synthetic contracts retain their original deterministic accounting.
    """
    if model.synthetic:
        return profile_.context_tokens
    return 3 * profile_.context_tokens + model.input_token_overhead


def plan(
    profile_: TaskProfile,
    budget: ComputeBudget,
    models: tuple[ModelDescriptor, ...],
    policy: PolicyConfig | None = None,
    desired_tier: str | None = None,
    output_allowance: int | None = None,
    revision: int = 1,
    routing_priority: str = "balanced",
    latency_estimates_ms: dict[str, dict[str, float | int]] | None = None,
) -> Plan | None:
    if routing_priority not in {"balanced", "cost", "speed", "quality"}:
        raise ValueError("Unsupported routing priority")
    policy = policy or PolicyConfig(name="ComputeFlow V0")
    if policy.routing_mode == "task_aware":
        # Opt-in CF-068 heuristic; delegates feasibility/reservation back here.
        from computeflow.task_router import plan_task_aware

        return plan_task_aware(
            profile_, budget, models, policy, desired_tier_override=desired_tier,
            output_allowance=output_allowance, revision=revision,
            routing_priority=routing_priority, latency_estimates_ms=latency_estimates_ms,
        )
    if policy.routing_mode == "bard_sr" and desired_tier is None:
        from computeflow.local_brain import allocate_bard_sr

        dag_plan = allocate_bard_sr(
            f"<{profile_.family}_task>",
            budget,
            models,
            policy,
            task_family_override=profile_.family,
            quality_floor=min(0.65, policy.quality_target * 0.7),
        )
        if dag_plan.quality_floor_satisfied and dag_plan.nodes:
            first_node = dag_plan.nodes[0]
            first_plan = dag_plan.assignments[first_node.node_id].primary_plan
            return first_plan.model_copy(update={"revision": revision})
        return None
    desired = desired_tier or (
        "small"
        if profile_.difficulty < policy.small_threshold
        else "medium"
        if profile_.difficulty < policy.large_threshold
        else "large"
    )
    fixed = policy.routing_mode.startswith("always_")
    if fixed:
        desired = policy.routing_mode.removeprefix("always_")
    elif policy.routing_mode == "cascade" and desired_tier is None:
        desired = "small"
    tiers = ("small", "medium", "large")
    latency_estimates_ms = latency_estimates_ms or {}

    def candidate_key(candidate: tuple[ModelDescriptor, int, int, int]) -> tuple:
        model, _, _, cost = candidate
        if routing_priority == "cost" or (routing_priority == "speed" and not latency_estimates_ms):
            return (cost, tiers.index(model.tier), model.id)
        if routing_priority == "quality":
            return (-tiers.index(model.tier), cost, model.id)
        if routing_priority == "speed":
            statistics = latency_estimates_ms.get(model.id)
            observed = statistics["median_ms"] if statistics else None
            return (observed is None, observed if observed is not None else float("inf"), cost, model.id)
        return (
            abs(tiers.index(model.tier) - tiers.index(desired)),
            tiers.index(model.tier),
            cost,
            model.id,
        )

    # Rank the same bounded actions that can actually be reserved. Ranking an
    # unclipped output request can invert cost order near token/context limits.
    candidates = []
    rejected = []
    for model in sorted((m for m in models if m.enabled), key=lambda m: m.id):
        if (fixed or desired_tier is not None) and model.tier != desired:
            continue
        input_tokens = reservation_input_tokens(profile_, model)
        if input_tokens >= model.context_limit:
            rejected.append({"model_id": model.id, "reason": "context_limit"})
            continue
        allowance = min(
            output_allowance or profile_.output_token_estimate,
            model.output_limit,
            model.context_limit - input_tokens,
        )
        if budget.max_total_tokens is not None:
            allowance = min(allowance, budget.max_total_tokens - input_tokens)
        if allowance < 1 or budget.max_model_calls < 1:
            rejected.append({"model_id": model.id, "reason": "token_or_call_cap"})
            continue
        reserved_tokens = input_tokens + allowance
        reserved_cost = estimate_cost(model, input_tokens, allowance)
        if budget.max_cost_usd is not None and reserved_cost > budget.max_cost_usd * 1_000_000:
            rejected.append({"model_id": model.id, "reason": "cost_cap"})
            continue
        candidates.append((model, input_tokens, allowance, reserved_cost))
    if not candidates:
        return None
    model, input_tokens, allowance, reserved_cost = min(candidates, key=candidate_key)
    reserved_tokens = input_tokens + allowance
    if fixed or desired_tier is not None:
        selection_basis = f"policy_tier_{desired}"
    elif routing_priority == "cost":
        selection_basis = "lowest_estimated_cost_among_feasible_models"
    elif routing_priority == "quality":
        selection_basis = "highest_user_assigned_tier_proxy_not_evaluated"
    elif routing_priority == "speed" and latency_estimates_ms:
        selection_basis = (
            "historical_observed_latency"
            if model.id in latency_estimates_ms
            else "estimated_cost_fallback_no_latency_observations"
        )
    elif routing_priority == "speed":
        selection_basis = "estimated_cost_fallback_no_latency_history"
    else:
        selection_basis = f"heuristic_difficulty_tier_{desired}"
    latency_stats = latency_estimates_ms.get(model.id) if routing_priority == "speed" else None
    return Plan(
        revision=revision,
        model_id=model.id,
        tier=model.tier,
        max_output_tokens=allowance,
        estimated_input_tokens=input_tokens,
        reserved_tokens=reserved_tokens,
        reserved_micro_usd=reserved_cost,
        reason=(
            f"difficulty_{desired}_feasible_{model.tier}"
            if routing_priority == "balanced"
            else f"priority_{routing_priority}_{model.tier}"
        ),
        routing_priority=routing_priority,
        selection_basis=selection_basis,
        observed_latency_ms=(
            float(latency_stats["median_ms"]) if latency_stats is not None else None
        ),
        latency_observation_count=(
            int(latency_stats["observations"]) if latency_stats is not None else None
        ),
        estimate_status="synthetic_mock" if model.synthetic else "byte_envelope_plus_template_overhead_v1",
        rejected_alternatives=rejected,
    )

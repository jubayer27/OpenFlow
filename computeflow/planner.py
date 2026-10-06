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

    def candidate_key(model: ModelDescriptor) -> tuple:
        cost = estimate_cost(
            model,
            profile_.context_tokens,
            min(output_allowance or profile_.output_token_estimate, model.output_limit),
        )
        if routing_priority == "cost":
            return (cost, tiers.index(model.tier), model.id)
        if routing_priority == "quality":
            return (-tiers.index(model.tier), cost, model.id)
        if routing_priority == "speed" and latency_estimates_ms:
            statistics = latency_estimates_ms.get(model.id)
            observed = statistics["median_ms"] if statistics else None
            return (observed is None, observed if observed is not None else float("inf"), cost, model.id)
        return (
            abs(tiers.index(model.tier) - tiers.index(desired)),
            tiers.index(model.tier),
            cost,
            model.id,
        )

    candidates = sorted((m for m in models if m.enabled), key=candidate_key)
    rejected = []
    for model in candidates:
        if (fixed or desired_tier is not None) and model.tier != desired:
            continue
        if profile_.context_tokens >= model.context_limit:
            rejected.append({"model_id": model.id, "reason": "context_limit"})
            continue
        allowance = min(
            output_allowance or profile_.output_token_estimate,
            model.output_limit,
            model.context_limit - profile_.context_tokens,
        )
        if budget.max_total_tokens is not None:
            allowance = min(allowance, budget.max_total_tokens - profile_.context_tokens)
        if allowance < 1 or budget.max_model_calls < 1:
            rejected.append({"model_id": model.id, "reason": "token_or_call_cap"})
            continue
        reserved_tokens = profile_.context_tokens + allowance
        reserved_cost = estimate_cost(model, profile_.context_tokens, allowance)
        if budget.max_cost_usd is not None and reserved_cost > budget.max_cost_usd * 1_000_000:
            rejected.append({"model_id": model.id, "reason": "cost_cap"})
            continue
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
            estimated_input_tokens=profile_.context_tokens,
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
            estimate_status="synthetic_mock" if model.synthetic else "user_prices_token_heuristic",
            rejected_alternatives=rejected,
        )
    return None

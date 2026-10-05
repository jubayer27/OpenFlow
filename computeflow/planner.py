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
) -> Plan | None:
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
    candidates = sorted(
        (m for m in models if m.enabled),
        key=lambda m: (
            abs(tiers.index(m.tier) - tiers.index(desired)), tiers.index(m.tier),
            estimate_cost(m, profile_.context_tokens,
                          min(output_allowance or profile_.output_token_estimate, m.output_limit)),
            m.id,
        ),
    )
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
        return Plan(
            revision=revision,
            model_id=model.id,
            tier=model.tier,
            max_output_tokens=allowance,
            estimated_input_tokens=profile_.context_tokens,
            reserved_tokens=reserved_tokens,
            reserved_micro_usd=reserved_cost,
            reason=f"difficulty_{desired}_feasible_{model.tier}",
            estimate_status="synthetic_mock" if model.synthetic else "user_prices_token_heuristic",
            rejected_alternatives=rejected,
        )
    return None

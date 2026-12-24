"""Deterministic initial profiling and admission-aware model choice."""

import json
import unicodedata
from math import ceil
from typing import Any

from computeflow.contracts import (
    ComputeBudget,
    ModelDescriptor,
    Plan,
    PolicyConfig,
    TaskProfile,
    Usage,
)


def estimate_tokens(text: str) -> int:
    # Conservative local heuristic for the mock adapter; real adapters need provider tokenizers.
    return max(1, ceil(len(text.encode("utf-8")) / 3))


def token_bound(text: str) -> int:
    """Most tokens `text` can become on a byte-level or byte-fallback tokenizer.

    Such a tokenizer emits at most one token per UTF-8 byte of the text it sees. Some rewrite
    the text to NFC or NFKC first, which can make it longer. The one leading token that some
    add belongs to the chat template: see `reservation_input_tokens`.
    """
    forms = [text] if text.isascii() else [text, *(unicodedata.normalize(f, text) for f in ("NFC", "NFKC"))]
    return max(len(form.encode("utf-8")) for form in forms)


def estimate_tool_schema_tokens(tools: list[Any] | None, *, synthetic: bool = False) -> int:
    """Estimate conservative input tokens consumed by serialized tool schemas."""
    if not tools:
        return 0
    payload = [t.model_dump() if hasattr(t, "model_dump") else t for t in tools]
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    base = estimate_tokens(serialized)
    return base if synthetic else max(3 * base, token_bound(serialized))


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
        input_token_bound=token_bound(prompt),
    )


def max_input_rate(model: ModelDescriptor) -> int:
    """Highest micro-USD per 1k a single input token can be billed at (CF-168 / CF-174).

    Without a saved cache-write price, a hold assumes the 1.25x that OpenAI and Anthropic list
    for their standard cache write. The assumption never settles a charge: see `missing_price`.
    """
    assumed_write = (
        (model.input_micro_usd_per_1k * 5 + 3) // 4 if model.cache_write_price_missing else 0
    )
    return max(
        model.input_micro_usd_per_1k,
        assumed_write,
        model.cache_write_micro_usd_per_1k or 0,
        model.extended_cache_write_micro_usd_per_1k or 0,
        model.cached_input_micro_usd_per_1k or 0,
    )


def estimate_cost(model: ModelDescriptor, input_tokens: int, output_tokens: int) -> int:
    """Upper-bound cost used for reservations and for settlement without class detail.

    Input is priced at the highest billing class the model declares, so a reservation
    bounds every split of the input across uncached, cached-read and cache-write classes.
    For models without cache classes this is the plain input rate (unchanged behaviour).
    """
    return (input_tokens * max_input_rate(model) + 999) // 1000 + (
        output_tokens * model.output_micro_usd_per_1k + 999
    ) // 1000


def billed_cost(model: ModelDescriptor, usage: Usage) -> int | None:
    """Class-aware cost when the provider reported billing classes, else None (CF-168 / CF-174)."""
    if (
        usage.cached_input_tokens is None
        and usage.cache_write_tokens is None
        and usage.extended_cache_write_tokens is None
    ):
        return None
    cached = usage.cached_input_tokens or 0
    write = usage.cache_write_tokens or 0
    ext_write = usage.extended_cache_write_tokens or 0
    uncached = usage.input_tokens - cached - write - ext_write
    cached_rate = (
        model.cached_input_micro_usd_per_1k
        if model.cached_input_micro_usd_per_1k is not None
        else model.input_micro_usd_per_1k
    )
    write_rate = (
        model.cache_write_micro_usd_per_1k
        if model.cache_write_micro_usd_per_1k is not None
        else model.input_micro_usd_per_1k
    )
    ext_write_rate = (
        model.extended_cache_write_micro_usd_per_1k
        if model.extended_cache_write_micro_usd_per_1k is not None
        else write_rate
    )
    input_nano = (
        uncached * model.input_micro_usd_per_1k
        + cached * cached_rate
        + write * write_rate
        + ext_write * ext_write_rate
    )
    return (input_nano + 999) // 1000 + (
        usage.output_tokens * model.output_micro_usd_per_1k + 999
    ) // 1000


CACHE_WRITE_PRICE_MISSING = "cache_write_price_missing"


def missing_price(model: ModelDescriptor, usage: Usage | None) -> str | None:
    """Why a reported charge cannot be priced: cache writes cost more than plain input.

    A cached read without its own price is not listed here, because the input price bounds it.
    """
    if usage is None or usage.reported_cost_micro_usd is not None:
        return None
    if not (model.input_micro_usd_per_1k or model.output_micro_usd_per_1k):
        return None
    if (usage.cache_write_tokens and model.cache_write_micro_usd_per_1k is None) or (
        usage.extended_cache_write_tokens and model.extended_cache_write_micro_usd_per_1k is None
    ):
        return CACHE_WRITE_PRICE_MISSING
    return None


def with_billed_cost(model: ModelDescriptor, usage: Usage | None) -> Usage | None:
    """Attach the class-aware cost as the settlement cost when none was reported.

    Usage with a class that has no saved price becomes unknown, so its hold is kept.
    """
    if usage is None or not usage.known or usage.reported_cost_micro_usd is not None:
        return usage
    if missing_price(model, usage):
        return usage.model_copy(update={"known": False})
    cost = billed_cost(model, usage)
    return usage if cost is None else usage.model_copy(update={"reported_cost_micro_usd": cost})


def reservation_input_tokens(profile_: TaskProfile, model: ModelDescriptor) -> int:
    """Live token bound (`token_bound`) plus configurable chat-template overhead.

    This is a best-effort estimate, not a certified bound on arbitrary providers.
    The profile's ceil(UTF-8 bytes / 3) remains the inexpensive difficulty feature.
    Multiplication by three restores at least the original byte count; the added
    overhead covers observed chat-template tokens without learning from test labels.
    Synthetic contracts retain their original deterministic accounting.
    """
    if model.synthetic:
        return profile_.context_tokens
    return max(3 * profile_.context_tokens, profile_.input_token_bound) + max(
        1, model.input_token_overhead
    )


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
    *,
    requires_tools: bool = False,
    requires_vision: bool = False,
    image_count: int = 0,
    tools: list[Any] | None = None,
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

    # Rank the same bounded actions that can actually be reserved across all 6
    # budget dimensions (tokens, USD, calls, latency, tool calls, capabilities).
    # Ranking an unclipped output request can invert cost order near limits.
    candidates = []
    rejected = []
    for model in sorted((m for m in models if m.enabled), key=lambda m: m.id):
        if (fixed or desired_tier is not None) and model.tier != desired:
            continue
        if requires_tools and not model.supports_tools:
            rejected.append({"model_id": model.id, "reason": "tools_unsupported"})
            continue
        if requires_vision and not model.supports_vision:
            rejected.append({"model_id": model.id, "reason": "vision_unsupported"})
            continue
        if requires_tools and budget.max_tool_calls < 1:
            rejected.append({"model_id": model.id, "reason": "tool_cap"})
            continue
        obs_lat = latency_estimates_ms.get(model.id)
        if (
            budget.max_latency_ms is not None
            and obs_lat is not None
            and float(obs_lat["median_ms"]) > budget.max_latency_ms
        ):
            rejected.append({"model_id": model.id, "reason": "latency_cap"})
            continue
        tool_tokens = estimate_tool_schema_tokens(tools, synthetic=model.synthetic)
        input_tokens = (
            reservation_input_tokens(profile_, model)
            + max(0, image_count) * model.max_tokens_per_image
            + tool_tokens
        )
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

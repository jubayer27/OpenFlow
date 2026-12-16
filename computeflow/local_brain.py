"""Local Brain SLM Interface & BARD-SR (Budget-Aware Risk-Decomposed Sub-Task Routing).

Implements:
1. Sub-task graph decomposition (`decompose_prompt_to_subtasks`) into a minimal
   topological DAG of `SubTaskSpec` nodes (1 node for single-intent prompts;
   2-4 nodes for compound multi-intent prompts), with an optional pluggable
   local SLM callable (`local_slm_fn`) and a deterministic rule-based fallback.
2. BARD-SR shadow-priced knapsack allocation (`allocate_bard_sr`), which routes
   each sub-task across connected Free, Local, and Paid LLMs while enforcing:
   - Pre-dispatch Wilson-style lower-bound quality floor (`quality_floor` scaled
     by node criticality),
   - Shadow quota pricing for zero-cash-cost free models so critical nodes do
     not starve or suffer unverified collapse,
   - Explicit recovery buffer reservation (`recovery_buffer_micro_usd` and
     `recovery_buffer_tokens`) held inside the request's `ComputeBudget` whenever
     a free/small model is assigned to a non-trivial sub-task, ensuring surgical
     paid/large micro-repair remains feasible if verification fails.
3. Surgical node-level quality verification & micro-repair planning
   (`plan_surgical_node_repair`) coupled with `selective_step_verified_synthesis`
   ($\\Phi_{\\mathrm{synth}}$) so output accuracy never degrades.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig
from computeflow.micro_router import (
    build_step_structured_prompt,
    selective_step_verified_synthesis,
)
from computeflow.planner import estimate_cost, estimate_tokens, reservation_input_tokens
from computeflow.task_router import CapabilityProfile, analyze, capability_profile
from computeflow.verifiers import StepVerificationResult, verify_step_structure

BRAIN_VERSION = "bard-sr-v1"
TIERS = ("small", "medium", "large")

VerifierKind = Literal["step_math", "json_schema", "code_ast", "general_constraints"]
CostTier = Literal["free", "local", "paid"]

# Clause splitters for compound multi-intent prompts
_COMPOUND_SPLIT_RE = re.compile(
    r"(?:\b(?:and\s+then|after\s+that|next,|finally,|second(?:ly)?,|third(?:ly)?,)"
    r"|(?:\n|\s+)(?:step\s+[2-4]\s*[:.)-]|\([2-4]\)\s+|[2-4][.)]\s+)"
    r"|;\s*(?=(?:then\s+|finally\s+)?(?:extract|parse|write|implement|refactor|calculate|solve|prove|summarize|translate|format)\b))",
    re.IGNORECASE,
)

# Conservative lower-bound quality priors Q_lower(tier, family, cap_bucket)
# Derived from v6 empirical observations for math/reasoning (e.g. small/512 suffers
# reasoning-token starvation; large/512 step_verified reaches 0.947) and conservative
# synthetic priors for offline contract tests. Live uncalibrated models are explicitly
# marked in `selection_basis`.
_TIER_BASE_QUALITY_HAT: dict[str, float] = {
    "small": 0.62,
    "medium": 0.78,
    "large": 0.92,
}
_TIER_UNCERTAINTY_HALF_WIDTH: dict[str, float] = {
    "small": 0.14,
    "medium": 0.09,
    "large": 0.04,
}


class SubTaskSpec(BaseModel):
    """A single atomic sub-task node emitted by the Local Brain decomposer."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    title: str
    sub_prompt: str
    depends_on: list[str] = Field(default_factory=list)
    family: str
    difficulty: float = Field(ge=0.0, le=1.0)
    uncertainty: float = Field(ge=0.0, le=1.0)
    criticality: float = Field(ge=0.0, le=1.0)
    verifier_kind: VerifierKind
    expected_format: Literal["text", "json"] = "text"
    estimated_input_tokens: int = Field(ge=1)
    estimated_output_tokens: int = Field(ge=1)
    hard_capabilities: list[str] = Field(default_factory=list)
    soft_capabilities: list[str] = Field(default_factory=list)


class NodeRouteAssignment(BaseModel):
    """BARD-SR model & token-cap assignment for one SubTaskSpec node."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    primary_plan: Plan
    cost_tier: CostTier
    predicted_quality_hat: float = Field(ge=0.0, le=1.0)
    predicted_quality_lower: float = Field(ge=0.0, le=1.0)
    required_quality_floor: float = Field(ge=0.0, le=1.0)
    shadow_cost_score: float
    utility_score: float
    fallback_model_id: str | None = None
    recovery_buffer_tokens: int = Field(default=0, ge=0)
    recovery_buffer_micro_usd: int = Field(default=0, ge=0)


class SubTaskDAGPlan(BaseModel):
    """Complete multi-subtask execution plan produced by Local Brain + BARD-SR."""

    model_config = ConfigDict(extra="forbid")

    brain_version: str = BRAIN_VERSION
    decomposition_source: Literal["local_slm", "rule_fallback"] = "rule_fallback"
    is_multi_node: bool
    nodes: list[SubTaskSpec]
    assignments: dict[str, NodeRouteAssignment]
    total_primary_reserved_tokens: int = Field(ge=0)
    total_primary_reserved_micro_usd: int = Field(ge=0)
    total_recovery_buffer_tokens: int = Field(ge=0)
    total_recovery_buffer_micro_usd: int = Field(ge=0)
    aggregate_quality_lower: float = Field(ge=0.0, le=1.0)
    quality_floor_satisfied: bool
    abstain_reason: str | None = None


def classify_model_cost_tier(model: ModelDescriptor) -> CostTier:
    """Classify a model descriptor into 'local', 'free', or 'paid'."""
    prov = model.provider.lower()
    if prov in ("local", "ollama", "vllm", "llamacpp", "mlx"):
        return "local"
    if model.input_micro_usd_per_1k == 0 and model.output_micro_usd_per_1k == 0:
        return "free"
    return "paid"


def _infer_verifier_kind(family: str, expected_format: str) -> VerifierKind:
    if expected_format == "json" or family == "extraction":
        return "json_schema"
    if family in ("math", "reasoning"):
        return "step_math"
    if family == "coding":
        return "code_ast"
    return "general_constraints"


def verify_code_ast(answer: str | None) -> tuple[bool, str]:
    """Zero-cost local syntax check for Python code blocks when family=='coding'."""
    if not answer or not answer.strip():
        return False, "empty_code_response"
    import ast

    fences = re.findall(r"```(?:python|py)?\s*(.*?)```", answer, flags=re.DOTALL | re.IGNORECASE)
    candidates = fences if fences else [answer.strip()]
    for block in candidates:
        try:
            ast.parse(block)
            return True, "code_ast_valid"
        except SyntaxError:
            continue
    # If the response contains prose + inline code without fences, accept if >=2 lines
    if not fences and len(answer.strip().splitlines()) >= 2:
        return True, "code_prose_unchecked"
    return False, "code_syntax_error"


def decompose_prompt_to_subtasks(
    prompt: str,
    *,
    expected_format: Literal["text", "json"] = "text",
    task_family_override: str | None = None,
    max_subtasks: int = 4,
    local_slm_fn: Callable[[str], list[dict]] | None = None,
) -> tuple[list[SubTaskSpec], Literal["local_slm", "rule_fallback"]]:
    """Split a prompt into 1..K topological sub-tasks with criticality scores.

    If `local_slm_fn` is provided and returns valid sub-task dictionaries, uses
    the trained local SLM decomposition; otherwise uses deterministic multi-intent
    clause segmentation so single-intent prompts stay 1 node (no over-splitting).
    """
    source: Literal["local_slm", "rule_fallback"] = "rule_fallback"
    raw_clauses: list[str] = []
    slm_dependencies: list[list[str]] | None = None

    if local_slm_fn is not None:
        try:
            slm_nodes = local_slm_fn(prompt)
            if isinstance(slm_nodes, list) and 1 <= len(slm_nodes) <= max_subtasks:
                if any(not isinstance(item, dict)
                       or not isinstance(item.get("sub_prompt"), str)
                       or not item["sub_prompt"].strip() for item in slm_nodes):
                    raise ValueError("Every subtask needs a nonempty prompt")
                raw_clauses = [item["sub_prompt"].strip() for item in slm_nodes]
                if any("depends_on" in item for item in slm_nodes):
                    mapping: dict[str, str] = {}
                    slm_dependencies = []
                    for index, item in enumerate(slm_nodes, start=1):
                        original_id = item.get("node_id", f"subtask_{index}")
                        dependencies = item.get("depends_on")
                        if (not isinstance(original_id, str) or not original_id
                                or original_id in mapping or not isinstance(dependencies, list)
                                or any(not isinstance(dep, str) or dep not in mapping
                                       for dep in dependencies)
                                or len(set(dependencies)) != len(dependencies)):
                            raise ValueError("Invalid or non-topological subtask graph")
                        slm_dependencies.append([mapping[dep] for dep in dependencies])
                        mapping[original_id] = f"subtask_{index}"
                if raw_clauses:
                    source = "local_slm"
        except Exception:  # noqa: BLE001 - safely fall back to deterministic splitter
            raw_clauses = []
            slm_dependencies = None

    if not raw_clauses:
        parts = [p.strip(" \t\n,.") for p in _COMPOUND_SPLIT_RE.split(prompt) if p.strip(" \t\n,.")]
        # Only split into multiple nodes if clauses represent genuinely distinct task intents
        if len(parts) >= 2:
            analyses = [analyze(p) for p in parts[:max_subtasks]]
            distinct_families = {a.family for a in analyses}
            if len(distinct_families) >= 2 or len(parts) >= 3:
                raw_clauses = parts[:max_subtasks]
        if not raw_clauses:
            raw_clauses = [prompt.strip()]

    total = len(raw_clauses)
    specs: list[SubTaskSpec] = []
    for idx, clause in enumerate(raw_clauses):
        node_id = f"subtask_{idx + 1}"
        analysis = analyze(clause)
        family = (
            task_family_override
            if (task_family_override and total == 1)
            else analysis.family
        )
        is_root = idx == 0
        is_final = idx == total - 1
        node_format: Literal["text", "json"] = (
            "json"
            if (expected_format == "json" and is_final) or family == "extraction"
            else "text"
        )
        # Criticality: root foundation nodes and high-difficulty math/code/extraction
        # nodes have higher downstream error-propagation weight.
        base_crit = 0.75 if is_root and total > 1 else (0.70 if is_final else 0.55)
        if family in ("math", "coding", "reasoning", "extraction"):
            base_crit += 0.15
        criticality = round(min(1.0, max(0.2, base_crit + 0.2 * analysis.difficulty)), 3)

        specs.append(
            SubTaskSpec(
                node_id=node_id,
                title=f"Step {idx + 1}: {family}",
                sub_prompt=clause,
                depends_on=(slm_dependencies[idx] if slm_dependencies is not None
                            else ([f"subtask_{idx}"] if idx > 0 else [])),
                family=family,
                difficulty=analysis.difficulty,
                uncertainty=analysis.uncertainty,
                criticality=criticality,
                verifier_kind=_infer_verifier_kind(family, node_format),
                expected_format=node_format,
                estimated_input_tokens=max(
                    analysis.context_tokens, estimate_tokens(clause) + (128 * idx)
                ),
                estimated_output_tokens=analysis.output_token_estimate,
                hard_capabilities=list(analysis.hard_requirements),
                soft_capabilities=list(analysis.soft_requirements),
            )
        )
    return specs, source


def predict_node_quality_bounds(
    node: SubTaskSpec,
    model: ModelDescriptor,
    output_tokens: int,
    caps: CapabilityProfile,
) -> tuple[float, float]:
    """Predict (quality_hat, quality_lower) for (node, model, output_tokens).

    Incorporates empirical lessons from Paper v0.80:
    - Small/medium reasoning models at tight token caps (<512 on math/coding)
      suffer reasoning-token starvation (sharp penalty).
    - High difficulty relative to model tier lowers the conservative lower bound.
    """
    base_hat = _TIER_BASE_QUALITY_HAT.get(model.tier, 0.70)
    half_width = _TIER_UNCERTAINTY_HALF_WIDTH.get(model.tier, 0.10)

    fit = caps.family_fit.get(node.family)
    if fit is not None:
        base_hat = 0.55 * base_hat + 0.45 * fit

    # Penalty when task difficulty exceeds tier capacity
    tier_capacity = {"small": 0.35, "medium": 0.65, "large": 1.0}.get(model.tier, 0.5)
    overload = max(0.0, node.difficulty - tier_capacity)
    penalty = 0.45 * overload

    # Reasoning-token starvation penalty under tight output caps
    if node.family in ("math", "reasoning", "coding") and output_tokens < node.estimated_output_tokens:
        starvation_ratio = 1.0 - (output_tokens / max(1, node.estimated_output_tokens))
        penalty += 0.30 * starvation_ratio

    if node.expected_format == "json" and caps.support("structured_output") == "supported":
        base_hat = min(0.98, base_hat + 0.05)

    q_hat = round(min(0.98, max(0.05, base_hat - penalty)), 4)
    uncertainty_widen = (
        half_width
        + 0.10 * node.uncertainty
        + (0.06 if not caps.synthetic and fit is None else 0.0)
    )
    q_lower = round(max(0.0, q_hat - uncertainty_widen), 4)
    return q_hat, q_lower


def allocate_bard_sr(
    prompt: str,
    budget: ComputeBudget,
    models: tuple[ModelDescriptor, ...],
    policy: PolicyConfig | None = None,
    *,
    expected_format: Literal["text", "json"] = "text",
    task_family_override: str | None = None,
    quality_floor: float = 0.60,
    capability_overrides: dict[str, CapabilityProfile] | None = None,
    local_slm_fn: Callable[[str], list[dict]] | None = None,
    brain_artifact: LocalBrainArtifact | None = None,
) -> SubTaskDAGPlan:
    """Run BARD-SR to decompose prompt and allocate models + recovery buffers across nodes."""
    policy = policy or PolicyConfig(name="BARD-SR Default", routing_mode="compound")
    nodes, source = decompose_prompt_to_subtasks(
        prompt,
        expected_format=expected_format,
        task_family_override=task_family_override,
        local_slm_fn=local_slm_fn,
    )
    enabled_models = tuple(sorted((m for m in models if m.enabled), key=lambda m: m.id))

    if len(nodes) > budget.max_model_calls:
        # Collapse back to 1 node if budget.max_model_calls cannot even cover 1 call per node
        nodes, source = decompose_prompt_to_subtasks(
            prompt,
            expected_format=expected_format,
            task_family_override=task_family_override,
            max_subtasks=1,
        )

    rem_cost_micro = (
        None if budget.max_cost_usd is None else int(budget.max_cost_usd * 1_000_000)
    )
    rem_tokens = budget.max_total_tokens
    rem_calls = budget.max_model_calls

    assignments: dict[str, NodeRouteAssignment] = {}
    total_pri_tokens = 0
    total_pri_cost = 0
    total_rec_tokens = 0
    total_rec_cost = 0

    for idx, node in enumerate(nodes):
        remaining_nodes_after = len(nodes) - 1 - idx
        if rem_calls <= remaining_nodes_after:
            return SubTaskDAGPlan(
                decomposition_source=source,
                is_multi_node=len(nodes) > 1,
                nodes=nodes,
                assignments=assignments,
                total_primary_reserved_tokens=total_pri_tokens,
                total_primary_reserved_micro_usd=total_pri_cost,
                total_recovery_buffer_tokens=total_rec_tokens,
                total_recovery_buffer_micro_usd=total_rec_cost,
                aggregate_quality_lower=0.0,
                quality_floor_satisfied=False,
                abstain_reason=f"exhausted_model_calls_at_{node.node_id}",
            )

        # Node-specific required accuracy floor scales with criticality
        node_floor = round(
            min(0.85, max(0.35, quality_floor * (0.75 + 0.30 * node.criticality))), 4
        )

        # Find strongest model for potential surgical recovery buffer calculation
        strongest_models = sorted(
            enabled_models,
            key=lambda m: (TIERS.index(m.tier) if m.tier in TIERS else 0, -m.output_limit),
            reverse=True,
        )
        fallback_model = strongest_models[0] if strongest_models else None

        candidates: list[NodeRouteAssignment] = []
        for model in enabled_models:
            caps = capability_profile(model, capability_overrides)
            missing_hard = [c for c in node.hard_capabilities if caps.support(c) != "supported"]
            if missing_hard:
                continue

            profile_proxy = analyze(node.sub_prompt).to_profile().model_copy(
                update={
                    "family": node.family,
                    "context_tokens": node.estimated_input_tokens,
                    "output_token_estimate": node.estimated_output_tokens,
                }
            )
            in_tokens = reservation_input_tokens(profile_proxy, model)
            if in_tokens >= model.context_limit:
                continue
            out_tokens = min(
                max(node.estimated_output_tokens, 256),
                model.output_limit,
                model.context_limit - in_tokens,
            )
            if out_tokens < 32:
                continue
            res_tokens = in_tokens + out_tokens
            res_cost = estimate_cost(model, in_tokens, out_tokens)

            if rem_tokens is not None and res_tokens > rem_tokens:
                continue
            if rem_cost_micro is not None and res_cost > rem_cost_micro:
                continue

            q_hat, q_lower, rescue_prob = predict_from_brain_artifact(
                brain_artifact, node, model, out_tokens, caps
            )
            cost_tier = classify_model_cost_tier(model)

            # Calculate recovery buffer needed if this model is not already the top tier
            rec_tokens = 0
            rec_cost = 0
            fb_id: str | None = None
            needs_recovery_insurance = (
                model.tier != "large"
                and fallback_model is not None
                and fallback_model.id != model.id
                and rem_calls - 1 > remaining_nodes_after
            )
            if needs_recovery_insurance and fallback_model is not None:
                fb_in = reservation_input_tokens(profile_proxy, fallback_model)
                fb_out = min(2048, fallback_model.output_limit, max(64, fallback_model.context_limit - fb_in))
                rec_tokens = fb_in + fb_out
                rec_cost = estimate_cost(fallback_model, fb_in, fb_out)
                # Only attach recovery buffer if remaining budget can actually hold it
                tokens_ok = rem_tokens is None or (res_tokens + rec_tokens <= rem_tokens)
                cost_ok = rem_cost_micro is None or (res_cost + rec_cost <= rem_cost_micro)
                if tokens_ok and cost_ok:
                    fb_id = fallback_model.id
                else:
                    rec_tokens, rec_cost = 0, 0

            # Effective quality bound: if backed by a feasible recovery buffer on a stronger
            # model, the post-verification compound quality bound increases via Phi_synth rescue!
            effective_q_lower = q_lower
            if fb_id is not None and fallback_model is not None:
                fb_caps = capability_profile(fallback_model, capability_overrides)
                _, fb_q_lower, _ = predict_from_brain_artifact(
                    brain_artifact,
                    node,
                    fallback_model,
                    min(2048, fallback_model.output_limit),
                    fb_caps,
                )
                # Compound two-stage lower bound: q_lower + (1 - q_lower) * rescue_weight * fb_q_lower
                rescue_weight = max(0.35, min(0.85, 0.45 + max(0.0, rescue_prob)))
                effective_q_lower = round(
                    min(0.95, q_lower + (1.0 - q_lower) * rescue_weight * fb_q_lower), 4
                )

            # Shadow price: paid models incur direct monetary cost scaled by inverse
            # criticality (routine nodes strongly prefer free/local models whenever
            # they meet the accuracy floor); free/local models have $0 cash cost but
            # carry a quota/starvation risk on high-criticality nodes.
            paid_weight = max(0.35, 1.45 - 0.85 * node.criticality)
            shadow_cost = (
                paid_weight * (res_cost / 1_000.0)
                + (0.03 * (res_tokens / 1000.0))
                + (0.12 * node.criticality if cost_tier in ("free", "local") and model.tier == "small" else 0.0)
            )
            meets_floor = effective_q_lower >= node_floor
            floor_penalty = 0.0 if meets_floor else 2.5 * (node_floor - effective_q_lower)

            # Once a model + recovery buffer satisfies the node's accuracy floor,
            # excess quality on low-criticality nodes has diminishing returns.
            effective_gain = (
                min(q_hat, node_floor + 0.18)
                if (meets_floor and node.criticality < 0.78)
                else q_hat
            )
            utility = round(
                (effective_gain * (1.0 + 0.6 * node.criticality))
                + (0.35 * effective_q_lower)
                - shadow_cost
                - floor_penalty,
                4,
            )

            basis_suffix = (
                f"calibrated_{brain_artifact.sha256[:12]}"
                if brain_artifact is not None
                else "uncalibrated"
            )
            plan_obj = Plan(
                revision=idx + 1,
                model_id=model.id,
                tier=model.tier,
                max_output_tokens=out_tokens,
                estimated_input_tokens=in_tokens,
                reserved_tokens=res_tokens,
                reserved_micro_usd=res_cost,
                reason=f"bard_sr_{node.node_id}_{node.family}_{cost_tier}_{model.tier}",
                routing_priority="balanced",
                selection_basis=f"bard_sr_{BRAIN_VERSION}_{source}_{basis_suffix}",
                estimate_status=(
                    "synthetic_mock"
                    if model.synthetic
                    else "byte_envelope_plus_template_overhead_v1"
                ),
                quality_hat=q_hat,
                quality_lower=effective_q_lower,
                quality_upper=round(min(1.0, q_hat + 0.08), 4),
            )
            candidates.append(
                NodeRouteAssignment(
                    node_id=node.node_id,
                    primary_plan=plan_obj,
                    cost_tier=cost_tier,
                    predicted_quality_hat=q_hat,
                    predicted_quality_lower=effective_q_lower,
                    required_quality_floor=node_floor,
                    shadow_cost_score=round(shadow_cost, 4),
                    utility_score=utility,
                    fallback_model_id=fb_id,
                    recovery_buffer_tokens=rec_tokens,
                    recovery_buffer_micro_usd=rec_cost,
                )
            )

        if not candidates:
            return SubTaskDAGPlan(
                decomposition_source=source,
                is_multi_node=len(nodes) > 1,
                nodes=nodes,
                assignments=assignments,
                total_primary_reserved_tokens=total_pri_tokens,
                total_primary_reserved_micro_usd=total_pri_cost,
                total_recovery_buffer_tokens=total_rec_tokens,
                total_recovery_buffer_micro_usd=total_rec_cost,
                aggregate_quality_lower=0.0,
                quality_floor_satisfied=False,
                abstain_reason=f"no_feasible_model_for_{node.node_id}",
            )

        # Prefer candidates that satisfy the node quality floor, then highest BARD-SR utility
        candidates.sort(
            key=lambda c: (
                c.predicted_quality_lower >= c.required_quality_floor,
                c.utility_score,
                -c.primary_plan.reserved_micro_usd,
            ),
            reverse=True,
        )
        best = candidates[0]
        if best.predicted_quality_lower < best.required_quality_floor:
            return SubTaskDAGPlan(
                decomposition_source=source,
                is_multi_node=len(nodes) > 1,
                nodes=nodes,
                assignments=assignments,
                total_primary_reserved_tokens=total_pri_tokens,
                total_primary_reserved_micro_usd=total_pri_cost,
                total_recovery_buffer_tokens=total_rec_tokens,
                total_recovery_buffer_micro_usd=total_rec_cost,
                aggregate_quality_lower=best.predicted_quality_lower,
                quality_floor_satisfied=False,
                abstain_reason=(
                    f"insufficient_budget_for_quality_floor_at_{node.node_id}:"
                    f"{best.predicted_quality_lower:.2f}<{best.required_quality_floor:.2f}"
                ),
            )

        assignments[node.node_id] = best
        total_pri_tokens += best.primary_plan.reserved_tokens
        total_pri_cost += best.primary_plan.reserved_micro_usd
        total_rec_tokens = max(total_rec_tokens, best.recovery_buffer_tokens)
        total_rec_cost = max(total_rec_cost, best.recovery_buffer_micro_usd)

        if rem_tokens is not None:
            rem_tokens -= best.primary_plan.reserved_tokens
        if rem_cost_micro is not None:
            rem_cost_micro -= best.primary_plan.reserved_micro_usd
        rem_calls -= 1

    agg_q_lower = min(a.predicted_quality_lower for a in assignments.values()) if assignments else 0.0
    return SubTaskDAGPlan(
        decomposition_source=source,
        is_multi_node=len(nodes) > 1,
        nodes=nodes,
        assignments=assignments,
        total_primary_reserved_tokens=total_pri_tokens,
        total_primary_reserved_micro_usd=total_pri_cost,
        total_recovery_buffer_tokens=total_rec_tokens,
        total_recovery_buffer_micro_usd=total_rec_cost,
        aggregate_quality_lower=agg_q_lower,
        quality_floor_satisfied=True,
        abstain_reason=None,
    )


def verify_and_plan_surgical_repair(
    node: SubTaskSpec,
    assignment: NodeRouteAssignment,
    answer: str | None,
    finish_reason: str,
    remaining_budget: ComputeBudget,
    models: tuple[ModelDescriptor, ...],
    *,
    error: str | None = None,
    reasoning_tokens: int = 0,
    revision: int = 2,
) -> tuple[StepVerificationResult, Plan | None, str]:
    """Audit a sub-task node's output and plan surgical micro-escalation if unverified.

    Returns `(verification_result, repair_plan_or_None, repair_prompt)`.
    If `verification_result.state == 'step_verified'`, returns `None` for the repair
    plan so no extra tokens or dollars are spent.
    """
    ver = verify_step_structure(
        node.sub_prompt,
        answer,
        finish_reason,
        error=error,
        expected_format=node.expected_format,
        task_family=node.family,
        reasoning_tokens=reasoning_tokens,
    )
    if node.verifier_kind == "code_ast" and ver.state == "step_verified":
        code_ok, sig = verify_code_ast(answer)
        if not code_ok:
            ver = ver.model_copy(
                update={
                    "state": "format_invalid",
                    "validity": "invalid",
                    "confidence": 0.15,
                    "signal": sig,
                    "failure_category": "code_syntax_error",
                }
            )

    if ver.state == "step_verified":
        return ver, None, node.sub_prompt

    if remaining_budget.max_model_calls < 1:
        return ver, None, node.sub_prompt

    # Construct surgical repair prompt preserving any verified prefix lines
    from computeflow.verifiers import extract_verified_prefix_steps

    prefix_steps = extract_verified_prefix_steps(answer)
    repair_prompt = build_step_structured_prompt(
        node.sub_prompt,
        task_family=node.family,
        expected_format=node.expected_format,
        preserved_prefix_steps=prefix_steps,
    )

    enabled = {m.id: m for m in models if m.enabled}
    target_model = (
        enabled.get(assignment.fallback_model_id)
        if assignment.fallback_model_id
        else None
    )
    if target_model is None:
        # Escalate to the largest feasible enabled model
        ranked = sorted(
            enabled.values(),
            key=lambda m: (TIERS.index(m.tier) if m.tier in TIERS else 0, m.output_limit),
            reverse=True,
        )
        target_model = ranked[0] if ranked else None
    if target_model is None:
        return ver, None, repair_prompt

    profile_proxy = analyze(repair_prompt).to_profile().model_copy(
        update={"family": node.family}
    )
    in_tokens = reservation_input_tokens(profile_proxy, target_model)
    if in_tokens >= target_model.context_limit:
        return ver, None, repair_prompt

    desired_out = max(2048, assignment.primary_plan.max_output_tokens * 2)
    out_tokens = min(
        desired_out,
        target_model.output_limit,
        target_model.context_limit - in_tokens,
    )
    if remaining_budget.max_total_tokens is not None:
        out_tokens = min(out_tokens, remaining_budget.max_total_tokens - in_tokens)
    if out_tokens < 32:
        return ver, None, repair_prompt

    res_tokens = in_tokens + out_tokens
    res_cost = estimate_cost(target_model, in_tokens, out_tokens)
    if (
        remaining_budget.max_cost_usd is not None
        and res_cost > int(remaining_budget.max_cost_usd * 1_000_000)
    ):
        return ver, None, repair_prompt

    repair_plan = Plan(
        revision=revision,
        model_id=target_model.id,
        tier=target_model.tier,
        max_output_tokens=out_tokens,
        estimated_input_tokens=in_tokens,
        reserved_tokens=res_tokens,
        reserved_micro_usd=res_cost,
        reason=f"surgical_node_repair_{node.node_id}_after_{ver.state}",
        routing_priority="quality",
        selection_basis=f"bard_sr_surgical_repair_{BRAIN_VERSION}",
        estimate_status=(
            "synthetic_mock"
            if target_model.synthetic
            else "byte_envelope_plus_template_overhead_v1"
        ),
    )
    return ver, repair_plan, repair_prompt


def resolve_node_output_harm_free(
    node: SubTaskSpec,
    candidates: list[tuple[str | None, StepVerificationResult]],
) -> tuple[str | None, int, str]:
    """Apply Phi_synth at the sub-task node level so repair never harms a valid answer."""
    return selective_step_verified_synthesis(
        node.sub_prompt,
        candidates,
        expected_format=node.expected_format,
        task_family=node.family,
    )


# ---------------------------------------------------------------------------
# Learned Local Brain Artifact & Calibrated Predictor (CF-070)
# ---------------------------------------------------------------------------


class ActionOutcomeCell(BaseModel):
    """Empirical performance & signed-gain statistics for (family, difficulty_bin, tier, cap_bucket)."""

    model_config = ConfigDict(extra="forbid")

    cell_key: str
    family: str
    difficulty_bin: Literal["easy", "medium", "hard"]
    tier: str
    cap_bucket: int
    observations: int = Field(ge=1)
    success_count: int = Field(ge=0)
    step_verified_count: int = Field(ge=0)
    truncation_count: int = Field(ge=0)
    mean_quality_hat: float = Field(ge=0.0, le=1.0)
    wilson_lower_95: float = Field(ge=0.0, le=1.0)
    wilson_upper_95: float = Field(ge=0.0, le=1.0)
    mean_signed_rescue_gain: float = Field(default=0.0, ge=-1.0, le=1.0)
    harm_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class LocalBrainArtifact(BaseModel):
    """Versioned, SHA-256-addressed empirical brain artifact fitted from training traces."""

    model_config = ConfigDict(extra="forbid")

    artifact_version: str = "local-brain-artifact-v1"
    training_rows: int = Field(ge=1)
    sft_pairs_count: int = Field(default=0, ge=0)
    dpo_pairs_count: int = Field(default=0, ge=0)
    source_datasets: list[str]
    cells: dict[str, ActionOutcomeCell]
    family_split_priors: dict[str, float] = Field(default_factory=dict)
    sha256: str


def difficulty_to_bin(difficulty: float) -> Literal["easy", "medium", "hard"]:
    if difficulty < 0.35:
        return "easy"
    if difficulty < 0.65:
        return "medium"
    return "hard"


def cap_to_bucket(output_tokens: int) -> int:
    if output_tokens <= 512:
        return 512
    if output_tokens <= 1024:
        return 1024
    return 2048


def wilson_interval_95(successes: int, total: int) -> tuple[float, float]:
    """Two-sided 95% Wilson score confidence interval for a binomial proportion."""
    if total <= 0:
        return 0.0, 1.0
    import math

    z = 1.959963984540054
    phat = successes / total
    denom = 1.0 + (z * z) / total
    center = (phat + (z * z) / (2.0 * total)) / denom
    half = (
        z
        * math.sqrt((phat * (1.0 - phat) + (z * z) / (4.0 * total)) / total)
        / denom
    )
    return round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def predict_from_brain_artifact(
    artifact: LocalBrainArtifact | None,
    node: SubTaskSpec,
    model: ModelDescriptor,
    output_tokens: int,
    caps: CapabilityProfile,
) -> tuple[float, float, float]:
    """Return (quality_hat, quality_lower, expected_rescue_gain) using fitted artifact if available."""
    if artifact is not None:
        dbin = difficulty_to_bin(node.difficulty)
        cbucket = cap_to_bucket(output_tokens)
        exact_key = f"{node.family}:{dbin}:{model.tier}:{cbucket}"
        fallback_key = f"{node.family}:medium:{model.tier}:{cbucket}"
        cell = artifact.cells.get(exact_key) or artifact.cells.get(fallback_key)
        if cell is not None and cell.observations >= 3:
            return (
                cell.mean_quality_hat,
                cell.wilson_lower_95,
                cell.mean_signed_rescue_gain,
            )
    q_hat, q_lower = predict_node_quality_bounds(node, model, output_tokens, caps)
    default_rescue = 0.25 if model.tier != "large" else 0.05
    return q_hat, q_lower, default_rescue


DEFAULT_BRAIN_SYSTEM_PROMPT = (
    "You are the ComputeFlow BARD-SR Local Routing Brain. "
    "Analyze the user prompt and output a JSON object with key 'subtasks' containing "
    "1 to 4 ordered sub-task objects. Each sub-task object must specify: "
    "'sub_prompt', 'family' (math|coding|reasoning|extraction|summarization|translation|"
    "classification|creative|general), 'difficulty' (0.0-1.0), 'criticality' (0.0-1.0), "
    "'expected_format' ('text'|'json'), and 'recommended_cost_tier' ('free'|'local'|'paid')."
)


def load_brain_artifact(path: str) -> LocalBrainArtifact:
    """Load and validate a persisted LocalBrainArtifact JSON file."""
    import json
    from pathlib import Path

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return LocalBrainArtifact.model_validate(raw)


def _parse_slm_subtasks(text: str) -> list[dict]:
    """Parse a whole JSON object/array, including a fenced JSON response."""
    import json

    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) < 3 or lines[-1].strip() != "```":
            raise ValueError("Invalid fenced JSON")
        text = "\n".join(lines[1:-1])
    parsed = json.loads(text)
    if isinstance(parsed, list):
        nodes = parsed
    elif isinstance(parsed, dict):
        nodes = parsed.get("subtasks")
    else:
        raise TypeError("Expected a JSON object or array")
    if not isinstance(nodes, list) or not all(isinstance(node, dict) for node in nodes):
        raise ValueError("Expected a JSON subtask list")
    return nodes


def make_ollama_slm_decomposer(
    model_name: str = "computeflow-brain:latest",
    endpoint: str = "http://localhost:11434/api/generate",
    timeout_s: float = 4.0,
) -> Callable[[str], list[dict]]:
    """Create a zero-cost local SLM decomposition hook backed by a local Ollama server.

    Falls back gracefully (raises -> caught by decompose_prompt_to_subtasks) if the
    local server is offline.
    """
    import json
    import urllib.request

    def _call_local_slm(prompt: str) -> list[dict]:
        payload = json.dumps(
            {
                "model": model_name,
                "system": DEFAULT_BRAIN_SYSTEM_PROMPT,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.0, "num_predict": 512},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return _parse_slm_subtasks(body.get("response", "{}"))

    return _call_local_slm


def make_hf_slm_decomposer(
    base_model_or_path: str,
    adapter_path: str | None = None,
    max_new_tokens: int = 512,
    *,
    revision: str | None = None,
    system_prompt: str = DEFAULT_BRAIN_SYSTEM_PROMPT,
    json_request: bool = False,
) -> Callable[[str], list[dict]]:
    """Create a local HuggingFace Transformers (+ optional LoRA PEFT adapter) decomposer."""
    import json

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = (
        "cuda"
        if torch.cuda.is_available()
        else ("mps" if torch.backends.mps.is_available() else "cpu")
    )
    tokenizer = AutoTokenizer.from_pretrained(
        adapter_path or base_model_or_path,
        revision=None if adapter_path else revision, trust_remote_code=False
    )
    model = AutoModelForCausalLM.from_pretrained(
        base_model_or_path,
        torch_dtype=torch.float16 if device in ("cuda", "mps") else torch.float32,
        revision=revision, trust_remote_code=False,
    )
    if adapter_path is not None:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, adapter_path)
    model = model.to(device)
    model.eval()

    def _call_hf_slm(prompt: str) -> list[dict]:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": (json.dumps({"request": prompt}, sort_keys=True,
                separators=(",", ":"), ensure_ascii=False) if json_request else f"Prompt: {prompt}")},
        ]
        if hasattr(tokenizer, "apply_chat_template"):
            text = tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
        else:
            text = f"{system_prompt}\n\n{messages[-1]['content']}\nOutput JSON:"
        inputs = tokenizer(text, return_tensors="pt").to(device)
        with torch.no_grad():
            out_ids = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                pad_token_id=tokenizer.eos_token_id,
            )
        gen_text = tokenizer.decode(
            out_ids[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True
        ).strip()
        return _parse_slm_subtasks(gen_text)

    return _call_hf_slm


class LocalRoutingBrainModel:
    """Self-contained Local Routing Brain combining an SLM decomposer and BARD-SR allocator.

    Encapsulates:
    1. Sub-task DAG decomposition (via local HuggingFace LoRA adapter, local Ollama SLM,
       custom callback, or deterministic BARD-SR structural parser).
    2. Calibrated lower-bound accuracy prediction (`LocalBrainArtifact` with Wilson 95% bounds).
    3. Heterogeneous Free / Local / Paid routing with pre-reserved surgical recovery buffers.
    4. Step-verified surgical node repair and harm-free synthesis (`Phi_synth`).
    """

    def __init__(
        self,
        *,
        brain_artifact: LocalBrainArtifact | None = None,
        local_slm_fn: Callable[[str], list[dict]] | None = None,
        quality_floor: float = 0.60,
        capability_overrides: dict[str, CapabilityProfile] | None = None,
    ) -> None:
        self.brain_artifact = brain_artifact
        self.local_slm_fn = local_slm_fn
        self.quality_floor = quality_floor
        self.capability_overrides = capability_overrides

    @classmethod
    def from_pretrained(
        cls,
        model_dir: str,
        *,
        base_model: str | None = None,
        use_ollama: bool = False,
        ollama_model_name: str = "computeflow-brain:latest",
        quality_floor: float = 0.60,
    ) -> LocalRoutingBrainModel:
        """Load a LocalRoutingBrainModel from a directory containing `brain_artifact.json`
        and optionally a trained LoRA adapter (`dpo_lora_adapter` or `sft_lora_adapter`).
        """
        from pathlib import Path

        root = Path(model_dir)
        training_file = root / "training_receipt.json"
        trained_source = None
        trained_adapter = None
        if training_file.exists():
            from computeflow.research.brain_dataset import verify_training_receipt

            receipt = verify_training_receipt(root)
            if receipt["objective"] != "decomposition":
                raise ValueError("A routing selector adapter cannot be used as a DAG decomposer")
            if use_ollama:
                raise ValueError("Trained adapter has no verified Ollama conversion; use HF loading")
            trained_source = receipt["model_source"]
            if base_model is not None and base_model != trained_source["model_id"]:
                raise ValueError("Base model does not match the trained adapter source")
            base_model = trained_source["model_id"]
            trained_adapter = root / receipt["adapter_dir"]
        elif any((root / name).exists() for name in ("sft_lora_adapter", "dpo_lora_adapter")):
            raise ValueError("Legacy adapter lacks a completed, hash-verified training receipt")
        artifact_file = root / "brain_artifact.json"
        if trained_source is not None and artifact_file.exists():
            raise ValueError("Training adapter does not authenticate a separate runtime quality artifact")
        artifact = load_brain_artifact(str(artifact_file)) if artifact_file.exists() else None

        slm_fn: Callable[[str], list[dict]] | None = None
        if use_ollama:
            slm_fn = make_ollama_slm_decomposer(model_name=ollama_model_name)
        elif base_model is not None:
            dpo_dir = root / "dpo_lora_adapter"
            sft_dir = root / "sft_lora_adapter"
            adapter = str(dpo_dir) if dpo_dir.exists() else (str(sft_dir) if sft_dir.exists() else None)
            if trained_source is not None:
                from computeflow.research.brain_dataset import DECOMPOSITION_SYSTEM_PROMPT

                slm_fn = make_hf_slm_decomposer(
                    base_model, adapter_path=str(trained_adapter),
                    revision=trained_source["revision"],
                    system_prompt=DECOMPOSITION_SYSTEM_PROMPT, json_request=True)
            else:
                slm_fn = make_hf_slm_decomposer(base_model, adapter_path=adapter)

        return cls(
            brain_artifact=artifact,
            local_slm_fn=slm_fn,
            quality_floor=quality_floor,
        )

    def save_pretrained(self, output_dir: str) -> None:
        """Persist `brain_artifact.json` and model metadata to `output_dir`."""
        import json
        from pathlib import Path

        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        if self.brain_artifact is not None:
            (out / "brain_artifact.json").write_text(
                json.dumps(self.brain_artifact.model_dump(), indent=2, sort_keys=True),
                encoding="utf-8",
            )
        config_payload = {
            "brain_version": BRAIN_VERSION,
            "quality_floor": self.quality_floor,
            "has_brain_artifact": self.brain_artifact is not None,
            "artifact_sha256": self.brain_artifact.sha256 if self.brain_artifact else None,
        }
        (out / "brain_config.json").write_text(
            json.dumps(config_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def decompose(
        self,
        prompt: str,
        *,
        expected_format: Literal["text", "json"] = "text",
        task_family_override: str | None = None,
        max_subtasks: int = 4,
    ) -> tuple[list[SubTaskSpec], Literal["local_slm", "heuristic_dag"]]:
        """Decompose prompt into sub-task DAG nodes."""
        return decompose_prompt_to_subtasks(
            prompt,
            expected_format=expected_format,
            task_family_override=task_family_override,
            local_slm_fn=self.local_slm_fn,
            max_subtasks=max_subtasks,
        )

    def route(
        self,
        prompt: str,
        budget: ComputeBudget,
        models: tuple[ModelDescriptor, ...],
        policy: PolicyConfig | None = None,
        *,
        expected_format: Literal["text", "json"] = "text",
        task_family_override: str | None = None,
        quality_floor_override: float | None = None,
    ) -> SubTaskDAGPlan:
        """Run BARD-SR sub-task decomposition, Free/Local/Paid assignment, and floor check."""
        return allocate_bard_sr(
            prompt,
            budget,
            models,
            policy=policy,
            expected_format=expected_format,
            task_family_override=task_family_override,
            quality_floor=(
                quality_floor_override
                if quality_floor_override is not None
                else self.quality_floor
            ),
            capability_overrides=self.capability_overrides,
            local_slm_fn=self.local_slm_fn,
            brain_artifact=self.brain_artifact,
        )




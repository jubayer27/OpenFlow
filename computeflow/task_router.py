"""CF-060/061/062 (partial): task-aware heuristic profiling and capability-aware routing.

Opt-in only (``routing_mode="task_aware"``). The default ``rules-v0`` profiler,
existing policies, calibrated router and frozen study inputs are unchanged.

Design notes (see docs/CF068_TASK_AWARE_ROUTING.md):
* Ideas adapted from the reviewed preprints in docs/CF050_METHOD_REVIEW_2026-11-03.md
  are limited to *design principles*: route on task-conditioned need instead of a
  single scalar difficulty (SCRouter v2 joint model/budget actions) and stay
  conservative when the routing signal is uncertain (Signed Rescue Routing v1
  treats escalation as a signed gain that can also harm). No code, weights,
  numbers or claimed results are reused.
* Everything here is a hand-written heuristic. It is NOT calibrated, NOT learned
  and carries no measured quality claim. ``selection_basis`` says so explicitly.
* Model capability facts are never invented: live models default to ``unknown``.
  Only synthetic mock profiles carry illustrative synthetic strengths.
* No prompt text is stored: analyses expose only category names and numbers.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig, TaskProfile
from computeflow.planner import estimate_tokens

PROFILER_VERSION = "task-rules-v1"
CAPABILITY_REGISTRY_VERSION = "capability-registry-v1"
TIERS = ("small", "medium", "large")

Family = Literal[
    "chat", "general", "coding", "math", "reasoning", "extraction",
    "summarization", "translation", "writing", "image_generation",
]
Support = Literal["supported", "unsupported", "unknown"]

# ---------------------------------------------------------------- profiler (CF-061)

# (pattern, weight). Patterns are matched case-insensitively on word boundaries.
_FAMILY_SIGNALS: dict[str, tuple[tuple[str, float], ...]] = {
    "coding": (
        (r"```", 2.5), (r"\b(def|class|import|return|const|let|var|function|async|await)\b", 1.2),
        (r"\b(python|javascript|typescript|java|rust|golang|c\+\+|sql|bash|regex|react|api)\b", 1.5),
        (r"\b(code|bug|debug|compile|stack ?trace|exception|traceback|refactor|unit tests?)\b", 1.5),
        (r"\b(function|program|script|endpoint|repository|repo|pull request)\b", 1.0),
        (r"[{};]\s*$", 0.5), (r"\w+\(.*\)", 0.4),
    ),
    "math": (
        (r"\b(prove|proof|theorem|lemma|equation|integral|derivative|matrix|probability)\b", 2.0),
        (r"\b(calculate|compute|solve|math|algebra|geometry|how many|how much)\b", 1.4),
        (r"\d+\s*[-+*/^=]\s*\d+", 1.5), (r"\\(frac|sum|int|sqrt)", 2.0),
    ),
    "reasoning": (
        (r"\b(why|analy[sz]e|compare|trade-?offs?|evaluate|pros and cons|step by step)\b", 1.2),
        (r"\b(plan|strategy|design|architecture|decide|recommend|critique)\b", 1.0),
    ),
    "extraction": (
        (r"\b(json|yaml|csv|schema|extract|parse|fields?|table|structured)\b", 1.6),
    ),
    "summarization": (
        (r"\b(summari[sz]e|summary|tl;?dr|key points|condense|shorten)\b", 2.2),
    ),
    "translation": (
        (r"\b(translate|translation|in (english|spanish|french|german|chinese|japanese|malay|arabic|bengali))\b", 2.2),
    ),
    "writing": (
        (r"\b(write|draft|essay|story|poem|email|blog|article|rewrite|paraphrase|tone)\b", 1.3),
    ),
    "image_generation": (
        (r"\b(generate|create|draw|render|make|design)\b.{0,40}\b(image|picture|photo|logo|illustration|icon|drawing)\b", 3.0),
    ),
    "chat": (
        (r"^\s*(hi|hello|hey|thanks|thank you|good (morning|evening))\b", 2.0),
    ),
}

# Complexity cues raise difficulty independently of family.
_COMPLEXITY_SIGNALS: tuple[tuple[str, str, float], ...] = (
    ("multi_step", r"\b(then|after that|finally|step \d|first,|second,)\b", 0.06),
    ("constraints", r"\b(must|should not|without|at most|at least|exactly|ensure|only)\b", 0.04),
    ("systems_code", r"\b(concurren\w*|thread|async|distributed|race condition|memory leak|performance|optimi[sz]e|security|migration)\b", 0.12),
    ("scale_code", r"\b(architecture|multi-?file|entire (codebase|project)|microservices?|framework|system design)\b", 0.12),
    ("formal", r"\b(prove|proof|rigorous|formal|derive|complexity|big-?o)\b", 0.12),
    ("trivial", r"\b(simple|quick|brief|short|one line|one-liner|just)\b", -0.08),
)

_FAMILY_BASE = {
    "chat": 0.05, "general": 0.2, "translation": 0.2, "summarization": 0.25,
    "writing": 0.3, "extraction": 0.3, "reasoning": 0.45, "math": 0.45,
    "coding": 0.45, "image_generation": 0.3,
}
_OUTPUT_ESTIMATE = {
    "chat": 64, "general": 192, "translation": 256, "summarization": 256, "writing": 512,
    "extraction": 256, "reasoning": 512, "math": 384, "coding": 768, "image_generation": 64,
}
# Hard requirements block a model; soft ones only lower its rank.
_REQUIREMENTS = {
    "image_generation": {"hard": ("image_generation",), "soft": ()},
    "extraction": {"hard": (), "soft": ("structured_output",)},
}


class TaskAnalysis(BaseModel):
    """Prompt-free explanation of the v1 profile. Safe to log in traces."""

    model_config = ConfigDict(extra="forbid")
    profiler_version: str = PROFILER_VERSION
    family: str
    secondary_family: str | None = None
    family_scores: dict[str, float]
    complexity_signals: list[str]
    hard_requirements: list[str]
    soft_requirements: list[str]
    difficulty: float = Field(ge=0, le=1)
    uncertainty: float = Field(ge=0, le=1)
    context_tokens: int = Field(ge=0)
    output_token_estimate: int = Field(ge=1)

    def to_profile(self) -> TaskProfile:
        return TaskProfile(
            family=self.family, difficulty=self.difficulty, context_tokens=self.context_tokens,
            output_token_estimate=self.output_token_estimate,
            profiler_version=self.profiler_version, uncertainty=self.uncertainty,
        )


def analyze(prompt: str) -> TaskAnalysis:
    text = prompt.lower()
    scores: dict[str, float] = {}
    for family, signals in _FAMILY_SIGNALS.items():
        score = 0.0
        for pattern, weight in signals:
            hits = len(re.findall(pattern, text, flags=re.MULTILINE))
            score += weight * min(hits, 3)  # saturate so repetition cannot dominate
        if score:
            scores[family] = round(score, 3)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    family = ranked[0][0] if ranked else "general"
    secondary = ranked[1][0] if len(ranked) > 1 else None
    top = ranked[0][1] if ranked else 0.0
    runner = ranked[1][1] if len(ranked) > 1 else 0.0
    # Uncertainty: weak evidence or a close runner-up -> high uncertainty.
    margin = (top - runner) / top if top else 0.0
    strength = min(top / 4.0, 1.0)
    uncertainty = round(min(1.0, max(0.05, 1.0 - 0.5 * margin - 0.45 * strength)), 3)

    signals = []
    adjust = 0.0
    for name, pattern, weight in _COMPLEXITY_SIGNALS:
        hits = len(re.findall(pattern, text))
        if hits:
            signals.append(name)
            adjust += weight * min(hits, 2)  # repeated cues add once more, then saturate
    context_tokens = estimate_tokens(prompt)
    length_term = min(context_tokens / 3000, 0.2)
    mixed_term = 0.08 if secondary and runner >= 0.6 * top and secondary != "chat" else 0.0
    difficulty = _FAMILY_BASE[family] + length_term + mixed_term + adjust
    difficulty = round(min(1.0, max(0.0, difficulty)), 3)
    output = _OUTPUT_ESTIMATE[family]
    if {"systems_code", "scale_code"} & set(signals) or difficulty >= 0.7:
        output *= 2
    req = _REQUIREMENTS.get(family, {"hard": (), "soft": ()})
    return TaskAnalysis(
        family=family, secondary_family=secondary, family_scores=dict(ranked),
        complexity_signals=signals, hard_requirements=list(req["hard"]),
        soft_requirements=list(req["soft"]), difficulty=difficulty, uncertainty=uncertainty,
        context_tokens=context_tokens, output_token_estimate=output,
    )


def profile_v1(prompt: str) -> TaskProfile:
    return analyze(prompt).to_profile()


# ------------------------------------------------------ capability registry (CF-060)


class CapabilityProfile(BaseModel):
    """Versioned, provenance-carrying capability facts for one model id."""

    model_config = ConfigDict(extra="forbid")
    model_id: str
    capabilities: dict[str, Support] = Field(default_factory=dict)
    # Prior fit in [0, 1] per task family. Must cite ``source``; synthetic for mocks.
    family_fit: dict[str, float] = Field(default_factory=dict)
    source: str = "unknown"
    verified_at: str | None = None
    synthetic: bool = False

    def support(self, capability: str) -> Support:
        return self.capabilities.get(capability, "unknown")


# Illustrative synthetic profiles for offline tests only; not claims about real models.
SYNTHETIC_PROFILES: dict[str, CapabilityProfile] = {
    "mock-small": CapabilityProfile(
        model_id="mock-small", synthetic=True, source="synthetic-fixture-v1",
        capabilities={"text": "supported", "image_generation": "unsupported",
                      "structured_output": "unknown"},
        family_fit={"chat": 0.9, "general": 0.7, "translation": 0.6, "summarization": 0.6,
                    "coding": 0.3, "math": 0.3, "reasoning": 0.3},
    ),
    "mock-medium": CapabilityProfile(
        model_id="mock-medium", synthetic=True, source="synthetic-fixture-v1",
        capabilities={"text": "supported", "image_generation": "unsupported",
                      "structured_output": "supported"},
        family_fit={"general": 0.8, "writing": 0.8, "extraction": 0.8, "coding": 0.6,
                    "math": 0.6, "reasoning": 0.6, "summarization": 0.8},
    ),
    "mock-large": CapabilityProfile(
        model_id="mock-large", synthetic=True, source="synthetic-fixture-v1",
        capabilities={"text": "supported", "image_generation": "unsupported",
                      "structured_output": "supported"},
        family_fit={"coding": 0.9, "math": 0.9, "reasoning": 0.9, "writing": 0.8},
    ),
}


def capability_profile(
    model: ModelDescriptor, overrides: dict[str, CapabilityProfile] | None = None
) -> CapabilityProfile:
    if overrides and model.id in overrides:
        return overrides[model.id]
    if model.synthetic and model.id in SYNTHETIC_PROFILES:
        return SYNTHETIC_PROFILES[model.id]
    # Live models: only facts already present on the descriptor; everything else unknown.
    caps: dict[str, Support] = {"text": "supported"}
    if model.supports_schema:
        caps["structured_output"] = "supported"
    return CapabilityProfile(model_id=model.id, capabilities=caps, source="descriptor_only")


# ------------------------------------------------------------- routing (CF-062)


def desired_tier(analysis_or_profile: TaskProfile, policy: PolicyConfig) -> tuple[str, bool]:
    """Difficulty tier, bumped one level when uncertain near a threshold (conservative)."""
    d, u = analysis_or_profile.difficulty, analysis_or_profile.uncertainty
    tier = "small" if d < policy.small_threshold else "medium" if d < policy.large_threshold else "large"
    near = min(abs(d - policy.small_threshold), abs(d - policy.large_threshold)) < 0.1
    bumped = False
    if u >= 0.6 and near and tier != "large" and analysis_or_profile.family != "chat":
        tier, bumped = TIERS[TIERS.index(tier) + 1], True
    return tier, bumped


def plan_task_aware(
    profile_: TaskProfile,
    budget: ComputeBudget,
    models: tuple[ModelDescriptor, ...],
    policy: PolicyConfig,
    *,
    analysis: TaskAnalysis | None = None,
    desired_tier_override: str | None = None,
    output_allowance: int | None = None,
    revision: int = 1,
    routing_priority: str = "balanced",
    latency_estimates_ms: dict | None = None,
    capability_overrides: dict[str, CapabilityProfile] | None = None,
) -> Plan | None:
    from computeflow.planner import plan as base_plan

    hard = list(analysis.hard_requirements) if analysis else list(
        _REQUIREMENTS.get(profile_.family, {"hard": ()})["hard"])
    soft = list(analysis.soft_requirements) if analysis else list(
        _REQUIREMENTS.get(profile_.family, {"soft": ()})["soft"])
    base_policy = policy.model_copy(update={"routing_mode": "adaptive"})
    rejected: list[dict[str, str]] = []
    eligible = []
    for model in sorted((m for m in models if m.enabled), key=lambda m: m.id):
        caps = capability_profile(model, capability_overrides)
        missing = [c for c in hard if caps.support(c) != "supported"]
        if missing:
            rejected.append({"model_id": model.id, "reason": f"missing_capability_{missing[0]}"})
            continue
        eligible.append((model, caps))

    if routing_priority != "balanced":
        chosen = base_plan(
            profile_, budget, tuple(m for m, _ in eligible), base_policy,
            desired_tier=desired_tier_override, output_allowance=output_allowance,
            revision=revision, routing_priority=routing_priority,
            latency_estimates_ms=latency_estimates_ms,
        )
        if chosen:
            chosen.rejected_alternatives = rejected + chosen.rejected_alternatives
            chosen.selection_basis = f"task_aware_filter_{PROFILER_VERSION}_then_{chosen.selection_basis}"
        return chosen

    target, bumped = (desired_tier_override, False) if desired_tier_override else desired_tier(profile_, policy)
    scored = []
    for model, caps in eligible:
        if desired_tier_override and model.tier != desired_tier_override:
            continue  # escalation/replan asks for one tier explicitly
        candidate = base_plan(
            profile_, budget, (model,), base_policy,
            desired_tier=desired_tier_override, output_allowance=output_allowance,
            revision=revision,
        )
        if candidate is None:
            rejected.append({"model_id": model.id, "reason": "infeasible_budget_or_context"})
            continue
        soft_missing = sum(caps.support(c) == "unsupported" for c in soft)
        soft_unknown = sum(caps.support(c) == "unknown" for c in soft)
        fit = caps.family_fit.get(profile_.family)
        distance = abs(TIERS.index(model.tier) - TIERS.index(target)) if model.tier in TIERS else 3
        # Under-provisioning is worse than over-provisioning for hard tasks.
        under = model.tier in TIERS and TIERS.index(model.tier) < TIERS.index(target)
        key = (
            soft_missing, distance, under, soft_unknown,
            -(fit if fit is not None else 0.5),  # unknown fit = neutral prior
            candidate.reserved_micro_usd, model.id,
        )
        scored.append((key, candidate, caps, fit))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0])
    _, chosen, caps, fit = scored[0]
    chosen.rejected_alternatives = rejected + chosen.rejected_alternatives
    chosen.reason = f"task_{profile_.family}_target_{target}{'_uncertainty_bump' if bumped else ''}_feasible_{chosen.tier}"
    chosen.selection_basis = (
        f"heuristic_task_aware_{PROFILER_VERSION}_fit_"
        f"{'synthetic' if caps.synthetic else 'sourced' if fit is not None else 'unknown'}_uncalibrated"
    )
    return chosen

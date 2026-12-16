"""Learned budget-conditioned continuation and surgical repair controllers (CF-081 / CF-082)."""

from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

ContinuationActionKind = Literal["stop", "expand_cap", "handoff_worker", "repair_node"]


class ContinuationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verifier_state: str
    task_family: str = "general"
    step_count: int = Field(default=0, ge=0)
    has_delimiter: bool = False
    equation_mismatch_count: int = Field(default=0, ge=0)
    remaining_tokens: int = Field(default=0, ge=0)
    remaining_micro_usd: int = Field(default=0, ge=0)
    remaining_calls: int = Field(default=0, ge=0)
    initial_tier: str = "small"
    prompt_length_chars: int = Field(default=0, ge=0)
    initial_tokens_used: int = Field(default=0, ge=0)
    initial_selector_prob: float = Field(default=0.5, ge=0.0, le=1.0)
    escalation_selector_prob: float = Field(default=0.5, ge=0.0, le=1.0)


class CandidateContinuationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ContinuationActionKind
    target_tier: str | None = None
    target_max_tokens: int = Field(default=0, ge=0)
    estimated_tokens: int = Field(default=0, ge=0)
    estimated_micro_usd: int = Field(default=0, ge=0)
    estimated_latency_ms: int = Field(default=0, ge=0)


class ContinuationEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ContinuationActionKind
    target_tier: str | None = None
    target_max_tokens: int = Field(default=0, ge=0)
    p_rescue: float = Field(ge=0.0, le=1.0)
    p_harm: float = Field(ge=0.0, le=1.0)
    expected_signed_gain: float
    utility_score: float
    controller_id: str


class ContinuationController(Protocol):
    controller_id: str

    def recommend(
        self,
        state: ContinuationState,
        feasible_actions: list[CandidateContinuationAction],
    ) -> ContinuationEstimate: ...


def _sigmoid(x: float) -> float:
    x_clamped = max(-20.0, min(20.0, x))
    return 1.0 / (1.0 + math.exp(-x_clamped))


def _verify_and_load_json(path: Path, expected_sha256: str | None) -> dict:
    raw_bytes = path.read_bytes()
    if expected_sha256 is not None:
        actual = hashlib.sha256(raw_bytes).hexdigest()
        if actual != expected_sha256:
            raise ValueError(f"Controller artifact hash mismatch: {actual} != {expected_sha256}")
    return json.loads(raw_bytes.decode("utf-8"))


def _stop_estimate(controller_id: str) -> ContinuationEstimate:
    return ContinuationEstimate(
        action="stop",
        target_tier=None,
        target_max_tokens=0,
        p_rescue=0.0,
        p_harm=0.0,
        expected_signed_gain=0.0,
        utility_score=0.0,
        controller_id=controller_id,
    )


def extract_continuation_features(
    state: ContinuationState, action: CandidateContinuationAction
) -> dict[str, float]:
    """Extract strictly inference-time features (no gold labels or hidden test answers)."""
    return {
        "bias": 1.0,
        f"vstate:{state.verifier_state}": 1.0,
        f"family:{state.task_family}": 1.0,
        f"vstate_family:{state.verifier_state}:{state.task_family}": 1.0,
        f"action:{action.action}": 1.0,
        f"target_tier:{action.target_tier or 'none'}": 1.0,
        "has_delimiter": 1.0 if state.has_delimiter else 0.0,
        "has_eq_mismatch": 1.0 if state.equation_mismatch_count > 0 else 0.0,
        "step_count_norm": min(1.0, state.step_count / 8.0),
        "remaining_tokens_norm": min(1.0, state.remaining_tokens / 4096.0),
        "est_cost_norm": min(1.0, action.estimated_micro_usd / 10_000.0),
        "est_latency_norm": min(1.0, action.estimated_latency_ms / 10_000.0),
        "init_tokens_norm": min(1.0, state.initial_tokens_used / 4096.0),
        "init_prob": float(state.initial_selector_prob),
        "esc_prob": float(state.escalation_selector_prob),
        "prob_margin": float(state.escalation_selector_prob - state.initial_selector_prob),
    }


class LinearLogisticContinuationController:
    """Calibrated CPU logistic rescue/harm predictor for budget-conditioned continuation."""

    controller_family = "linear_logistic"

    def __init__(
        self,
        *,
        rescue_weights: dict[str, float],
        harm_weights: dict[str, float],
        cost_penalty_weight: float = 0.05,
        harm_aversion_weight: float = 1.0,
        latency_penalty_weight: float = 0.0,
        temperature: float = 1.0,
        controller_id: str = "linear-logistic-v1",
    ):
        self.rescue_weights = dict(rescue_weights)
        self.harm_weights = dict(harm_weights)
        self.cost_penalty_weight = cost_penalty_weight
        self.harm_aversion_weight = harm_aversion_weight
        self.latency_penalty_weight = float(latency_penalty_weight)
        self.temperature = max(1e-3, float(temperature))
        self.controller_id = controller_id

    @classmethod
    def from_json_file(
        cls, path: Path, *, expected_sha256: str | None = None
    ) -> LinearLogisticContinuationController:
        payload = _verify_and_load_json(path, expected_sha256)
        return cls(
            rescue_weights=payload["rescue_weights"],
            harm_weights=payload["harm_weights"],
            cost_penalty_weight=float(payload.get("cost_penalty_weight", 0.05)),
            harm_aversion_weight=float(payload.get("harm_aversion_weight", 1.0)),
            latency_penalty_weight=float(payload.get("latency_penalty_weight", 0.0)),
            temperature=float(payload.get("temperature", 1.0)),
            controller_id=str(payload.get("controller_id", "linear-logistic-v1")),
        )

    def _score_action(
        self, state: ContinuationState, candidate: CandidateContinuationAction
    ) -> ContinuationEstimate:
        if candidate.action == "stop":
            return _stop_estimate(self.controller_id)
        feats = extract_continuation_features(state, candidate)
        rescue_logit = sum(self.rescue_weights.get(k, 0.0) * v for k, v in feats.items())
        harm_logit = sum(self.harm_weights.get(k, 0.0) * v for k, v in feats.items())
        p_rescue = _sigmoid(rescue_logit / self.temperature)
        p_harm = _sigmoid(harm_logit / self.temperature)
        signed_gain = p_rescue - self.harm_aversion_weight * p_harm
        cost_penalty = self.cost_penalty_weight * (candidate.estimated_micro_usd / 1000.0)
        latency_penalty = self.latency_penalty_weight * (candidate.estimated_latency_ms / 1000.0)
        utility = signed_gain - cost_penalty - latency_penalty
        return ContinuationEstimate(
            action=candidate.action,
            target_tier=candidate.target_tier,
            target_max_tokens=candidate.target_max_tokens,
            p_rescue=p_rescue,
            p_harm=p_harm,
            expected_signed_gain=signed_gain,
            utility_score=utility,
            controller_id=self.controller_id,
        )

    def recommend(
        self,
        state: ContinuationState,
        feasible_actions: list[CandidateContinuationAction],
    ) -> ContinuationEstimate:
        if state.verifier_state == "step_verified" or state.remaining_calls < 1:
            return _stop_estimate(self.controller_id)
        scored = [self._score_action(state, cand) for cand in feasible_actions]
        if not scored:
            return _stop_estimate(self.controller_id)
        return max(scored, key=lambda est: est.utility_score)


class MLPContinuationController:
    """Calibrated 2-layer ReLU MLP rescue/harm predictor for budget-conditioned continuation."""

    controller_family = "mlp"

    def __init__(
        self,
        *,
        feature_names: list[str],
        w1: list[list[float]],
        b1: list[float],
        w2_rescue: list[float],
        b2_rescue: float,
        w2_harm: list[float],
        b2_harm: float,
        temperature: float = 1.0,
        cost_penalty_weight: float = 0.05,
        harm_aversion_weight: float = 1.0,
        latency_penalty_weight: float = 0.0,
        controller_id: str = "mlp-continuation-v1",
    ):
        self.feature_names = list(feature_names)
        self.w1 = [list(row) for row in w1]
        self.b1 = list(b1)
        self.w2_rescue = list(w2_rescue)
        self.b2_rescue = float(b2_rescue)
        self.w2_harm = list(w2_harm)
        self.b2_harm = float(b2_harm)
        self.temperature = max(1e-3, float(temperature))
        self.cost_penalty_weight = float(cost_penalty_weight)
        self.harm_aversion_weight = float(harm_aversion_weight)
        self.latency_penalty_weight = float(latency_penalty_weight)
        self.controller_id = controller_id
        hidden_dim = len(self.b1)
        if len(self.w1) != len(self.feature_names):
            raise ValueError("MLP w1 row count must match feature_names")
        if any(len(row) != hidden_dim for row in self.w1):
            raise ValueError("MLP w1 column count must match b1")
        if len(self.w2_rescue) != hidden_dim or len(self.w2_harm) != hidden_dim:
            raise ValueError("MLP output weights must match hidden dimension")

    @classmethod
    def from_json_file(
        cls, path: Path, *, expected_sha256: str | None = None
    ) -> MLPContinuationController:
        payload = _verify_and_load_json(path, expected_sha256)
        return cls(
            feature_names=payload["feature_names"],
            w1=payload["w1"],
            b1=payload["b1"],
            w2_rescue=payload["w2_rescue"],
            b2_rescue=float(payload["b2_rescue"]),
            w2_harm=payload["w2_harm"],
            b2_harm=float(payload["b2_harm"]),
            temperature=float(payload.get("temperature", 1.0)),
            cost_penalty_weight=float(payload.get("cost_penalty_weight", 0.05)),
            harm_aversion_weight=float(payload.get("harm_aversion_weight", 1.0)),
            latency_penalty_weight=float(payload.get("latency_penalty_weight", 0.0)),
            controller_id=str(payload.get("controller_id", "mlp-continuation-v1")),
        )

    def _forward_logits(self, feats: dict[str, float]) -> tuple[float, float]:
        hidden_dim = len(self.b1)
        hidden = list(self.b1)
        for idx, fname in enumerate(self.feature_names):
            val = feats.get(fname, 0.0)
            if val == 0.0:
                continue
            row = self.w1[idx]
            for h in range(hidden_dim):
                hidden[h] += val * row[h]
        rescue_logit = self.b2_rescue
        harm_logit = self.b2_harm
        for h in range(hidden_dim):
            act = max(0.0, hidden[h])
            if act > 0.0:
                rescue_logit += act * self.w2_rescue[h]
                harm_logit += act * self.w2_harm[h]
        return rescue_logit, harm_logit

    def _score_action(
        self, state: ContinuationState, candidate: CandidateContinuationAction
    ) -> ContinuationEstimate:
        if candidate.action == "stop":
            return _stop_estimate(self.controller_id)
        feats = extract_continuation_features(state, candidate)
        rescue_logit, harm_logit = self._forward_logits(feats)
        p_rescue = _sigmoid(rescue_logit / self.temperature)
        p_harm = _sigmoid(harm_logit / self.temperature)
        signed_gain = p_rescue - self.harm_aversion_weight * p_harm
        cost_penalty = self.cost_penalty_weight * (candidate.estimated_micro_usd / 1000.0)
        latency_penalty = self.latency_penalty_weight * (candidate.estimated_latency_ms / 1000.0)
        utility = signed_gain - cost_penalty - latency_penalty
        return ContinuationEstimate(
            action=candidate.action,
            target_tier=candidate.target_tier,
            target_max_tokens=candidate.target_max_tokens,
            p_rescue=p_rescue,
            p_harm=p_harm,
            expected_signed_gain=signed_gain,
            utility_score=utility,
            controller_id=self.controller_id,
        )

    def recommend(
        self,
        state: ContinuationState,
        feasible_actions: list[CandidateContinuationAction],
    ) -> ContinuationEstimate:
        if state.verifier_state == "step_verified" or state.remaining_calls < 1:
            return _stop_estimate(self.controller_id)
        scored = [self._score_action(state, cand) for cand in feasible_actions]
        if not scored:
            return _stop_estimate(self.controller_id)
        return max(scored, key=lambda est: est.utility_score)


def _eval_tree(node: dict, feats: dict[str, float]) -> float:
    """Evaluate a recursive or stump GBDT tree node."""
    if "value" in node:
        return float(node["value"])
    val = feats.get(str(node["feature"]), 0.0)
    thresh = float(node["threshold"])
    if val <= thresh:
        if "left" in node:
            return _eval_tree(node["left"], feats)
        return float(node["left_val"])
    if "right" in node:
        return _eval_tree(node["right"], feats)
    return float(node["right_val"])


class GBDTContinuationController:
    """Calibrated boosted decision-tree rescue/harm predictor for continuation."""

    controller_family = "gbdt"

    def __init__(
        self,
        *,
        rescue_base_log_odds: float,
        harm_base_log_odds: float,
        rescue_trees: list[dict],
        harm_trees: list[dict],
        temperature: float = 1.0,
        cost_penalty_weight: float = 0.05,
        harm_aversion_weight: float = 1.0,
        latency_penalty_weight: float = 0.0,
        controller_id: str = "gbdt-continuation-v1",
    ):
        self.rescue_base_log_odds = float(rescue_base_log_odds)
        self.harm_base_log_odds = float(harm_base_log_odds)
        self.rescue_trees = list(rescue_trees)
        self.harm_trees = list(harm_trees)
        self.temperature = max(1e-3, float(temperature))
        self.cost_penalty_weight = float(cost_penalty_weight)
        self.harm_aversion_weight = float(harm_aversion_weight)
        self.latency_penalty_weight = float(latency_penalty_weight)
        self.controller_id = controller_id

    @classmethod
    def from_json_file(
        cls, path: Path, *, expected_sha256: str | None = None
    ) -> GBDTContinuationController:
        payload = _verify_and_load_json(path, expected_sha256)
        return cls(
            rescue_base_log_odds=float(payload["rescue_base_log_odds"]),
            harm_base_log_odds=float(payload["harm_base_log_odds"]),
            rescue_trees=list(payload["rescue_trees"]),
            harm_trees=list(payload["harm_trees"]),
            temperature=float(payload.get("temperature", 1.0)),
            cost_penalty_weight=float(payload.get("cost_penalty_weight", 0.05)),
            harm_aversion_weight=float(payload.get("harm_aversion_weight", 1.0)),
            latency_penalty_weight=float(payload.get("latency_penalty_weight", 0.0)),
            controller_id=str(payload.get("controller_id", "gbdt-continuation-v1")),
        )

    def _score_action(
        self, state: ContinuationState, candidate: CandidateContinuationAction
    ) -> ContinuationEstimate:
        if candidate.action == "stop":
            return _stop_estimate(self.controller_id)
        feats = extract_continuation_features(state, candidate)
        rescue_logit = self.rescue_base_log_odds + sum(
            _eval_tree(tree, feats) for tree in self.rescue_trees
        )
        harm_logit = self.harm_base_log_odds + sum(
            _eval_tree(tree, feats) for tree in self.harm_trees
        )
        p_rescue = _sigmoid(rescue_logit / self.temperature)
        p_harm = _sigmoid(harm_logit / self.temperature)
        signed_gain = p_rescue - self.harm_aversion_weight * p_harm
        cost_penalty = self.cost_penalty_weight * (candidate.estimated_micro_usd / 1000.0)
        latency_penalty = self.latency_penalty_weight * (candidate.estimated_latency_ms / 1000.0)
        utility = signed_gain - cost_penalty - latency_penalty
        return ContinuationEstimate(
            action=candidate.action,
            target_tier=candidate.target_tier,
            target_max_tokens=candidate.target_max_tokens,
            p_rescue=p_rescue,
            p_harm=p_harm,
            expected_signed_gain=signed_gain,
            utility_score=utility,
            controller_id=self.controller_id,
        )

    def recommend(
        self,
        state: ContinuationState,
        feasible_actions: list[CandidateContinuationAction],
    ) -> ContinuationEstimate:
        if state.verifier_state == "step_verified" or state.remaining_calls < 1:
            return _stop_estimate(self.controller_id)
        scored = [self._score_action(state, cand) for cand in feasible_actions]
        if not scored:
            return _stop_estimate(self.controller_id)
        return max(scored, key=lambda est: est.utility_score)


def load_continuation_controller(
    path: Path, *, expected_sha256: str | None = None
) -> ContinuationController:
    """Load any supported SHA-256-verified continuation controller family."""
    payload = _verify_and_load_json(path, expected_sha256)
    family = str(payload.get("controller_family", "linear_logistic"))
    if family == "linear_logistic":
        return LinearLogisticContinuationController.from_json_file(
            path, expected_sha256=expected_sha256
        )
    if family == "mlp":
        return MLPContinuationController.from_json_file(
            path, expected_sha256=expected_sha256
        )
    if family == "gbdt":
        return GBDTContinuationController.from_json_file(
            path, expected_sha256=expected_sha256
        )
    raise ValueError(f"Unsupported controller_family: {family}")


PINNED_MULTIDOMAIN_CONTROLLERS: dict[str, tuple[str, str]] = {
    "logistic": (
        "experiments/models/multidomain-controllers-r2/logistic-v2.json",
        "68c7aa6202fb6b2ff383ddfe12af52f213fc2033096f196cd81df24f74225f58",
    ),
    "mlp": (
        "experiments/models/multidomain-controllers-r2/mlp-v2.json",
        "b3ec3a9ee36f509fcecead77949200c9ab4d3c2cfafc1f9ec25833148781d054",
    ),
    "gbdt": (
        "experiments/models/multidomain-controllers-r2/gbdt-v2.json",
        "3a10a7a3c22e69df1b7c18c2e030fa1d0ea3233592e17f68a7e78fd1ce63bf83",
    ),
}

# Paper v1.1 Revision r3 SHA-256-locked multi-domain continuation controllers (CF-110/CF-111).
PINNED_MULTIDOMAIN_CONTROLLERS_V3: dict[str, tuple[str, str]] = {
    "logistic": (
        "experiments/models/multidomain-controllers-r3/logistic-v3.json",
        "fa726b06c5ee7f9368891ab70b043148469766fed40b40102a512ef24d50e23c",
    ),
    "mlp": (
        "experiments/models/multidomain-controllers-r3/mlp-v3.json",
        "45575898b01129cb55e3f10f0548b22c460cdef6d64e7dfd915f6c3efd23eeda",
    ),
    "gbdt": (
        "experiments/models/multidomain-controllers-r3/gbdt-v3.json",
        "5d94c565f6720a0c50bd52a38e86adea1b9ba3ae658bf9482c835b3c70b2a3bc",
    ),
}


@lru_cache(maxsize=16)
def get_runtime_continuation_controller(
    family: str, revision: str = "v2"
) -> ContinuationController | None:
    """Return a pinned multi-domain continuation controller (v2 or v1.1 r3/v3) or fallback."""
    if family == "heuristic":
        return None
    table = PINNED_MULTIDOMAIN_CONTROLLERS_V3 if revision == "v3" else PINNED_MULTIDOMAIN_CONTROLLERS
    if family not in table:
        raise ValueError(f"Unsupported continuation controller family: {family}")
    rel_path, expected_sha = table[family]
    artifact = Path(__file__).resolve().parents[1] / rel_path
    if artifact.exists():
        return load_continuation_controller(artifact, expected_sha256=expected_sha)
    if family == "logistic":
        return LinearLogisticContinuationController(
            rescue_weights={
                "bias": 0.45,
                "vstate:truncated": 0.95,
                "vstate:format_invalid": 0.70,
                "vstate:unverified_bare": 0.35,
                "vstate:equation_mismatch": 0.80,
                "vstate:low_confidence_small": 0.65,
                "action:handoff_worker": 0.40,
            },
            harm_weights={"bias": -3.2, "tier:small->large": 0.15},
            temperature=1.0,
            harm_aversion_weight=0.35,
            cost_penalty_weight=0.002,
            controller_id="logistic-fallback-v2",
        )
    if family == "mlp":
        feats = [
            "action:handoff_worker",
            "bias",
            "vstate:equation_mismatch",
            "vstate:format_invalid",
            "vstate:low_confidence_small",
            "vstate:truncated",
            "vstate:unverified_bare",
        ]
        return MLPContinuationController(
            feature_names=feats,
            w1=[[1.0, 0.2]] * len(feats),
            b1=[0.0, 0.0],
            w2_rescue=[0.4, 0.2],
            b2_rescue=0.1,
            w2_harm=[-0.5, -0.5],
            b2_harm=-2.5,
            temperature=1.0,
            harm_aversion_weight=0.35,
            cost_penalty_weight=0.002,
            controller_id="mlp-fallback-v2",
        )
    return GBDTContinuationController(
        rescue_base_log_odds=0.75,
        harm_base_log_odds=-3.2,
        rescue_trees=[{"feature": "vstate:step_verified", "threshold": 0.5, "left": 0.35, "right": -2.0}],
        harm_trees=[{"feature": "vstate:step_verified", "threshold": 0.5, "left": 0.0, "right": 1.0}],
        temperature=1.0,
        harm_aversion_weight=0.35,
        cost_penalty_weight=0.002,
        controller_id="gbdt-fallback-v2",
    )


HybridRouteMode = Literal["fast_1hop", "direct_specialist_1hop", "surgical_2hop_cascade", "abstain"]


class UnifiedHybridRouterDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: HybridRouteMode
    primary_model: str | None
    specialist_model: str | None
    expected_utility: float
    expected_latency_ms: float
    expected_tokens: float
    reason: str


def choose_hybrid_action(
    *,
    fast_model: str | None,
    fast_prob: float,
    fast_est_tokens: float,
    fast_est_latency_ms: float,
    specialist_model: str | None,
    specialist_prob: float,
    specialist_est_tokens: float,
    specialist_est_latency_ms: float,
    max_tokens: int | None = None,
    max_latency_ms: float | None = None,
    token_penalty: float = 0.0,
    latency_penalty_per_sec: float = 0.0,
    direct_margin_threshold: float = 0.14,
    cascade_margin_threshold: float = 0.03,
) -> UnifiedHybridRouterDecision:
    """Unified 3-action pre-dispatch hybrid router (1-hop fast, 1-hop specialist, or 2-hop cascade).

    Enforces hard pre-dispatch token and latency SLA caps before dispatch, skips Call 1 directly to
    the specialist when the fast model's predicted deficit exceeds `direct_margin_threshold` (saving
    2-hop latency & wasted tokens), and uses surgical 2-hop cascade only in the uncertain band.
    """
    fast_ok = fast_model is not None and (
        (max_tokens is None or fast_est_tokens <= max_tokens)
        and (max_latency_ms is None or fast_est_latency_ms <= max_latency_ms)
    )
    spec_ok = specialist_model is not None and (
        (max_tokens is None or specialist_est_tokens <= max_tokens)
        and (max_latency_ms is None or specialist_est_latency_ms <= max_latency_ms)
    )
    if not fast_ok and not spec_ok:
        return UnifiedHybridRouterDecision(
            mode="abstain",
            primary_model=None,
            specialist_model=None,
            expected_utility=-1.0,
            expected_latency_ms=0.0,
            expected_tokens=0.0,
            reason="no_feasible_model_within_6d_cap",
        )
    if spec_ok and not fast_ok:
        u_spec = (
            specialist_prob
            - token_penalty * (specialist_est_tokens / 1000.0)
            - latency_penalty_per_sec * (specialist_est_latency_ms / 1000.0)
        )
        return UnifiedHybridRouterDecision(
            mode="direct_specialist_1hop",
            primary_model=specialist_model,
            specialist_model=specialist_model,
            expected_utility=u_spec,
            expected_latency_ms=specialist_est_latency_ms,
            expected_tokens=specialist_est_tokens,
            reason="only_specialist_feasible",
        )
    if fast_ok and not spec_ok:
        u_fast = (
            fast_prob
            - token_penalty * (fast_est_tokens / 1000.0)
            - latency_penalty_per_sec * (fast_est_latency_ms / 1000.0)
        )
        return UnifiedHybridRouterDecision(
            mode="fast_1hop",
            primary_model=fast_model,
            specialist_model=None,
            expected_utility=u_fast,
            expected_latency_ms=fast_est_latency_ms,
            expected_tokens=fast_est_tokens,
            reason="only_fast_feasible",
        )

    # Both fast and specialist fit in 1 hop; check if 2-hop cascade fits inside budget/SLA.
    two_hop_ok = (
        (max_tokens is None or (fast_est_tokens + specialist_est_tokens) <= max_tokens)
        and (max_latency_ms is None or (fast_est_latency_ms + specialist_est_latency_ms) <= max_latency_ms)
    )
    margin = specialist_prob - fast_prob
    u_fast = (
        fast_prob
        - token_penalty * (fast_est_tokens / 1000.0)
        - latency_penalty_per_sec * (fast_est_latency_ms / 1000.0)
    )
    u_direct = (
        specialist_prob
        - token_penalty * (specialist_est_tokens / 1000.0)
        - latency_penalty_per_sec * (specialist_est_latency_ms / 1000.0)
    )

    if fast_model == specialist_model or margin < cascade_margin_threshold:
        return UnifiedHybridRouterDecision(
            mode="fast_1hop",
            primary_model=fast_model,
            specialist_model=specialist_model,
            expected_utility=u_fast,
            expected_latency_ms=fast_est_latency_ms,
            expected_tokens=fast_est_tokens,
            reason="fast_high_confidence_1hop",
        )

    # Direct 1-hop specialist wins when fast deficit is large OR 2-hop won't fit under cap/SLA.
    if (margin >= direct_margin_threshold or not two_hop_ok) and u_direct >= u_fast:
        return UnifiedHybridRouterDecision(
            mode="direct_specialist_1hop",
            primary_model=specialist_model,
            specialist_model=specialist_model,
            expected_utility=u_direct,
            expected_latency_ms=specialist_est_latency_ms,
            expected_tokens=specialist_est_tokens,
            reason="direct_specialist_avoids_2hop_tax" if margin >= direct_margin_threshold else "tight_cap_1hop_specialist",
        )

    if two_hop_ok:
        p_esc = max(0.05, min(0.95, 1.0 - fast_prob))
        exp_tok = fast_est_tokens + p_esc * specialist_est_tokens
        exp_lat = fast_est_latency_ms + p_esc * specialist_est_latency_ms
        # Verification + Phi_synth preserves specialist accuracy while saving expected tokens/latency
        # whenever fast_prob is high enough that expected 2-hop cost < direct specialist cost.
        u_casc = (
            specialist_prob
            - token_penalty * (exp_tok / 1000.0)
            - latency_penalty_per_sec * (exp_lat / 1000.0)
        )
        if u_casc >= u_fast and (u_casc >= u_direct or margin < direct_margin_threshold):
            return UnifiedHybridRouterDecision(
                mode="surgical_2hop_cascade",
                primary_model=fast_model,
                specialist_model=specialist_model,
                expected_utility=u_casc,
                expected_latency_ms=exp_lat,
                expected_tokens=exp_tok,
                reason="uncertain_band_2hop_verify_cascade",
            )

    if u_direct >= u_fast:
        return UnifiedHybridRouterDecision(
            mode="direct_specialist_1hop",
            primary_model=specialist_model,
            specialist_model=specialist_model,
            expected_utility=u_direct,
            expected_latency_ms=specialist_est_latency_ms,
            expected_tokens=specialist_est_tokens,
            reason="utility_favors_direct_specialist",
        )
    return UnifiedHybridRouterDecision(
        mode="fast_1hop",
        primary_model=fast_model,
        specialist_model=specialist_model,
        expected_utility=u_fast,
        expected_latency_ms=fast_est_latency_ms,
        expected_tokens=fast_est_tokens,
        reason="utility_favors_fast_1hop",
    )

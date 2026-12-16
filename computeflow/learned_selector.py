"""CF-078: pinned historical selector boundary for offline compound experiments.

Historical scores rank explicit synthetic worker bindings; they are never runtime
quality bounds. No automatic provider aliasing or live deployment is permitted.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from computeflow.contracts import (
    ComputeBudget,
    ModelDescriptor,
    Plan,
    PolicyConfig,
    TaskProfile,
    Usage,
)
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import plan

SCHEMA = "historical-initial-selector-v1"
DIMENSION = 2048


def canonical(value) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def fingerprint(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def request_features(request: str) -> dict[int, float]:
    text = unicodedata.normalize("NFKC", request).casefold()
    tokens = re.findall(r"\d+(?:[.,]\d+)*|[a-z_]+", text)
    tokens = ["<number>" if token[0].isdigit() else token for token in tokens]
    features = Counter()
    for key in ["u:" + t for t in tokens] + ["b:" + a + "\x1f" + b for a, b in pairwise(tokens)]:
        value = hashlib.blake2b(key.encode(), digest_size=8).digest()
        features[int.from_bytes(value[:4], "little") % DIMENSION] += 1 if value[7] & 1 else -1
    clipped = {i: max(-3, min(3, value)) for i, value in features.items() if value}
    norm = math.sqrt(sum(v * v for v in clipped.values()))
    return {i: value / norm for i, value in clipped.items()} if norm else {}


class HistoricalAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    model_id: str = Field(min_length=1, max_length=200)
    generation_settings: None = None
    action_scope: Literal["historical_model_only"] = "historical_model_only"


class WorkerBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    worker_model_id: str = Field(min_length=1, max_length=200)
    descriptor_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_action: HistoricalAction
    evidence_scope: Literal["synthetic_contract"] = "synthetic_contract"


class Predictor(Protocol):
    artifact_sha256: str
    actions: tuple[HistoricalAction, ...]

    def predict(self, request: str, actions: list[HistoricalAction]) -> list[float]: ...


class FrozenHistoricalPredictor:
    """Load selected numeric weights only, pinned by an externally supplied hash."""

    def __init__(self, root: Path, *, selection_sha256: str):
        import numpy as np

        selection_path = root / "selection.json"
        if selection_path.is_symlink() or file_hash(selection_path) != selection_sha256:
            raise ValueError("Selector selection hash mismatch")
        selection = json.loads(selection_path.read_text())
        name = selection["weights_file"]
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".npz"):
            raise ValueError("Unsafe selector weight path")
        path = root / name
        if path.is_symlink() or file_hash(path) != selection["weights_sha256"]:
            raise ValueError("Selector numeric weight hash mismatch")
        if selection["feature_dimension"] != DIMENSION:
            raise ValueError("Unsupported selector feature schema")
        self.actions = tuple(
            HistoricalAction.model_validate(a) for a in selection["candidate_actions"]
        )
        if len({a.model_id for a in self.actions}) != len(self.actions):
            raise ValueError("Duplicate source action identity")
        with np.load(path, allow_pickle=False) as weights:
            if set(weights.files) != {"coefficients", "intercept"}:
                raise ValueError("Unexpected numeric artifact fields")
            self._coefficients = weights["coefficients"].copy()
            self._intercept = weights["intercept"].copy()
        if self._coefficients.shape != (DIMENSION, len(self.actions)) or self._intercept.shape != (
            len(self.actions),
        ):
            raise ValueError("Selector numeric shape mismatch")
        if not np.isfinite(self._coefficients).all() or not np.isfinite(self._intercept).all():
            raise ValueError("Nonfinite selector weights")
        self._coefficients.flags.writeable = False
        self._intercept.flags.writeable = False
        self.artifact_sha256 = fingerprint(
            {
                "schema": SCHEMA,
                "selection_sha256": selection_sha256,
                "weights_sha256": selection["weights_sha256"],
                "runtime_sha256": file_hash(Path(__file__)),
            }
        )

    def predict(self, request: str, actions: list[HistoricalAction]) -> list[float]:
        import numpy as np

        x = np.zeros(DIMENSION, dtype=np.float32)
        for i, value in request_features(request).items():
            x[i] = value
        logits = x @ self._coefficients + self._intercept
        scores = 1 / (1 + np.exp(-np.clip(logits, -60, 60)))
        indices = {a: i for i, a in enumerate(self.actions)}
        return [float(scores[indices[a]]) for a in actions]


@dataclass(frozen=True)
class SelectorOutcome:
    plan: Plan | None
    reason: str
    usage_unknown: bool = False


class InitialSelectorBridge:
    def __init__(self, predictor: Predictor, bindings: tuple[WorkerBinding, ...]):
        if not re.fullmatch(r"[a-f0-9]{64}", predictor.artifact_sha256):
            raise ValueError("Invalid selector artifact identity")
        if len({b.worker_model_id for b in bindings}) != len(bindings) or len(
            {b.source_action for b in bindings}
        ) != len(bindings):
            raise ValueError("Bindings must be one-to-one")
        if any(b.source_action not in predictor.actions for b in bindings):
            raise ValueError("Binding uses unknown historical action")
        self._predictor = predictor
        self._bindings = tuple(sorted(bindings, key=lambda b: b.worker_model_id))
        self.artifact_sha256 = predictor.artifact_sha256
        self.bindings_sha256 = fingerprint([b.model_dump() for b in self._bindings])

    def select(
        self,
        request: str,
        profile: TaskProfile,
        budget: ComputeBudget,
        models: tuple[ModelDescriptor, ...],
        policy: PolicyConfig,
        ledger: DurableBudgetLedger,
        emit: Callable[[str, dict], None],
        *,
        output_allowance: int | None = None,
        routing_priority: str = "balanced",
        latency_estimates_ms: dict | None = None,
    ) -> SelectorOutcome:
        snapshot = ledger.snapshot()
        if snapshot.usage_status != "known" or snapshot.violations:
            return SelectorOutcome(
                None, "selector_prior_usage_unreconciled", snapshot.consumed_tokens is None
            )
        by_id = {m.id: m for m in models}
        feasible = []
        rejected = []
        worker_budget = budget.model_copy(
            update={"max_model_calls": max(0, budget.max_model_calls - 1)}
        )
        for binding in self._bindings:
            worker = by_id.get(binding.worker_model_id)
            if worker is None or not worker.enabled:
                rejected.append(
                    {"model_id": binding.worker_model_id, "reason": "unavailable_or_disabled"}
                )
                continue
            if (
                not worker.synthetic
                or fingerprint(worker.model_dump()) != binding.descriptor_sha256
            ):
                rejected.append(
                    {"model_id": worker.id, "reason": "descriptor_or_evidence_mismatch"}
                )
                continue
            candidate = plan(
                profile,
                worker_budget,
                (worker,),
                policy,
                output_allowance=output_allowance,
                routing_priority=routing_priority,
                latency_estimates_ms=latency_estimates_ms,
            )
            if candidate is None:
                rejected.append({"model_id": worker.id, "reason": "budget_or_context_infeasible"})
                continue
            feasible.append((binding, candidate))
        reason = (
            "unsupported_selector_routing_priority"
            if routing_priority not in {"balanced", "quality"}
            else "no_bound_feasible_worker"
            if not feasible
            else "selector_and_worker_slots_required"
            if budget.max_model_calls < 2
            else None
        )
        if reason:
            emit("selector_rejected", {"schema": SCHEMA, "reason": reason, "rejected": rejected})
            if policy.initial_selector_fallback == "rule":
                fallback = plan(
                    profile,
                    budget,
                    models,
                    policy,
                    output_allowance=output_allowance,
                    routing_priority=routing_priority,
                    latency_estimates_ms=latency_estimates_ms,
                )
                emit(
                    "selector_rule_fallback",
                    {"reason": reason, "model_id": fallback.model_id if fallback else None},
                )
                return SelectorOutcome(fallback, "explicit_rule_fallback")
            return SelectorOutcome(None, reason)
        # The existing durable model reservation API requires a positive envelope.
        # Reserve one conservative token, settle zero: classifier features are not LLM tokens.
        action_id = str(uuid4())
        control = Plan(
            model_id="local-initial-selector",
            tier="local",
            estimated_input_tokens=0,
            max_output_tokens=0,
            reserved_tokens=1,
            reserved_micro_usd=0,
            reason="nongenerative_initial_selector",
            estimate_status="zero_token_classifier_one_token_envelope",
        )
        if not ledger.reserve(action_id, control):
            return SelectorOutcome(None, "selector_reservation_rejected")
        emit(
            "selector_reserved",
            {
                "action_id": action_id,
                "schema": SCHEMA,
                "artifact_sha256": self.artifact_sha256,
                "bindings_sha256": self.bindings_sha256,
                "reserved_tokens": 1,
                "nongenerative": True,
                "evidence_scope": "synthetic_contract",
            },
        )
        descriptor = ModelDescriptor(
            id=control.model_id,
            provider="local",
            tier="local",
            context_limit=DIMENSION,
            output_limit=0,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="local-selector-no-api-charge-excludes-hardware",
            synthetic=True,
        )
        try:
            scores = self._predictor.predict(
                request, [binding.source_action for binding, _ in feasible]
            )
            if len(scores) != len(feasible) or any(
                type(s) not in (int, float) or not math.isfinite(s) or not 0 <= s <= 1
                for s in scores
            ):
                raise ValueError("Invalid selector scores")
        except BaseException as exc:
            ledger.settle(action_id, None, descriptor)
            emit(
                "selector_failed",
                {
                    "action_id": action_id,
                    "error_type": type(exc).__name__,
                    "usage_status": "unknown",
                },
            )
            if not isinstance(exc, Exception):
                raise
            return SelectorOutcome(None, "selector_failed_usage_unknown", True)
        ledger.settle(action_id, Usage(input_tokens=0, output_tokens=0), descriptor)
        emit(
            "selector_settled",
            {
                "action_id": action_id,
                "usage_status": "known",
                "input_tokens": 0,
                "output_tokens": 0,
            },
        )
        ranked = sorted(
            zip(scores, feasible),
            key=lambda item: (-item[0], item[1][1].reserved_micro_usd, item[1][1].model_id),
        )
        selected = ranked[0][1][1].model_copy(
            update={
                "reason": "historical_selector_feasible_initial_rank",
                "selection_basis": SCHEMA,
                "quality_hat": None,
                "quality_lower": None,
                "quality_upper": None,
            }
        )
        emit(
            "selector_chosen",
            {
                "schema": SCHEMA,
                "model_id": selected.model_id,
                "historical_score": ranked[0][0],
                "score_scope": "historical_model_only_not_runtime_quality_bound",
                "feature_scope": "original_request_only",
                "feasible_models": [p.model_id for _, p in feasible],
                "rejected": rejected,
            },
        )
        return SelectorOutcome(selected, "learned_initial_choice")

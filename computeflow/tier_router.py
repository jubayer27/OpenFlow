"""CF-088: pinned, offline-only tier advisory with reserved ensemble inference."""

from __future__ import annotations

import math
import re
import time
from pathlib import Path
from uuid import uuid4

from computeflow.contracts import ModelDescriptor, Plan, Usage
from computeflow.research.tier_study import DIMENSION, canonical, features, file_hash, input_only


class FrozenTierRouter:
    """No source-tier-to-live-worker mapping is inferred by this artifact loader."""

    def __init__(self, root: Path, *, selection_sha256: str):
        import json

        import numpy as np

        if root.is_symlink() or not re.fullmatch("[a-f0-9]{64}", selection_sha256):
            raise ValueError("Invalid artifact location or external pin")
        selected = root / "selection.json"
        if selected.is_symlink() or file_hash(selected) != selection_sha256:
            raise ValueError("Selection identity mismatch")
        config = json.loads(selected.read_text())
        expected = {
            "schema",
            "architecture",
            "classes",
            "class_names",
            "feature_dimension",
            "feature_source_sha256",
            "runtime_source_sha256",
            "weights",
            "selection_role",
            "context_policy",
            "scores_calibrated",
            "live_activation_supported",
            "calibration_metrics",
            "calibration_diagnostics",
            "readiness",
        }
        if set(config) != expected or config["schema"] != "balanced-tier-ensemble-v1":
            raise ValueError("Unsupported artifact schema")
        if (
            config["classes"] != [0, 1, 2, 3]
            or config["feature_dimension"] != DIMENSION
            or config["class_names"] != {"0": "low", "1": "mid", "2": "mid_high", "3": "high"}
            or config["scores_calibrated"] is not False
            or config["live_activation_supported"] is not False
            or config["readiness"]["deployment_ready"] is not False
        ):
            raise ValueError("Unsupported action, calibration or deployment claim")
        encoder = Path(__file__).parent / "research/tier_study.py"
        if (
            file_hash(encoder) != config["feature_source_sha256"]
            or file_hash(Path(__file__)) != config["runtime_source_sha256"]
        ):
            raise ValueError("Runtime/feature source pin mismatch")
        if config["architecture"] not in {"logistic", "mlp"} or len(config["weights"]) != 5:
            raise ValueError("Unsupported ensemble")
        if [w["seed"] for w in config["weights"]] != [42, 43, 44, 45, 46]:
            raise ValueError("Missing or duplicate ensemble seed")
        self.weights = []
        seen = set()
        for item in config["weights"]:
            name = item["file"]
            if (
                not isinstance(name, str)
                or Path(name).name != name
                or not name.endswith(".npz")
                or name in seen
            ):
                raise ValueError("Unsafe or duplicate numeric path")
            seen.add(name)
            path = root / name
            if (
                path.is_symlink()
                or path.stat().st_size > 3_000_000
                or file_hash(path) != item["sha256"]
            ):
                raise ValueError("Numeric artifact hash/size mismatch")
            shapes = (
                {"coefficients": (DIMENSION, 4), "intercept": (4,)}
                if config["architecture"] == "logistic"
                else {
                    "coefficients": (DIMENSION, 64),
                    "intercept": (64,),
                    "output_coefficients": (64, 4),
                    "output_intercept": (4,),
                }
            )
            with np.load(path, allow_pickle=False) as numeric:
                if set(numeric.files) != set(shapes):
                    raise ValueError("Numeric key mismatch")
                arrays = {key: numeric[key].copy() for key in numeric.files}
            for key, array in arrays.items():
                if (
                    array.shape != shapes[key]
                    or array.dtype != np.float32
                    or not np.isfinite(array).all()
                ):
                    raise ValueError("Numeric shape/type/finiteness mismatch")
                array.flags.writeable = False
            self.weights.append(arrays)
        self.config = config
        self.artifact_sha256 = selection_sha256

    def predict(self, packet, ledger, *, mode="offline", emit=lambda kind, payload: None):
        """Five model calls; no raw packet in emitted metadata. Live is rejected."""
        if mode != "offline":
            raise ValueError("Live tier routing blocked: worker transfer and readiness unvalidated")
        if not isinstance(packet, dict) or set(packet) != {"messages"}:
            raise ValueError("Only router-visible messages are accepted")
        packet = input_only(packet)
        if len(canonical(packet).encode()) > 1_000_000:
            raise ValueError("Input exceeds supported envelope; no silent truncation")
        snapshot = ledger.snapshot()
        if snapshot.usage_status != "known" or snapshot.violations:
            raise ValueError("Prior usage is unreconciled")
        if ledger.remaining_budget().max_model_calls < 5:
            raise ValueError("Five ensemble model-call slots are required")
        import numpy as np

        deadline = (
            None
            if ledger.budget.max_latency_ms is None
            else time.monotonic() + ledger.budget.max_latency_ms / 1000
        )
        vector = np.zeros(DIMENSION, dtype=np.float32)
        for index, value in features(packet).items():
            vector[index] = value
        descriptor = ModelDescriptor(
            id="local-balanced-tier-router",
            provider="local",
            tier="local",
            context_limit=DIMENSION,
            output_limit=0,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="local-classifier-no-provider-charge-excludes-hardware",
            synthetic=False,
        )
        result = []
        for index, weights in enumerate(self.weights):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Tier inference deadline exceeded before next member")
            action = str(uuid4())
            plan = Plan(
                model_id=descriptor.id,
                tier="local",
                estimated_input_tokens=0,
                max_output_tokens=0,
                reserved_tokens=0,
                reserved_micro_usd=0,
                reason="nongenerative_tier_ensemble_member",
            )
            if not ledger.reserve(action, plan):
                raise RuntimeError("Ensemble reservation rejected")
            try:
                emit(
                    "tier_reserved",
                    {"action_id": action, "member": index, "artifact_sha256": self.artifact_sha256},
                )
                hidden = vector @ weights["coefficients"] + weights["intercept"]
                logits = (
                    np.maximum(hidden, 0) @ weights["output_coefficients"]
                    + weights["output_intercept"]
                    if "output_coefficients" in weights
                    else hidden
                )
                exp = np.exp(logits.astype(np.float64) - logits.max())
                scores = exp / exp.sum()
                if not np.isfinite(scores).all() or not math.isclose(float(scores.sum()), 1.0):
                    raise ValueError("Invalid class scores")
            except BaseException:
                ledger.settle(action, None, descriptor)
                raise
            ledger.settle(action, Usage(input_tokens=0, output_tokens=0), descriptor)
            emit(
                "tier_settled", {"action_id": action, "usage_status": "known", "provider_tokens": 0}
            )
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Tier inference deadline exceeded after known local scoring")
            result.append(scores)
        scores = np.mean(result, axis=0)
        return {
            "advisory_tier": int(scores.argmax()),
            "class_scores": scores.tolist(),
            "scores_calibrated": False,
            "deployment_ready": False,
            "runtime_action": None,
            "artifact_sha256": self.artifact_sha256,
        }

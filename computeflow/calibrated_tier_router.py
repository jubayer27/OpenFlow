"""CF-132 Calibrated Local-Worker Tier Router v2 (`calibrated-tier-router-v2`).

Preserves frozen `computeflow/tier_router.py` (CF-088) untouched while providing a
zero-dependency pure-Python, versioned, temperature-calibrated, 5-seed class-balanced
tier router fitted on measured local-worker outcomes (`qwen3.5:0.8b` -> small,
`qwen3.5:2b` -> medium, `qwen3.5:4b` -> large, plus `unsolved`).

Design invariants:
  - Router features depend STRICTLY on visible prompt text (zero hidden labels,
    zero benchmark tags, zero post-hoc outcomes).
  - Weights are loaded strictly from SHA-256-pinned JSON float matrices (zero pickle,
    zero external ML runtime dependencies).
  - Temperature scaling T* is fitted strictly on the disjoint `CALIBRATION` split.
  - Every prediction reserves an accounting slot on the provided `DurableBudgetLedger`
    (zero generative tokens / zero paid cost) before executing ensemble inference.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from computeflow.contracts import ModelDescriptor, Plan, Usage

TIER_NAMES: tuple[str, ...] = ("small", "medium", "large", "unsolved")
TIER_TO_WORKER: dict[str, str] = {
    "small": "qwen3.5:0.8b",
    "medium": "qwen3.5:2b",
    "large": "qwen3.5:4b",
    "unsolved": "qwen3.5:4b",
}
DEFAULT_SPECIALIST_MODEL = "qwen3.5:9b"

UnsolvedPolicy = Literal["fallback_large", "abstain", "escalate_specialist"]
RecommendedAction = Literal["dispatch_worker", "abstain", "escalate_specialist"]

HASH_DIM = 256
STRUCT_DIM = 16
FEATURE_DIM = HASH_DIM + STRUCT_DIM


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_tier_features(prompt: str) -> list[float]:
    """Deterministic router-visible feature vector (HASH_DIM hashed tokens + STRUCT_DIM structural cues)."""
    vec = [0.0] * FEATURE_DIM
    text = prompt or ""
    lower = text.lower()
    tokens = re.findall(r"[a-z0-9_]+", lower)

    # Signed hashed unigrams & bigrams (feature hashing, deterministic blake2b)
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "little")
        idx = h % HASH_DIM
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign
    for i in range(len(tokens) - 1):
        bg = f"{tokens[i]}__{tokens[i + 1]}"
        h = int.from_bytes(hashlib.blake2b(bg.encode("utf-8"), digest_size=8).digest(), "little")
        idx = h % HASH_DIM
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += 0.5 * sign

    norm = math.sqrt(sum(v * v for v in vec[:HASH_DIM]))
    if norm > 1e-8:
        inv = 1.0 / norm
        for i in range(HASH_DIM):
            vec[i] *= inv

    # 16 router-visible structural complexity cues (normalized to ~[0, 1])
    n_chars = len(text)
    n_words = max(1, len(tokens))
    n_lines = text.count("\n") + 1
    n_digits = sum(ch.isdigit() for ch in text)
    n_nums = len(re.findall(r"\b\d+(?:\.\d+)?\b", text))
    has_code = float(
        any(w in lower for w in ("def ", "python", "function", "return", "algorithm", "list", "array", "matrix"))
    )
    has_json = float(any(w in lower for w in ("json", "schema", "keys", "object", "extract")))
    has_math = float(
        any(w in lower for w in ("compute", "sum", "total", "discount", "percent", "equation", "ratio", "solve"))
    )
    has_edge = float(
        any(w in lower for w in ("edge", "constraint", "strict", "unique", "sorted", "nested", "derived", "valid", "longest", "second"))
    )
    n_steps = float(
        sum(
            1
            for kw in (
                "then",
                "after",
                "discount",
                "tax",
                "net",
                "derived",
                "and also",
                "constraint",
                "must",
                "if ",
                "empty",
                "ties",
                "duplicate",
            )
            if kw in lower
        )
    )
    n_braces = text.count("{") + text.count("}") + text.count("[") + text.count("]")
    n_ops = sum(text.count(op) for op in ("+", "-", "*", "/", "%", "=", "<", ">"))
    avg_word_len = sum(len(t) for t in tokens) / n_words if tokens else 0.0
    n_commas_colons = text.count(",") + text.count(":") + text.count(";")
    has_multi_constraint = float(n_nums >= 4 or n_steps >= 2)
    has_complex_code = float(has_code > 0 and (has_edge > 0 or n_chars > 220))

    struct = [
        min(1.0, n_chars / 600.0),
        min(1.0, n_words / 100.0),
        min(1.0, n_lines / 12.0),
        min(1.0, n_digits / 30.0),
        min(1.0, n_nums / 10.0),
        has_code,
        has_json,
        has_math,
        has_edge,
        min(1.0, n_steps / 5.0),
        min(1.0, n_braces / 10.0),
        min(1.0, n_ops / 10.0),
        min(1.0, avg_word_len / 10.0),
        min(1.0, n_commas_colons / 15.0),
        has_multi_constraint,
        has_complex_code,
    ]
    vec[HASH_DIM:] = struct
    return vec


def softmax_row(logits: list[float], temperature: float = 1.0) -> list[float]:
    t = max(0.05, float(temperature))
    scaled = [v / t for v in logits]
    m = max(scaled)
    exps = [math.exp(v - m) for v in scaled]
    s = sum(exps)
    return [e / s for e in exps]


def compute_multiclass_ece(probs: list[list[float]], labels: list[int], n_bins: int = 10) -> float:
    """Standard top-label Expected Calibration Error (ECE) over probability bins."""
    n = len(labels)
    if n == 0:
        return 0.0
    confs = [max(p) for p in probs]
    preds = [max(range(len(p)), key=lambda i: p[i]) for p in probs]
    correct = [1.0 if pr == lb else 0.0 for pr, lb in zip(preds, labels, strict=True)]
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        idxs = [
            i
            for i, c in enumerate(confs)
            if ((c > lo and c <= hi) if b > 0 else (c >= lo and c <= hi))
        ]
        if idxs:
            acc_b = sum(correct[i] for i in idxs) / len(idxs)
            conf_b = sum(confs[i] for i in idxs) / len(idxs)
            ece += (len(idxs) / n) * abs(acc_b - conf_b)
    return round(ece, 6)


def compute_multiclass_brier(probs: list[list[float]], labels: list[int], n_classes: int = 4) -> float:
    n = len(labels)
    if n == 0:
        return 0.0
    total = 0.0
    for p, lb in zip(probs, labels, strict=True):
        total += sum((p[c] - (1.0 if c == lb else 0.0)) ** 2 for c in range(n_classes))
    return round(total / n, 6)


def compute_nll(probs: list[list[float]], labels: list[int]) -> float:
    n = len(labels)
    if n == 0:
        return 0.0
    total = 0.0
    for p, lb in zip(probs, labels, strict=True):
        total += -math.log(max(1e-7, min(1.0, p[lb])))
    return round(total / n, 6)


def _validate_matrix(raw: Any, rows: int, cols: int, name: str) -> tuple[tuple[float, ...], ...]:
    if not isinstance(raw, list) or len(raw) != rows:
        raise ValueError(f"Invalid matrix {name} row count")
    out: list[tuple[float, ...]] = []
    for row in raw:
        if not isinstance(row, list) or len(row) != cols:
            raise ValueError(f"Invalid matrix {name} col count")
        vals = tuple(float(v) for v in row)
        if not all(math.isfinite(v) for v in vals):
            raise ValueError(f"Non-finite value in {name}")
        out.append(vals)
    return tuple(out)


def _validate_vector(raw: Any, size: int, name: str) -> tuple[float, ...]:
    if not isinstance(raw, list) or len(raw) != size:
        raise ValueError(f"Invalid vector {name} length")
    vals = tuple(float(v) for v in raw)
    if not all(math.isfinite(v) for v in vals):
        raise ValueError(f"Non-finite value in {name}")
    return vals


@dataclass(frozen=True)
class TierPrediction:
    predicted_tier_idx: int
    predicted_tier: str
    recommended_worker_model: str
    calibrated_probabilities: dict[str, float]
    confidence: float
    temperature: float
    deployment_ready: bool
    artifact_sha256: str
    recommended_action: RecommendedAction = "dispatch_worker"
    abstained: bool = False
    unsolved_policy: UnsolvedPolicy = "fallback_large"


class CalibratedTierRouterV2:
    """SHA-256-pinned, temperature-calibrated 5-seed ensemble tier router with 6D ledger reservation."""

    def __init__(self, artifact_dir: Path, *, selection_sha256: str) -> None:
        if artifact_dir.is_symlink() or not re.fullmatch(r"[a-f0-9]{64}", selection_sha256):
            raise ValueError("Invalid artifact_dir or selection_sha256 pin")
        sel_path = artifact_dir / "selection.json"
        if sel_path.is_symlink() or sha256_file(sel_path) != selection_sha256:
            raise ValueError("selection.json SHA-256 pin mismatch")
        config = json.loads(sel_path.read_text(encoding="utf-8"))
        if config.get("schema") != "calibrated-tier-router-v2":
            raise ValueError(f"Unsupported schema: {config.get('schema')!r}")
        if config.get("feature_dimension") != FEATURE_DIM:
            raise ValueError("Feature dimension mismatch")
        if list(config.get("class_names") or []) != list(TIER_NAMES):
            raise ValueError("Class name mismatch")
        arch = str(config.get("architecture") or "")
        if arch not in ("logistic", "mlp"):
            raise ValueError(f"Unsupported architecture: {arch!r}")

        weights: list[dict[str, Any]] = []
        n_cls = len(TIER_NAMES)
        for item in config["weights"]:
            fname = str(item["file"])
            if Path(fname).name != fname or not fname.endswith(".json"):
                raise ValueError(f"Unsafe weight filename: {fname!r}")
            wpath = artifact_dir / fname
            if wpath.is_symlink() or sha256_file(wpath) != item["sha256"]:
                raise ValueError(f"Weight hash mismatch for {fname}")
            raw_w = json.loads(wpath.read_text(encoding="utf-8"))
            if arch == "logistic":
                weights.append(
                    {
                        "W": _validate_matrix(raw_w.get("W"), FEATURE_DIM, n_cls, "W"),
                        "b": _validate_vector(raw_w.get("b"), n_cls, "b"),
                    }
                )
            else:
                b1 = raw_w.get("b1")
                if not isinstance(b1, list) or not b1:
                    raise ValueError("Invalid MLP b1")
                hdim = len(b1)
                weights.append(
                    {
                        "W1": _validate_matrix(raw_w.get("W1"), FEATURE_DIM, hdim, "W1"),
                        "b1": _validate_vector(b1, hdim, "b1"),
                        "W2": _validate_matrix(raw_w.get("W2"), hdim, n_cls, "W2"),
                        "b2": _validate_vector(raw_w.get("b2"), n_cls, "b2"),
                    }
                )

        self.config = config
        self.architecture = arch
        self.temperature = float(config["temperature"])
        self.weights = weights
        self.artifact_sha256 = selection_sha256
        self.deployment_ready = bool((config.get("readiness") or {}).get("deployment_ready", False))
        self.worker_map: dict[str, str] = dict(config.get("tier_to_worker") or TIER_TO_WORKER)
        self.specialist_model: str = str(config.get("specialist_worker_model") or DEFAULT_SPECIALIST_MODEL)

    def _forward_logits(self, x: list[float]) -> list[float]:
        """Mean logits across the ensemble for feature vector x."""
        n_cls = len(TIER_NAMES)
        logits_sum = [0.0] * n_cls
        nz = [(i, v) for i, v in enumerate(x) if v != 0.0]
        for w in self.weights:
            if self.architecture == "logistic":
                mat = w["W"]
                bias = w["b"]
                acc = list(bias)
                for i, xi in nz:
                    row = mat[i]
                    for c in range(n_cls):
                        acc[c] += xi * row[c]
                for c in range(n_cls):
                    logits_sum[c] += acc[c]
            else:
                w1, b1, w2, b2 = w["W1"], w["b1"], w["W2"], w["b2"]
                hdim = len(b1)
                h = list(b1)
                for i, xi in nz:
                    row = w1[i]
                    for j in range(hdim):
                        h[j] += xi * row[j]
                h_act = [max(0.0, v) for v in h]
                acc = list(b2)
                for j, hj in enumerate(h_act):
                    if hj > 0.0:
                        row2 = w2[j]
                        for c in range(n_cls):
                            acc[c] += hj * row2[c]
                for c in range(n_cls):
                    logits_sum[c] += acc[c]
        inv_m = 1.0 / max(1, len(self.weights))
        return [v * inv_m for v in logits_sum]

    def predict(
        self,
        prompt: str,
        *,
        ledger: Any | None = None,
        action_id: str | None = None,
        unsolved_policy: UnsolvedPolicy = "fallback_large",
        specialist_model: str | None = None,
    ) -> TierPrediction:
        """Predict calibrated worker tier; reserves 1 non-generative classifier slot when ledger is provided."""
        if unsolved_policy not in ("fallback_large", "abstain", "escalate_specialist"):
            raise ValueError(f"Unsupported unsolved_policy: {unsolved_policy!r}")
        if ledger is not None:
            aid = action_id or f"tier-v2-{uuid4().hex[:12]}"
            desc = ModelDescriptor(
                id="local:calibrated-tier-router-v2",
                provider="local-classifier",
                tier="small",
                context_limit=32768,
                output_limit=1,
                input_micro_usd_per_1k=0,
                output_micro_usd_per_1k=0,
                price_snapshot_id=f"tier-router-v2:{self.artifact_sha256[:12]}",
                synthetic=True,
            )
            plan = Plan(
                model_id=desc.id,
                tier="small",
                max_output_tokens=1,
                estimated_input_tokens=1,
                reserved_tokens=1,
                reserved_micro_usd=0,
                reason="calibrated_tier_router_v2_predict",
            )
            if not ledger.reserve(aid, plan):
                raise RuntimeError("Ledger rejected calibrated_tier_router_v2 admission")
            try:
                x = extract_tier_features(prompt)
                logits = self._forward_logits(x)
                probs = softmax_row(logits, self.temperature)
            except BaseException:
                ledger.settle(aid, None, desc)
                raise
            ledger.settle(aid, Usage(input_tokens=1, output_tokens=0, reported_cost_micro_usd=0), desc)
        else:
            x = extract_tier_features(prompt)
            logits = self._forward_logits(x)
            probs = softmax_row(logits, self.temperature)

        idx = max(range(len(probs)), key=lambda i: probs[i])
        tier = TIER_NAMES[idx]
        prob_map = {TIER_NAMES[i]: round(float(probs[i]), 6) for i in range(len(TIER_NAMES))}
        recommended_action: RecommendedAction = "dispatch_worker"
        abstained = False
        if tier == "unsolved":
            if unsolved_policy == "abstain":
                recommended_action = "abstain"
                abstained = True
                worker_model = "abstain"
            elif unsolved_policy == "escalate_specialist":
                recommended_action = "escalate_specialist"
                worker_model = specialist_model or self.specialist_model
            else:
                worker_model = self.worker_map.get("unsolved", TIER_TO_WORKER["unsolved"])
        else:
            worker_model = self.worker_map.get(tier, TIER_TO_WORKER[tier])

        return TierPrediction(
            predicted_tier_idx=idx,
            predicted_tier=tier,
            recommended_worker_model=worker_model,
            calibrated_probabilities=prob_map,
            confidence=round(float(probs[idx]), 6),
            temperature=self.temperature,
            deployment_ready=self.deployment_ready,
            artifact_sha256=self.artifact_sha256,
            recommended_action=recommended_action,
            abstained=abstained,
            unsolved_policy=unsolved_policy,
        )


DEFAULT_R2_ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "experiments/models/calibrated-tier-router-v2-r2"
DEFAULT_R2_SELECTION_SHA256 = "51238249adb38a50fa217f0087ba5607923c508c6d1b8a3e8b555d1e16aa35da"


def load_default_calibrated_tier_router() -> CalibratedTierRouterV2:
    """Load the SHA-256-pinned CF-134 r2 CalibratedTierRouterV2 artifact (fail-closed on tamper/missing)."""
    return CalibratedTierRouterV2(DEFAULT_R2_ARTIFACT_DIR, selection_sha256=DEFAULT_R2_SELECTION_SHA256)

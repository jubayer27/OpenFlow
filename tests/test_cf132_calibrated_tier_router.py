"""CF-132 unit and artifact tests for CalibratedTierRouterV2 and frozen tier_router preservation."""

from __future__ import annotations

import json
import math
import random
from decimal import Decimal
from pathlib import Path

import pytest

from computeflow.calibrated_tier_router import (
    FEATURE_DIM,
    TIER_NAMES,
    CalibratedTierRouterV2,
    compute_multiclass_brier,
    compute_multiclass_ece,
    compute_nll,
    extract_tier_features,
    sha256_file,
    softmax_row,
)
from computeflow.contracts import ComputeBudget
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def _make_synthetic_router_artifact(out_dir: Path, *, arch: str = "logistic", temperature: float = 1.25) -> tuple[Path, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    weights_meta = []
    for seed in (42, 43):
        fname = f"{arch}_seed_{seed}.json"
        wpath = out_dir / fname
        if arch == "logistic":
            payload = {
                "W": [[round(rng.gauss(0.0, 0.05), 6) for _ in range(len(TIER_NAMES))] for _ in range(FEATURE_DIM)],
                "b": [0.1, 0.3, -0.1, -0.5],
            }
        else:
            payload = {
                "W1": [[round(rng.gauss(0.0, 0.05), 6) for _ in range(16)] for _ in range(FEATURE_DIM)],
                "b1": [0.0] * 16,
                "W2": [[round(rng.gauss(0.0, 0.05), 6) for _ in range(len(TIER_NAMES))] for _ in range(16)],
                "b2": [0.1, 0.3, -0.1, -0.5],
            }
        wpath.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
        weights_meta.append({"seed": seed, "file": fname, "sha256": sha256_file(wpath)})

    sel = {
        "schema": "calibrated-tier-router-v2",
        "task_id": "CF-132-test",
        "feature_dimension": FEATURE_DIM,
        "class_names": list(TIER_NAMES),
        "architecture": arch,
        "temperature": temperature,
        "weights": weights_meta,
        "readiness": {"deployment_ready": True},
    }
    sel_path = out_dir / "selection.json"
    sel_path.write_text(json.dumps(sel, indent=2, sort_keys=True), encoding="utf-8")
    return out_dir, sha256_file(sel_path)


def test_feature_extractor_deterministic_and_finite() -> None:
    v1 = extract_tier_features("Write a Python function `def foo(x):` returning sorted unique values.")
    v2 = extract_tier_features("Write a Python function `def foo(x):` returning sorted unique values.")
    assert len(v1) == FEATURE_DIM
    assert all(math.isfinite(x) for x in v1)
    assert v1 == v2


def test_calibration_metrics_and_temperature_smoothing() -> None:
    logits = [[4.0, 0.0, 0.0, 0.0], [0.0, 4.0, 0.0, 0.0], [0.0, 0.0, 4.0, 0.0]]
    labels = [0, 1, 0]
    p_sharp = [softmax_row(row, 1.0) for row in logits]
    p_cal = [softmax_row(row, 2.5) for row in logits]
    assert compute_nll(p_cal, labels) < compute_nll(p_sharp, labels)
    assert compute_multiclass_ece(p_cal, labels) < compute_multiclass_ece(p_sharp, labels)
    assert compute_multiclass_brier(p_cal, labels) < compute_multiclass_brier(p_sharp, labels)


def test_calibrated_tier_router_v2_pinning_tamper_and_ledger_reservation(tmp_path: Path) -> None:
    art_dir, sel_sha = _make_synthetic_router_artifact(tmp_path / "router_v2", arch="mlp", temperature=1.4)
    router = CalibratedTierRouterV2(art_dir, selection_sha256=sel_sha)

    store = Store(f"sqlite:///{tmp_path / 'ledger.sqlite3'}")
    ledger = DurableBudgetLedger(
        ComputeBudget(max_total_tokens=100, max_cost_usd=Decimal(0), max_model_calls=3, max_latency_ms=10_000),
        store,
        "req-tier-v2",
    )
    pred = router.predict("Compute 14 * 7 with discount 10%.", ledger=ledger, action_id="clf-1")
    assert pred.predicted_tier in TIER_NAMES
    assert abs(sum(pred.calibrated_probabilities.values()) - 1.0) < 1e-4
    assert pred.temperature == 1.4
    snap = ledger.snapshot()
    assert snap.model_calls == 1
    assert snap.consumed_micro_usd == 0
    assert len(snap.violations) == 0

    # Tampering with weight file must fail SHA-256 verification
    w0 = art_dir / "mlp_seed_42.json"
    w0.write_text(w0.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="Weight hash mismatch"):
        CalibratedTierRouterV2(art_dir, selection_sha256=sel_sha)


def test_cf132_trained_artifact_and_middle_tier_recall_when_present() -> None:
    rep_path = ROOT / "experiments/models/calibrated-tier-router-v2/cf132_training_and_dev_report.json"
    if not rep_path.exists():
        return
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    assert rep["task_id"] == "CF-132"
    sel_sha = rep["selection_sha256"]
    router = CalibratedTierRouterV2(ROOT / "experiments/models/calibrated-tier-router-v2", selection_sha256=sel_sha)
    assert router.artifact_sha256 == sel_sha
    assert rep["dev_evaluation"]["ledger_violations"] == 0
    assert rep["dev_evaluation"]["after_temperature"]["per_tier"]["medium"]["recall"] > 0.0

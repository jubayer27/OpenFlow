"""Verification and unit tests for CF-175 R1 repaired CRN + EOHT late-usage study."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from computeflow.research.late_usage_sim_r1 import (
    ARMS,
    ConditionR1,
    SimConfigR1,
    run_r1,
)

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "docs/research-review/CF175_OBSERVATIONAL_HOLD_LATE_USAGE_R1_PROTOCOL.json"
REPORT = ROOT / "docs/research-review/CF175_OBSERVATIONAL_HOLD_LATE_USAGE_R1.json"


def test_cf175_r1_frozen_protocol_and_report_integrity() -> None:
    proto = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    claimed_proto = proto.pop("protocol_sha256")
    proto_body = json.dumps(proto, indent=2, sort_keys=True) + "\n"
    assert hashlib.sha256(proto_body.encode("utf-8")).hexdigest() == claimed_proto

    for rel_path, expected_sha in proto["source_sha256"].items():
        actual_sha = hashlib.sha256((ROOT / rel_path).read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Source drift in {rel_path}"

    rep = json.loads(REPORT.read_text(encoding="utf-8"))
    claimed_rep = rep.pop("report_sha256")
    rep_body = json.dumps(rep, indent=2, sort_keys=True) + "\n"
    assert hashlib.sha256(rep_body.encode("utf-8")).hexdigest() == claimed_rep
    assert rep["protocol_sha256"] == claimed_proto
    assert rep["paid_api_spend_usd"] == 0

    cells = rep["cells"]
    assert len(cells) == 2 * 4 * len(ARMS)

    for regime in ("loose", "tight"):
        for cond_obj in proto["config"]["conditions"]:
            cname = cond_obj["name"]
            inst = cells[f"{regime}/{cname}/instant_usage"]
            gh = cells[f"{regime}/{cname}/global_halt"]
            hl = cells[f"{regime}/{cname}/halt_lease"]
            bc = cells[f"{regime}/{cname}/budgeted_continuation"]
            eoht = cells[f"{regime}/{cname}/observational_continuation"]

            # Strict CRN monotonicity: no safe hold policy can beat the instant-usage oracle.
            assert gh["success_rate"] <= inst["success_rate"]
            assert hl["success_rate"] <= inst["success_rate"]
            assert bc["success_rate"] <= inst["success_rate"]
            assert eoht["success_rate"] <= inst["success_rate"]
            assert gh["pass_hat_k"]["8"] <= inst["pass_hat_k"]["8"]
            assert eoht["pass_hat_k"]["8"] <= inst["pass_hat_k"]["8"]

            # EOHT dominates or ties Static-Hold Budgeted Continuation everywhere.
            assert eoht["success_rate"] >= bc["success_rate"]
            assert eoht["pass_hat_k"]["8"] >= bc["pass_hat_k"]["8"]
            assert eoht["mean_elapsed_s"] <= bc["mean_elapsed_s"]

            # Zero over-cap violations and zero late-reconcile exceedances across all controlled arms.
            for safe_cell in (inst, gh, hl, bc, eoht):
                assert safe_cell["over_cap_rate"] == 0.0
                assert safe_cell["late_reconcile_violations"] == 0


def test_cf175_r1_small_smoke_run() -> None:
    cfg = SimConfigR1(
        tasks=3,
        trials=2,
        steps=6,
        conditions=(ConditionR1("p20_d120-240", 0.20, 120.0, 240.0, 0.10),),
    )
    out = run_r1(cfg)
    eoht = out["cells"]["tight/p20_d120-240/observational_continuation"]
    bc = out["cells"]["tight/p20_d120-240/budgeted_continuation"]
    assert eoht["over_cap_rate"] == 0.0
    assert eoht["late_reconcile_violations"] == 0
    assert eoht["success_rate"] >= bc["success_rate"]

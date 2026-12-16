"""CF-165: late-usage study harness behaviour and frozen report integrity."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from computeflow.research.late_usage_sim import Condition, SimConfig, pass_hat_k, run

ROOT = Path(__file__).resolve().parents[1]


def test_pass_hat_k_is_the_unbiased_estimator():
    assert pass_hat_k(8, 8, 8) == 1.0
    assert pass_hat_k(7, 8, 8) == 0.0
    assert pass_hat_k(4, 8, 1) == 0.5
    assert abs(pass_hat_k(4, 8, 2) - 6 / 28) < 1e-12


def test_small_run_orders_the_arms_as_the_design_predicts():
    cfg = SimConfig(
        tasks=4,
        trials=2,
        regimes=("tight",),
        conditions=(Condition("p25_d1-60", 0.25, 1, 60),),
    )
    cells = run(cfg)["cells"]
    naive = cells["tight/p25_d1-60/naive_zero"]
    assert naive["idle_hold_fraction"] == 0.0
    for arm in ("instant_usage", "global_halt", "budgeted_continuation", "halt_lease"):
        assert cells[f"tight/p25_d1-60/{arm}"]["over_cap_rate"] == 0.0
    assert cells["tight/p25_d1-60/instant_usage"]["false_denial_rate"] == 0.0
    assert cells["tight/p25_d1-60/global_halt"]["idle_hold_fraction"] > 0.0


def test_frozen_report_matches_its_protocol_and_hashes():
    proto = json.loads(
        (ROOT / "docs/research-review/CF165_LATE_USAGE_R0_PROTOCOL.json").read_text()
    )
    claimed = proto.pop("protocol_sha256")
    body = json.dumps(proto, indent=2, sort_keys=True) + "\n"
    assert hashlib.sha256(body.encode()).hexdigest() == claimed
    report = json.loads((ROOT / "docs/research-review/CF165_LATE_USAGE_R0.json").read_text())
    rep_sha = report.pop("report_sha256")
    body = json.dumps(report, indent=2, sort_keys=True) + "\n"
    assert hashlib.sha256(body.encode()).hexdigest() == rep_sha
    assert report["protocol_sha256"] == claimed
    assert report["model_calls"] == 0
    assert len(report["cells"]) == 40
    controlled = ("instant_usage", "global_halt", "budgeted_continuation", "halt_lease")
    assert all(
        v["over_cap_rate"] == 0.0
        for k, v in report["cells"].items()
        if k.rsplit("/", 1)[1] in controlled
    )

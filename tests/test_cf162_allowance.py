"""CF-162: nested month/day allowance envelopes and the graceful-completion reserve."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from computeflow.allowance import Allowance, paced_day_cap, usable
from computeflow.contracts import ChatCompletionRequest
from computeflow.storage import Store

DAY1 = date(2026, 12, 1)  # 31 days left in December
USD = 1_000_000


def _allowance(tmp_path: Path, monthly_usd: float = 3.1, **kw) -> Allowance:
    allowance = Allowance(Store(f"sqlite:///{tmp_path / 'a.db'}"))
    allowance.configure(monthly_cap_micro_usd=round(monthly_usd * USD), **kw)
    return allowance


def _identity_holds(snap: dict) -> None:
    for level in ("month", "day"):
        assert snap[level]["identity_exact"], snap[level]
        assert not snap[level]["over_cap"], snap[level]


def test_pacing_and_wrap_up_arithmetic() -> None:
    # $3.10 over 31 days at pacing 3 -> a day may use $0.30.
    assert paced_day_cap(3_100_000, 0, DAY1, 3_000) == 300_000
    # Never more than the month's headroom.
    assert paced_day_cap(1_000, 900, date(2026, 12, 31), 3_000) == 100
    assert usable(300_000, 100_000, wrap_up=False) == 270_000
    assert usable(300_000, 100_000, wrap_up=True) == 300_000


def test_unconfigured_allowance_admits_without_reserving(tmp_path: Path) -> None:
    allowance = Allowance(Store(f"sqlite:///{tmp_path / 'a.db'}"))
    decision = allowance.reserve("t0", 5 * USD, today=DAY1)
    assert decision.admitted and decision.reserved_micro_usd == 0
    assert allowance.snapshot(today=DAY1)["configured"] is False


def test_day_pacing_then_wrap_up_reserve_then_month_exhaustion(tmp_path: Path) -> None:
    allowance = _allowance(tmp_path)  # day cap $0.30, normal turns may use $0.27
    assert allowance.reserve("t1", 200_000, today=DAY1).admitted
    allowance.settle("t1", 150_000)  # surplus of $0.05 reclaimed at both levels

    assert allowance.reserve("t2", 120_000, today=DAY1).admitted  # 150k + 120k = 270k fits
    allowance.settle("t2", 120_000)

    reserved = allowance.reserve("t3", 20_000, today=DAY1)  # would enter the wrap-up slice
    assert not reserved.admitted and reserved.kind == "wrap_up_reserved"
    assert allowance.reserve("t3w", 20_000, wrap_up=True, today=DAY1).admitted
    allowance.settle("t3w", 20_000)

    paced = allowance.reserve("t4", 100_000, wrap_up=True, today=DAY1)
    assert not paced.admitted and paced.kind == "pacing"
    assert paced.blocking_scope == "day:2026-12-01"
    _identity_holds(allowance.snapshot(today=DAY1))

    # The next day gets a share of what the month has left.
    day2 = date(2026, 12, 2)
    assert allowance.reserve("t5", 100_000, today=day2).admitted
    snap = allowance.snapshot(today=day2)
    assert snap["day"]["cap_micro_usd"] == paced_day_cap(3_100_000, 290_000, day2, 3_000)
    assert snap["month"]["spent_micro_usd"] == 290_000
    _identity_holds(snap)

    big = allowance.reserve("t6", 4 * USD, wrap_up=True, today=day2)
    assert not big.admitted and big.kind == "exhausted"


def test_unknown_usage_is_held_at_every_level_until_reconciled(tmp_path: Path) -> None:
    allowance = _allowance(tmp_path, pacing=1.0, wrap_up_fraction=0.0)  # day cap $0.10
    assert allowance.reserve("u1", 80_000, today=DAY1).admitted
    assert allowance.settle("u1", None) == "uncertain"
    snap = allowance.snapshot(today=DAY1)
    assert snap["month"]["uncertain_micro_usd"] == 80_000
    assert snap["day"]["held_micro_usd"] == 80_000
    _identity_holds(snap)

    held = allowance.reserve("u2", 50_000, today=DAY1)
    assert not held.admitted and held.kind == "hold"

    allowance.reconcile("u1", 10_000)
    assert allowance.reserve("u2b", 50_000, today=DAY1).admitted
    snap = allowance.snapshot(today=DAY1)
    assert snap["day"]["spent_micro_usd"] == 10_000
    _identity_holds(snap)


def test_restart_keeps_in_flight_turns_held_and_release_returns_unsent(tmp_path: Path) -> None:
    allowance = _allowance(tmp_path)
    assert allowance.reserve("r1", 50_000, today=DAY1).admitted
    assert allowance.reserve("r2", 50_000, today=DAY1).admitted
    assert allowance.release_unsent("r2")
    assert Allowance(allowance.store).mark_interrupted() == 1
    assert [a["action_id"] for a in allowance.uncertain_actions()] == ["r1"]
    with pytest.raises(ValueError):
        allowance.reserve("r1", 1, today=DAY1)  # an action is reserved at most once
    _identity_holds(allowance.snapshot(today=DAY1))


def test_denial_leaves_no_hold_at_any_level(tmp_path: Path) -> None:
    allowance = _allowance(tmp_path)
    denied = allowance.reserve("big", 400_000, wrap_up=True, today=DAY1)  # month ok, day not
    assert not denied.admitted
    snap = allowance.snapshot(today=DAY1)
    assert snap["month"]["held_micro_usd"] == 0
    assert snap["day"]["held_micro_usd"] == 0


def _chat(cost: str, wrap_up: bool | None = None) -> ChatCompletionRequest:
    options = {"mode": "live", "max_cost_usd": cost, "provider_scope": "cloud_and_local"}
    if wrap_up is not None:
        options["wrap_up"] = wrap_up
    return ChatCompletionRequest(
        messages=[{"role": "user", "content": "summarise my notes"}], computeflow=options
    )


def test_chat_turns_reserve_settle_and_deny_with_402(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime

    from computeflow import api
    from computeflow.allowance import days_left_in_month

    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    api.get_store.cache_clear()
    allowance = api.get_allowance()
    assert api.reserve_chat_allowance(_chat("0.05")) is None  # nothing configured yet

    days_left = days_left_in_month(datetime.now().astimezone().date())
    monthly_cap = Decimal("0.10") * days_left
    expected_month_micro = int(monthly_cap * USD)

    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        configured = client.put(
            "/v1/allowance",
            json={"monthly_cap_usd": f"{monthly_cap:.2f}", "pacing": 1, "wrap_up_fraction": 0},
        )
        assert configured.status_code == 200
        assert configured.json()["month"]["cap_micro_usd"] == expected_month_micro

    outcomes = iter(
        [
            {"model_calls": 1, "usage_status": "known", "consumed_micro_usd": 12_000},
            {"model_calls": 1, "usage_status": "unknown", "consumed_micro_usd": None},
        ]
    )

    def fake_submit(request, **kwargs):
        async def run():
            return SimpleNamespace(budget=next(outcomes))

        return "req", asyncio.get_event_loop().create_task(run())

    monkeypatch.setattr(api, "submit", fake_submit)

    async def turn(cost: str):
        action = api.reserve_chat_allowance(_chat(cost))
        _, task = api.submit_with_allowance(action, None)
        await task
        await asyncio.sleep(0)  # let the done-callback settle
        return action

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(turn("0.05"))
        unknown = loop.run_until_complete(turn("0.05"))
    finally:
        loop.close()
        asyncio.set_event_loop(None)

    today = allowance.snapshot()
    assert today["month"]["spent_micro_usd"] == 12_000
    assert today["month"]["uncertain_micro_usd"] == 50_000

    with pytest.raises(HTTPException) as err:
        api.reserve_chat_allowance(_chat(str(Decimal("0.09"))))
    assert err.value.status_code == 402
    assert err.value.headers == {"x-should-retry": "false"}
    assert err.value.detail["denial_kind"] in {"hold", "pacing"}

    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        meter = client.get("/v1/allowance").json()
        assert [t["action_id"] for t in meter["uncertain_turns"]] == [unknown]
        settled = client.post(
            "/v1/allowance/reconcile", json={"action_id": unknown, "settle_at_reservation": True}
        )
        assert settled.status_code == 200
        assert settled.json()["month"]["spent_micro_usd"] == 62_000
        assert settled.json()["uncertain_turns"] == []
    api.get_store.cache_clear()


def test_simulator_envelopes_never_exceed_the_month_and_keep_identity() -> None:
    from computeflow.research.allowance_sim import SimConfig, make_trace, run

    assert make_trace(SimConfig(), 7)[0].turns == make_trace(SimConfig(), 7)[0].turns  # seeded
    arms = run(SimConfig(), range(2))["arms"]
    for name in ("B_month_only", "C_month_day_paced", "D_paced_plus_wrap_up"):
        assert arms[name]["months_over_cap"] == 0
        assert arms[name]["identity_failures"] == 0
    assert arms["A_turn_caps_only"]["answered_session_rate"] == 1.0


def test_eoht_allowance_tightening_preserves_identity_and_api_endpoint(
    tmp_path: Path, monkeypatch
) -> None:
    from computeflow import api

    allowance = _allowance(tmp_path, pacing=1.0, wrap_up_fraction=0.0)  # day cap $0.10
    assert allowance.reserve("eoht-1", 80_000, today=DAY1).admitted
    assert allowance.settle("eoht-1", None) == "uncertain"

    # A $0.06 turn is blocked while full $0.08 pre-dispatch hold is active.
    blocked = allowance.reserve("eoht-2", 60_000, today=DAY1)
    assert not blocked.admitted and blocked.kind == "hold"

    with pytest.raises(ValueError):
        allowance.tighten_uncertain_hold("eoht-1", 90_000)
    with pytest.raises(ValueError):
        allowance.tighten_uncertain_hold("eoht-1", -1)

    # Stage-2 EOHT tightens uncertain hold from $0.08 down to certified $0.025.
    assert allowance.tighten_uncertain_hold("eoht-1", 25_000) == "uncertain"
    snap_mid = allowance.snapshot(today=DAY1)
    assert snap_mid["day"]["uncertain_micro_usd"] == 25_000
    assert snap_mid["day"]["held_micro_usd"] == 25_000
    _identity_holds(snap_mid)

    # Now the $0.06 turn fits cleanly without exceeding the $0.10 day cap!
    admitted = allowance.reserve("eoht-2", 60_000, today=DAY1)
    assert admitted.admitted
    allowance.settle("eoht-2", 40_000)

    # Stage-3 late reconciliation settles eoht-1 at $0.018 <= $0.025.
    allowance.reconcile("eoht-1", 18_000)
    snap_end = allowance.snapshot(today=DAY1)
    assert snap_end["day"]["spent_micro_usd"] == 58_000
    assert snap_end["day"]["uncertain_micro_usd"] == 0
    _identity_holds(snap_end)

    # Verify FastAPI POST /v1/allowance/tighten endpoint.
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'tighten_api.db'}")
    api.get_store.cache_clear()
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        assert client.put("/v1/allowance", json={"monthly_cap_usd": "3.10", "pacing": 1}).status_code == 200
        al = api.get_allowance()
        assert al.reserve("api-hold-1", 70_000).admitted
        al.settle("api-hold-1", None)
        bad = client.post(
            "/v1/allowance/tighten",
            json={"action_id": "api-hold-1", "bounded_cost_usd": "0.09"},
        )
        assert bad.status_code == 409
        ok = client.post(
            "/v1/allowance/tighten",
            json={"action_id": "api-hold-1", "bounded_cost_usd": "0.02"},
        )
        assert ok.status_code == 200
        assert ok.json()["month"]["uncertain_micro_usd"] == 20_000
    api.get_store.cache_clear()


def test_per_message_model_choice_escalates_on_low_confidence(tmp_path: Path, monkeypatch) -> None:
    from computeflow import api
    from computeflow.contracts import Usage
    from computeflow.provider import ProviderObservation
    from tests.test_connections import connection_config

    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'esc_chat.db'}")
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    for getter in (api.get_store, api.get_service, api.get_experiments):
        getter.cache_clear()

    cfg = connection_config("ollama")
    cfg["models"] = [
        {
            **cfg["models"][0],
            "alias": "qwen-small",
            "provider_model_id": "qwen3.5:0.8b",
            "tier": "small",
            "input_micro_usd_per_1k": 0,
            "output_micro_usd_per_1k": 0,
            "cache_write_micro_usd_per_1k": None,
            "output_limit": 2048,
        },
        {
            **cfg["models"][0],
            "alias": "qwen-large",
            "provider_model_id": "qwen3.5:4b",
            "tier": "large",
            "input_micro_usd_per_1k": 0,
            "output_micro_usd_per_1k": 0,
            "cache_write_micro_usd_per_1k": None,
            "output_limit": 2048,
        },
    ]
    called_models: list[str] = []

    async def fake_generate(_store, model, *_args, **_kwargs):
        called_models.append(model.provider_model_id or model.id)
        if len(called_models) == 1:
            # Low-confidence / arithmetic-mismatch Stage-1 answer triggers Step-2 tier escalation
            return ProviderObservation(
                "Step 1: 48 + 36 = 99.\nFinal Answer: 8",
                Usage(input_tokens=40, output_tokens=20),
                "stop",
            )
        return ProviderObservation(
            "Step 1: 48 + 36 = 84.\nFinal Answer: 7",
            Usage(input_tokens=60, output_tokens=24),
            "stop",
        )

    monkeypatch.setattr("computeflow.live_provider.generate", fake_generate)

    with TestClient(api.app, base_url="http://127.0.0.1:8000") as client:
        prov = client.post("/v1/providers", json=cfg)
        assert prov.status_code == 201, prov.text
        models = client.get("/v1/models").json()["models"]
        small_id = next(m["id"] for m in models if m.get("provider_model_id") == "qwen3.5:0.8b")
        conv = client.post("/v1/conversations").json()
        resp = client.post(
            f"/v1/conversations/{conv['id']}/turns",
            json={
                "turn_id": "turn-esc-0001",
                "revision": 0,
                "content": "A bakery bakes 48 and 36 loaves in 12-loaf boxes. How many boxes?",
                "model": small_id,
                "max_tokens": 256,
                "computeflow": {
                    "mode": "live",
                    "provider_scope": "local",
                    "max_cost_usd": "0",
                    "routing_priority": "cost",
                    "escalate_on_low_confidence": True,
                },
            },
        )
        assert resp.status_code == 200, resp.text
        turn_res = resp.json()["turns"][0]["result"]
        assert turn_res["status"] == "completed"
        assert called_models[0] == "qwen3.5:0.8b"
        assert "qwen3.5:4b" in called_models
        assert turn_res["budget"]["model_calls"] == 2

    for getter in (api.get_store, api.get_service, api.get_experiments):
        getter.cache_clear()


def test_cf162_r1_frozen_protocol_and_eoht_receipt() -> None:
    import hashlib
    import json

    root = Path(__file__).resolve().parents[1]
    proto_path = root / "docs/research-review/CF162_ALLOWANCE_SIM_R1_PROTOCOL.json"
    rep_path = root / "docs/research-review/CF162_ALLOWANCE_SIM_R1.json"
    proto = json.loads(proto_path.read_text(encoding="utf-8"))
    p_sha = proto.pop("protocol_sha256")
    assert (
        hashlib.sha256((json.dumps(proto, indent=2, sort_keys=True) + "\n").encode()).hexdigest()
        == p_sha
    )
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    r_sha = rep.pop("report_sha256")
    assert (
        hashlib.sha256((json.dumps(rep, indent=2, sort_keys=True) + "\n").encode()).hexdigest()
        == r_sha
    )
    assert rep["protocol_sha256"] == p_sha
    assert rep["paid_api_calls"] == 0
    arms = rep["arms"]
    for safe_arm in (
        "B_month_only_static",
        "C_paced_static",
        "D_paced_wrap_static",
        "F_paced_wrap_eoht",
    ):
        assert arms[safe_arm]["months_over_cap"] == 0
        assert arms[safe_arm]["identity_failures"] == 0
    assert (
        arms["F_paced_wrap_eoht"]["answered_session_rate"]
        > arms["D_paced_wrap_static"]["answered_session_rate"]
    )

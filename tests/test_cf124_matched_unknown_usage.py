"""Offline engineering tests for CF-124 matched shared-budget policies & fault proxy.

Verifies every item of CF124_MATCHED_UNKNOWN_USAGE_PROTOCOL.md Validation Step 1 & 3:
1. Production `live_provider.generate` under `interrupted_body` and `missing_usage`
   produces `usage=None`, retains the full reservation as `uncertain`, and keeps
   trusted upstream usage isolated in `ControlledFaultTransport`.
2. Both orderings of sibling completion vs. fault (sibling finishes first vs.
   fault settles while sibling is still in-flight), with durable SQLite reload.
3. Pre-reserved but unsent action recorded separately from transport start and
   released cleanly without dispatch when global halt triggers first.
4. All-known control equivalence between `global_halt` and `budgeted_continuation`.
5. Tight-headroom atomic rejection and hard stop on `actual_usage_exceeded_reservation`.
6. Separate late reconciliation releasing excess headroom or flagging actual overage.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from computeflow import live_provider
from computeflow.agent_workflow import ArtifactMemory
from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.research.transport_fault_proxy import ControlledFaultTransport, FaultMode
from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger
from computeflow.storage import Store


def _make_model(model_id: str = "qwen3.5:2b", tier: str = "medium") -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        provider="cf124-proxy",
        provider_model_id=model_id,
        tier=tier,
        context_limit=8192,
        output_limit=2048,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="cf124-fixture-zero",
        synthetic=False,
    )


def _patch_adapter(monkeypatch: pytest.MonkeyPatch, transport: ControlledFaultTransport) -> None:
    monkeypatch.setattr(
        live_provider,
        "load_connection",
        lambda *_args, **_kwargs: (
            {"kind": "compatible", "base_url": "https://cf124-fixture.invalid/v1"},
            "fixture-key",
        ),
    )
    monkeypatch.setattr(
        live_provider,
        "make_client",
        lambda: httpx.AsyncClient(transport=transport),
    )


def test_production_adapter_interrupted_body_and_missing_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise production `live_provider.generate` on both fault modes."""

    async def scenario() -> None:
        store = Store(f"sqlite:///{tmp_path / 'adapter.sqlite3'}")
        model = _make_model("qwen3.5:0.8b", "small")

        async def upstream(payload: dict[str, Any]) -> dict[str, Any]:
            return {
                "model": payload["model"],
                "content": "Step 1: 4 * 25 = 100.\n#### 100",
                "prompt_tokens": 35,
                "completion_tokens": 18,
                "total_tokens": 53,
                "finish_reason": "stop",
            }

        modes: list[FaultMode] = ["interrupted_body", "missing_usage"]

        def classifier(_payload: dict[str, Any], seq: int) -> tuple[str, FaultMode]:
            return (f"call_{seq}", modes[seq - 1])

        proxy = ControlledFaultTransport(upstream=upstream, classifier=classifier)
        _patch_adapter(monkeypatch, proxy)

        # Call 1: interrupted_body loses content and returns usage=None
        obs1 = await live_provider.generate(store, model, "Compute 4 * 25", 128)
        assert obs1.answer is None
        assert obs1.usage is None
        assert obs1.error == "provider_response_or_transport_error"

        # Call 2: missing_usage returns valid text with usage=None
        obs2 = await live_provider.generate(store, model, "Compute 4 * 25", 128)
        assert obs2.answer is not None and "#### 100" in obs2.answer
        assert obs2.usage is None
        assert obs2.error is None

        # Proxy independently captured exact upstream usage for both calls
        assert len(proxy.upstream_records) == 2
        assert all(r.total_tokens == 53 for r in proxy.upstream_records)
        assert [r.fault_mode for r in proxy.upstream_records] == ["interrupted_body", "missing_usage"]

    asyncio.run(scenario())


@pytest.mark.parametrize("ordering", ["sibling_before_fault", "fault_before_sibling"])
def test_both_sibling_fault_orderings_and_durable_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ordering: str
) -> None:
    """Verify both concurrent orderings, invariant checks, and durable SQLite reload."""

    async def scenario() -> None:
        db_url = f"sqlite:///{tmp_path / f'{ordering}.sqlite3'}"
        store = Store(db_url)
        mem_dir = tmp_path / f"mem_{ordering}"
        mem = ArtifactMemory(mem_dir)
        model_b = _make_model("qwen3.5:0.8b", "small")
        model_c = _make_model("qwen3.5:2b", "medium")
        model_spec = _make_model("qwen3.5:4b", "large")

        gate = asyncio.Event()

        async def upstream(payload: dict[str, Any]) -> dict[str, Any]:
            prompt = payload["messages"][0]["content"]
            if "BRANCH_C" in prompt:
                return {
                    "model": payload["model"],
                    "content": '{"client_id":"ALPHA-1","priority":"HIGH","region":"APAC"}',
                    "prompt_tokens": 40,
                    "completion_tokens": 20,
                    "total_tokens": 60,
                    "finish_reason": "stop",
                }
            return {
                "model": payload["model"],
                "content": "1. 2 * 50 = 100\n#### 100",
                "prompt_tokens": 45,
                "completion_tokens": 25,
                "total_tokens": 70,
                "finish_reason": "stop",
            }

        def classifier(payload: dict[str, Any], _seq: int) -> tuple[str, FaultMode]:
            prompt = payload["messages"][0]["content"]
            if "BRANCH_B_ATTEMPT_1" in prompt:
                return ("B1", "interrupted_body")
            if "BRANCH_B_RETRY" in prompt:
                return ("B2", "clean")
            return ("C1", "clean")

        async def before_response(tag: str, _mode: FaultMode, _up: dict[str, Any]) -> None:
            if (ordering == "sibling_before_fault" and tag == "B1") or (
                ordering == "fault_before_sibling" and tag == "C1"
            ):
                await asyncio.wait_for(gate.wait(), timeout=2.0)

        for arm in ("global_halt", "budgeted_continuation"):
            gate.clear()
            proxy = ControlledFaultTransport(
                upstream=upstream,
                classifier=classifier,
                before_response=before_response,
            )
            _patch_adapter(monkeypatch, proxy)

            req_id = f"{ordering}-{arm}"
            store.create(req_id, "hash", {"policy": arm})
            ledger = ResearchWorkflowLedger(
                ComputeBudget(
                    max_cost_usd=Decimal(0),
                    max_total_tokens=900,
                    max_model_calls=6,
                    max_verification_calls=6,
                    max_latency_ms=60000,
                ),
                store,
                req_id,
                policy=arm,
            )
            p_b1 = Plan(
                model_id=model_b.id,
                tier="small",
                estimated_input_tokens=60,
                max_output_tokens=190,
                reserved_tokens=250,
                reserved_micro_usd=0,
                reason="b1",
            )
            p_c1 = Plan(
                model_id=model_c.id,
                tier="medium",
                estimated_input_tokens=60,
                max_output_tokens=96,
                reserved_tokens=156,
                reserved_micro_usd=0,
                reason="c1",
            )
            assert ledger.reserve(f"{req_id}:B1", p_b1)
            assert ledger.reserve(f"{req_id}:C1", p_c1)

            async def run_b1(led=ledger, rid=req_id) -> None:
                obs = await live_provider.generate(store, model_b, "BRANCH_B_ATTEMPT_1", 190)
                led.settle(f"{rid}:B1", obs.usage, model_b)
                if ordering == "fault_before_sibling":
                    gate.set()

            sibling_id = None

            async def run_c1(led=ledger, rid=req_id) -> None:
                nonlocal sibling_id
                obs = await live_provider.generate(store, model_c, "BRANCH_C", 96)
                led.settle(f"{rid}:C1", obs.usage, model_c)
                sibling_id = mem.put(f"{rid}:C1", 1, "verified_sibling", {"text": obs.answer})
                if ordering == "sibling_before_fault":
                    gate.set()

            await asyncio.gather(run_b1(), run_c1())

            # Reload sibling from a fresh ArtifactMemory handle on disk (SHA-256 verified)
            assert sibling_id is not None
            reloaded = ArtifactMemory(mem_dir).get(sibling_id)
            assert "ALPHA-1" in reloaded["content"]["text"]

            # Both arms retain B1's full 250-token reservation + C1's settled 60 tokens = 310
            snap = ledger.snapshot()
            assert snap.usage_status == "unknown"
            assert snap.consumed_tokens is None
            assert snap.reserved_tokens == 310

            # Try admitting a safe retry B2 (300 tokens -> 310 + 300 = 610 <= 900)
            p_b2 = Plan(
                model_id=model_spec.id,
                tier="large",
                estimated_input_tokens=60,
                max_output_tokens=240,
                reserved_tokens=300,
                reserved_micro_usd=0,
                reason="b2_retry",
            )
            admitted_b2 = ledger.reserve(f"{req_id}:B2", p_b2)
            if arm == "global_halt":
                assert admitted_b2 is False
                assert len(proxy.upstream_records) == 2
            else:
                assert admitted_b2 is True
                obs_b2 = await live_provider.generate(store, model_spec, "BRANCH_B_RETRY", 240)
                ledger.settle(f"{req_id}:B2", obs_b2.usage, model_spec)
                assert len(proxy.upstream_records) == 3
                # Held = 250 (uncertain B1) + 60 (C1) + 70 (B2) = 380; still unknown!
                snap2 = ledger.snapshot()
                assert snap2.usage_status == "unknown"
                assert snap2.consumed_tokens is None
                assert snap2.reserved_tokens == 380

            # Every single commit point satisfied the held-commitment invariant
            assert ledger.invariant_checks
            assert all(c.held_within_budget and c.accounting_identity_exact for c in ledger.invariant_checks)

    asyncio.run(scenario())


def test_prereserved_unsent_action_and_all_known_control_and_overage_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify pre-reserved unsent release, all-known equivalence, tight rejection, & late reconcile."""

    async def scenario() -> None:
        store = Store(f"sqlite:///{tmp_path / 'control.sqlite3'}")
        m_fast = _make_model("qwen3.5:0.8b", "small")
        m_mid = _make_model("qwen3.5:2b", "medium")

        # 1. Pre-reserved but unsent action: admission recorded separately from transport start
        store.create("unsent-req", "h1", {})
        ledger_u = ResearchWorkflowLedger(
            ComputeBudget(
                max_cost_usd=Decimal(0),
                max_total_tokens=600,
                max_model_calls=4,
                max_verification_calls=4,
                max_latency_ms=60000,
            ),
            store,
            "unsent-req",
            policy="global_halt",
        )
        p1 = Plan(
            model_id=m_fast.id,
            tier="small",
            estimated_input_tokens=50,
            max_output_tokens=150,
            reserved_tokens=200,
            reserved_micro_usd=0,
            reason="b1",
        )
        p2 = Plan(
            model_id=m_mid.id,
            tier="medium",
            estimated_input_tokens=50,
            max_output_tokens=100,
            reserved_tokens=150,
            reserved_micro_usd=0,
            reason="c1",
        )
        assert ledger_u.reserve("unsent-req:B1", p1)
        assert ledger_u.reserve("unsent-req:C1", p2)
        # B1 settles unknown BEFORE C1 starts transport
        ledger_u.settle("unsent-req:B1", None, m_fast)
        assert ledger_u.can_admit_next_action() is False
        # Dispatch guard prevents C1 from entering transport and releases its unsent reservation
        assert ledger_u.release_unsent("unsent-req:C1") is True
        assert ledger_u.snapshot().reserved_tokens == 200  # Only uncertain B1 remains held
        assert ledger_u.reservation_breakdown()["counts_by_state"]["released_unsent"] == 1

        # 2. All-known control: identical dispatch & accounting across both arms
        snapshots = {}
        for arm in ("global_halt", "budgeted_continuation"):
            rid = f"known-{arm}"
            store.create(rid, "h2", {})
            led = ResearchWorkflowLedger(
                ComputeBudget(
                    max_cost_usd=Decimal(0),
                    max_total_tokens=600,
                    max_model_calls=4,
                    max_verification_calls=4,
                    max_latency_ms=60000,
                ),
                store,
                rid,
                policy=arm,
            )
            assert led.reserve(f"{rid}:a1", p1)
            led.settle(f"{rid}:a1", Usage(input_tokens=40, output_tokens=30, reported_cost_micro_usd=0), m_fast)
            assert led.reserve(f"{rid}:a2", p2)
            led.settle(f"{rid}:a2", Usage(input_tokens=30, output_tokens=25, reported_cost_micro_usd=0), m_mid)
            snapshots[arm] = led.snapshot()
        assert snapshots["global_halt"] == snapshots["budgeted_continuation"]

        # 3. Budgeted continuation: rejects insufficient headroom, stops on overage, supports late reconciliation
        store.create("bc-tight", "h3", {})
        led_bc = ResearchWorkflowLedger(
            ComputeBudget(
                max_cost_usd=Decimal(0),
                max_total_tokens=400,
                max_model_calls=4,
                max_verification_calls=4,
                max_latency_ms=60000,
            ),
            store,
            "bc-tight",
            policy="budgeted_continuation",
        )
        assert led_bc.reserve("bc-tight:B1", p1)  # 200 held
        led_bc.settle("bc-tight:B1", None, m_fast)  # 200 uncertain
        # Retry needing 250 tokens exceeds remaining 200 -> MUST reject
        p_big = Plan(
            model_id=m_mid.id,
            tier="medium",
            estimated_input_tokens=50,
            max_output_tokens=200,
            reserved_tokens=250,
            reserved_micro_usd=0,
            reason="too_big",
        )
        assert led_bc.reserve("bc-tight:B2_too_big", p_big) is False
        # Late reconciliation with actual 90 tokens releases 110 tokens & restores usage_status=known
        rec = led_bc.reconcile_uncertain(
            "bc-tight:B1",
            Usage(input_tokens=40, output_tokens=50, reported_cost_micro_usd=0),
            m_fast,
        )
        assert rec["released_tokens"] == 110
        assert rec["usage_status_after"] == "known"
        assert led_bc.snapshot().consumed_tokens == 90
        assert led_bc.reserve("bc-tight:B2_after_reconcile", p_big) is True

        # Overage hard stop: actual_usage > reserved stops budgeted_continuation unconditionally
        led_bc.settle(
            "bc-tight:B2_after_reconcile",
            Usage(input_tokens=100, output_tokens=200, reported_cost_micro_usd=0),  # 300 > 250!
            m_mid,
        )
        assert led_bc.snapshot().usage_status == "actual_exceeded_reservation"
        assert led_bc.can_admit_next_action() is False
        assert led_bc.reserve("bc-tight:after_overage", p2) is False

    asyncio.run(scenario())


def test_parallel_audits_match_the_same_ledger_commit(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'parallel-audit.db'}")
    store.create("wave", "test")
    ledger = ResearchWorkflowLedger(ComputeBudget(max_model_calls=20), store, "wave")
    model = ModelDescriptor(
        id="fixture", provider="local", tier="small", context_limit=256, output_limit=16,
        input_micro_usd_per_1k=0, output_micro_usd_per_1k=0, price_snapshot_id="cf146",
        synthetic=True,
    )
    plan = Plan(
        model_id=model.id, tier="small", max_output_tokens=16, estimated_input_tokens=32,
        reserved_tokens=48, reserved_micro_usd=0, reason="parallel fixture",
    )

    def do_work(index):
        action = f"task-{index}"
        assert ledger.reserve(action, plan)
        ledger.settle(action, Usage(input_tokens=12 + index, output_tokens=3), model)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(do_work, range(20)))

    assert len(ledger.invariant_checks) == 40
    assert all(check.accounting_identity_exact for check in ledger.invariant_checks)
    assert ledger.snapshot().consumed_tokens == sum(15 + index for index in range(20))

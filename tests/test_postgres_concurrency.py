"""CF-006: Live PostgreSQL migration, 6D ledger concurrency, and CAS verification.

Skipped automatically when `COMPUTEFLOW_TEST_POSTGRES_URL` is unset so the default
offline pytest suite stays fast and self-contained; executed directly against a
real PostgreSQL server when `COMPUTEFLOW_TEST_POSTGRES_URL` is provided.
"""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text

from computeflow import conversations
from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.storage import Store

PG_URL = os.getenv("COMPUTEFLOW_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason="Set COMPUTEFLOW_TEST_POSTGRES_URL to run live PostgreSQL concurrency verification",
)


def _sample_model() -> ModelDescriptor:
    return ModelDescriptor(
        id="pg-test-model",
        provider="mock",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=200,
        price_snapshot_id="pg-v1",
    )


def _sample_plan() -> Plan:
    return Plan(
        model_id="pg-test-model",
        tier="small",
        max_output_tokens=100,
        estimated_input_tokens=100,
        reserved_tokens=200,
        reserved_micro_usd=50,
        reason="pg_concurrency_test",
    )


def test_postgres_alembic_upgrade_downgrade_and_6d_schema(monkeypatch):
    assert PG_URL is not None
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", PG_URL)
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_engine(PG_URL)
    tables = set(inspect(engine).get_table_names())
    assert {
        "requests",
        "budget_ledgers",
        "budget_reservations",
        "trace_events",
        "provider_connections",
        "chat_idempotency",
        "conversations",
    }.issubset(tables)
    cols = {c["name"] for c in inspect(engine).get_columns("budget_ledgers")}
    assert {"tool_calls", "held_latency_ms"}.issubset(cols)
    res_cols = {c["name"] for c in inspect(engine).get_columns("budget_reservations")}
    assert {"settled_tokens", "settled_micro_usd", "reserved_latency_ms"}.issubset(res_cols)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0007"
    engine.dispose()


def test_postgres_concurrent_6d_ledger_reservations_settlement_and_unknown_halt():
    assert PG_URL is not None
    store = Store(PG_URL)
    req_id = str(uuid4())
    store.create(req_id, hashlib.sha256(b"pg-prompt").hexdigest())
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.000250"),  # allows at most 5 * 50 micro-USD
        max_total_tokens=1000,  # allows at most 5 * 200 tokens
        max_model_calls=5,
        max_tool_calls=3,
        max_latency_ms=5000,
    )
    ledger = DurableBudgetLedger(budget, store, req_id)
    sample = _sample_plan()

    def attempt_reserve(idx: int) -> tuple[str, bool]:
        aid = str(uuid4())
        # Separate DurableBudgetLedger instance per thread simulates multi-worker contention
        worker_ledger = DurableBudgetLedger(budget, Store(PG_URL), req_id)
        ok = worker_ledger.reserve(aid, sample, estimated_latency_ms=900)
        return aid, ok

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(attempt_reserve, range(16)))

    admitted_ids = [aid for aid, ok in results if ok]
    assert len(admitted_ids) == 5
    snap = ledger.snapshot()
    assert snap.model_calls == 5
    assert snap.reserved_tokens == 1000
    assert snap.reserved_micro_usd == 250
    assert snap.violations == []

    # Concurrent duplicate settlement on the same action_id -> exactly 1 succeeds!
    target_aid = admitted_ids[0]
    model = _sample_model()

    def attempt_settle(_: int) -> bool:
        try:
            DurableBudgetLedger(budget, Store(PG_URL), req_id).settle(
                target_aid, Usage(input_tokens=80, output_tokens=60), model
            )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        settled_outcomes = list(pool.map(attempt_settle, range(8)))
    assert sum(settled_outcomes) == 1

    # Concurrent tool-call reservations capped at max_tool_calls=3
    with ThreadPoolExecutor(max_workers=10) as pool:
        tool_oks = list(
            pool.map(
                lambda _: DurableBudgetLedger(budget, Store(PG_URL), req_id).reserve_tool(1),
                range(10),
            )
        )
    assert sum(tool_oks) == 3

    # Unknown-usage settlement halts all future admissions fail-closed
    ledger.settle(admitted_ids[1], None, model)
    assert ledger.can_admit_next_action() is False
    assert ledger.snapshot().usage_status == "unknown"


def test_postgres_concurrent_trace_events_idempotency_and_conversation_cas():
    assert PG_URL is not None
    store = Store(PG_URL)
    req_id = str(uuid4())
    store.create(req_id, hashlib.sha256(b"pg-events").hexdigest())

    # 12 concurrent workers writing trace events to the same request_id
    def write_ev(i: int) -> None:
        Store(PG_URL).event(req_id, "worker_tick", {"worker": i})

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(write_ev, range(12)))
    evs = store.events(req_id)
    assert [e["sequence"] for e in evs] == list(range(1, 13))

    # Concurrent idempotency claims across separate Store instances -> exactly 1 wins
    key_hash = hashlib.sha256(f"pg-idem-{uuid4()}".encode()).hexdigest()
    payload_hash = hashlib.sha256(b"payload").hexdigest()
    with ThreadPoolExecutor(max_workers=12) as pool:
        claims = list(pool.map(lambda _: Store(PG_URL).claim_chat(key_hash, payload_hash)[0], range(12)))
    assert sum(claims) == 1

    # Concurrent conversation turn CAS at revision=0 -> exactly 1 succeeds, rest get 409
    conv = conversations.create(store)

    def append_turn(i: int) -> bool:
        try:
            conversations.prepare(
                Store(PG_URL),
                conv["id"],
                conversations.TurnInput(
                    turn_id=f"pgturn_{i:04d}_{uuid4().hex[:6]}",
                    revision=0,
                    content=f"Concurrent message {i}",
                ),
            )
            return True
        except HTTPException:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        appended = list(pool.map(append_turn, range(8)))
    assert sum(appended) == 1


def test_postgres_0006_monotonic_overage_latch_and_persistent_settlement():
    """CF-130: Verify Alembic 0006 persisted settled_tokens/micro_usd and monotonic overage latch on PostgreSQL."""
    assert PG_URL is not None
    from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger

    store = Store(PG_URL)
    req_id = str(uuid4())
    store.create(req_id, hashlib.sha256(b"pg-0006-latch").hexdigest())
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.005000"),
        max_total_tokens=1000,
        max_model_calls=6,
        max_tool_calls=4,
        max_latency_ms=10000,
    )
    model = _sample_model()
    sample = _sample_plan()

    # 1. Cross-process late reconciliation persists settled_tokens/settled_micro_usd durably (Alembic 0006)
    ledger_a = ResearchWorkflowLedger(budget, store, req_id, policy="budgeted_continuation")
    aid1, aid2 = str(uuid4()), str(uuid4())
    assert ledger_a.reserve(aid1, sample, estimated_latency_ms=500) is True
    assert ledger_a.reserve(aid2, sample, estimated_latency_ms=500) is True
    ledger_a.settle(aid1, Usage(input_tokens=60, output_tokens=40), model, actual_latency_ms=300)
    ledger_a.settle(aid2, None, model, actual_latency_ms=400)  # uncertain

    # Fresh Store + ResearchWorkflowLedger instance (simulating separate worker/process restart)
    ledger_b = ResearchWorkflowLedger(budget, Store(PG_URL), req_id, policy="budgeted_continuation")
    rec = ledger_b.reconcile_uncertain(aid2, Usage(input_tokens=70, output_tokens=50), model)
    assert rec["usage_status_after"] == "known"
    assert rec["held_tokens_after"] == 220  # 100 (aid1) + 120 (aid2)
    snap_after = ledger_b.snapshot()
    assert snap_after.consumed_tokens == 220
    assert snap_after.reserved_tokens == 220

    # 2. Monotonic actual_exceeded_reservation latch cannot be downgraded by subsequent unknown settlement
    aid3, aid4 = str(uuid4()), str(uuid4())
    assert ledger_b.reserve(aid3, sample, estimated_latency_ms=500) is True
    assert ledger_b.reserve(aid4, sample, estimated_latency_ms=500) is True
    # Overrun aid3 (> 200 reserved)
    ledger_b.settle(aid3, Usage(input_tokens=150, output_tokens=160), model)
    assert ledger_b.snapshot().usage_status == "actual_exceeded_reservation"
    # Settle concurrent aid4 as unknown -> MUST remain actual_exceeded_reservation!
    ledger_b.settle(aid4, None, model)
    snap_final = ledger_b.snapshot()
    assert snap_final.usage_status == "actual_exceeded_reservation"
    assert ledger_b.can_admit_next_action() is False
    # Fresh reservation MUST be rejected even under budgeted_continuation
    assert ledger_b.reserve(str(uuid4()), sample) is False


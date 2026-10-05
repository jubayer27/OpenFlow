"""Meaningful budget and persistent trace invariants for the mock runtime."""

import asyncio
from decimal import Decimal

import pytest
from pydantic import ValidationError

from computeflow.contracts import ComputeBudget, ExecuteRequest
from computeflow.controller import execute
from computeflow.ledger import BudgetLedger
from computeflow.planner import plan, profile
from computeflow.registry import MODELS
from computeflow.storage import Store


def test_rejects_negative_or_nonfinite_budget():
    for value in ("-0.01", "NaN", "Infinity"):
        with pytest.raises(ValidationError):
            ComputeBudget(max_cost_usd=Decimal(value))


def test_reservation_cannot_double_dispatch_or_exceed_cap():
    budget = ComputeBudget(max_model_calls=1, max_total_tokens=1000, max_cost_usd="0.001")
    selected = plan(profile("Summarize"), budget, MODELS)
    assert selected is not None
    ledger = BudgetLedger(budget)
    assert ledger.reserve("action-1", selected)
    assert not ledger.reserve("action-1", selected)
    assert not ledger.reserve("action-2", selected)
    assert ledger.snapshot().model_calls == 1


def test_end_to_end_trace_and_budget_stop(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'test.db'}")
    result = asyncio.run(execute(ExecuteRequest(prompt="Summarize this paragraph"), store))
    assert result.status == "completed"
    assert result.budget["model_calls"] == 1
    assert result.budget["consumed_tokens"] <= result.budget["reserved_tokens"]
    assert result.budget["consumed_micro_usd"] <= result.budget["reserved_micro_usd"]
    events = store.events(result.request_id)
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert all("Summarize this paragraph" not in str(event) for event in events)
    assert store.get(result.request_id)["result"]["answer"] == result.answer

    exhausted = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="Summarize this paragraph", constraints=ComputeBudget(max_model_calls=0)
            ),
            store,
        )
    )
    assert exhausted.status == "budget_exhausted"
    assert exhausted.budget["model_calls"] == 0


def test_unknown_usage_stays_unknown(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'test.db'}")
    result = asyncio.run(execute(ExecuteRequest(prompt="[mock:unknown-usage]"), store))
    assert result.budget["usage_status"] == "unknown"
    assert result.cost_micro_usd is None
    assert result.budget["reserved_micro_usd"] > 0


def test_format_failure_replans_with_accounted_verification(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'adaptive.db'}")
    result = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="Return JSON",
                expected_format="json",
                mock_scenario="format_failure",
                constraints=ComputeBudget(max_model_calls=3, max_verification_calls=2),
            ),
            store,
        )
    )
    assert result.status == "completed"
    assert [p.tier for p in result.plans] == ["small", "medium"]
    assert result.budget["model_calls"] == 2
    assert result.budget["verification_calls"] == 2
    assert result.evaluations[-1].correctness == "not_evaluated"
    assert any(e["event_type"] == "replanned" for e in store.events(result.request_id))


def test_zero_deadline_admits_no_calls_and_none_is_unbounded(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'deadline.db'}")
    result = asyncio.run(
        execute(ExecuteRequest(prompt="Hello", constraints=ComputeBudget(max_latency_ms=0)), store)
    )
    assert result.status == "deadline_exceeded"
    assert result.budget["model_calls"] == 0
    result = asyncio.run(
        execute(
            ExecuteRequest(prompt="Hello", constraints=ComputeBudget(max_latency_ms=None)), store
        )
    )
    assert result.status == "completed"


def test_cancel_inflight_preserves_unknown_reservation(tmp_path):
    async def run():
        store = Store(f"sqlite:///{tmp_path / 'cancel.db'}")
        task = asyncio.create_task(
            execute(ExecuteRequest(prompt="Hello", mock_scenario="delay"), store)
        )
        await asyncio.sleep(0.1)
        task.cancel()
        result = await task
        assert result.status == "cancelled"
        assert result.budget["usage_status"] == "unknown"
        assert result.budget["reserved_tokens"] > 0
        assert result.cost_micro_usd is None

    asyncio.run(run())


def test_concurrent_reservations_remain_within_one_call_cap():
    from concurrent.futures import ThreadPoolExecutor

    budget = ComputeBudget(max_model_calls=1)
    selected = plan(profile("Hello"), budget, MODELS)
    ledger = BudgetLedger(budget)
    with ThreadPoolExecutor(max_workers=8) as pool:
        admitted = list(pool.map(lambda n: ledger.reserve(f"action-{n}", selected), range(20)))
    assert sum(admitted) == 1


def test_truncation_adapts_tokens_without_changing_tier(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'tokens.db'}")
    result = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="Explain routing",
                mock_scenario="truncation",
                constraints=ComputeBudget(max_model_calls=4, max_total_tokens=4096),
            ),
            store,
        )
    )
    assert result.status == "completed"
    assert len(result.plans) == 3
    assert {p.tier for p in result.plans} == {"small"}
    assert [p.max_output_tokens for p in result.plans] == [128, 256, 512]
    assert result.budget["consumed_tokens"] <= 4096

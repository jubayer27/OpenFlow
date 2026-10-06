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


def test_routing_priorities_select_cost_tier_or_measured_latency():
    task = profile("Explain model routing")
    budget = ComputeBudget(max_cost_usd="0.01", max_total_tokens=4096)
    cost_plan = plan(task, budget, MODELS, routing_priority="cost")
    quality_plan = plan(task, budget, MODELS, routing_priority="quality")
    speed_plan = plan(
        task,
        budget,
        MODELS,
        routing_priority="speed",
        latency_estimates_ms={
            "mock-small": {"median_ms": 140, "observations": 3},
            "mock-medium": {"median_ms": 80, "observations": 3},
            "mock-large": {"median_ms": 35, "observations": 3},
        },
    )
    cold_start_speed = plan(task, budget, MODELS, routing_priority="speed")

    assert cost_plan is not None and cost_plan.model_id == "mock-small"
    assert cost_plan.selection_basis == "lowest_estimated_cost_among_feasible_models"
    assert quality_plan is not None and quality_plan.model_id == "mock-large"
    assert quality_plan.selection_basis == "highest_user_assigned_tier_proxy_not_evaluated"
    assert speed_plan is not None and speed_plan.model_id == "mock-large"
    assert speed_plan.selection_basis == "historical_observed_latency"
    assert cold_start_speed is not None and cold_start_speed.model_id == "mock-small"
    assert cold_start_speed.selection_basis == "estimated_cost_fallback_no_latency_history"


def test_speed_routing_uses_repeated_successful_local_latency(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'latency.db'}")
    for model_id, samples in {
        "mock-small": (130, 125, 140),
        "mock-medium": (90, 85, 95),
        "mock-large": (50, 48, 55),
    }.items():
        for sample in samples:
            request_id = f"{model_id}-{sample}"
            store.create(request_id, "0" * 64)
            store.event(
                request_id,
                "settled",
                {"model_id": model_id, "latency_ms": sample, "error": None},
            )
    request_id = "mock-large-failed"
    store.create(request_id, "0" * 64)
    store.event(
        request_id,
        "settled",
        {"model_id": "mock-large", "latency_ms": 1, "error": "provider_error"},
    )

    estimates = store.recent_model_latency_stats()
    assert estimates == {
        "mock-small": {"median_ms": 130.0, "observations": 3},
        "mock-medium": {"median_ms": 90.0, "observations": 3},
        "mock-large": {"median_ms": 50.0, "observations": 3},
    }
    selected = plan(
        profile("Explain model routing"),
        ComputeBudget(max_cost_usd="0.01", max_total_tokens=4096),
        MODELS,
        routing_priority="speed",
        latency_estimates_ms=estimates,
    )
    assert selected is not None and selected.model_id == "mock-large"
    assert selected.observed_latency_ms == 50
    assert selected.latency_observation_count == 3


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
    assert next(event for event in events if event["event_type"] == "settled")["payload"][
        "latency_ms"
    ] > 0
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

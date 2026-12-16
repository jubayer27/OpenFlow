"""CF-168: provider billing classes (prompt-cache reads and writes) in reservation and settlement."""

import pytest

from computeflow.connections import ConnectionModel
from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.live_provider import normalized_usage
from computeflow.planner import billed_cost, estimate_cost, max_input_rate, with_billed_cost
from computeflow.storage import Store

BASE = {
    "id": "luna",
    "provider": "openai",
    "tier": "small",
    "context_limit": 272_000,
    "output_limit": 400,
    "input_micro_usd_per_1k": 100,
    "output_micro_usd_per_1k": 500,
    "price_snapshot_id": "openai-2026-12-09",
}
FLAT = ModelDescriptor(**BASE)
CACHED = ModelDescriptor(**BASE, cached_input_micro_usd_per_1k=10, cache_write_micro_usd_per_1k=125)


def test_models_without_cache_classes_price_exactly_as_before():
    assert max_input_rate(FLAT) == 100
    assert estimate_cost(FLAT, 6000, 16) == 600 + 8
    assert (
        with_billed_cost(FLAT, Usage(input_tokens=6000, output_tokens=16)).reported_cost_micro_usd
        is None
    )


def test_reservation_uses_the_highest_input_class():
    assert max_input_rate(CACHED) == 125
    assert estimate_cost(CACHED, 6000, 16) == 750 + 8


def test_billed_cost_reproduces_the_cf139_reconciliation():
    # Day totals of the owner's OpenAI usage export for the 274 CF-166 calls.
    usage = Usage(
        input_tokens=250_301,
        output_tokens=11_024,
        cached_input_tokens=22_124,
        cache_write_tokens=129_377,
    )
    # 98,800 uncached x 0.10 + 22,124 x 0.01 + 129,377 x 0.125 + 11,024 x 0.50 per 1M
    # = $0.031785365; whole micro-dollars round up.
    assert billed_cost(CACHED, usage) == 31_786
    assert estimate_cost(FLAT, 250_301, 11_024) == 25_031 + 5_512  # the flat ledger rule


def test_normalized_usage_reads_openai_billing_classes():
    raw = {
        "prompt_tokens": 5360,
        "completion_tokens": 3,
        "total_tokens": 5363,
        "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 5357},
    }
    usage = normalized_usage(raw)
    assert (usage.cached_input_tokens, usage.cache_write_tokens) == (0, 5357)
    assert normalized_usage({**raw, "prompt_tokens_details": None}).cache_write_tokens is None
    bad = {**raw, "prompt_tokens_details": {"cached_tokens": 3000, "cache_write_tokens": 3000}}
    assert normalized_usage(bad) is None
    assert normalized_usage({**raw, "prompt_tokens_details": {"cached_tokens": -1}}) is None
    with pytest.raises(ValueError):
        Usage(input_tokens=10, output_tokens=0, cached_input_tokens=6, cache_write_tokens=6)


def _ledger(tmp_path, rid):
    store = Store(f"sqlite:///{tmp_path}/{rid}.db")
    store.create(rid, rid)
    return DurableBudgetLedger(
        ComputeBudget(max_cost_usd=1, max_total_tokens=100_000, max_model_calls=2), store, rid
    )


def _plan(model, input_tokens, output_tokens):
    return Plan(
        model_id=model.id,
        tier=model.tier,
        max_output_tokens=output_tokens,
        estimated_input_tokens=input_tokens,
        reserved_tokens=input_tokens + output_tokens,
        reserved_micro_usd=estimate_cost(model, input_tokens, output_tokens),
        reason="cf168 test",
    )


ALL_WRITE = Usage(
    input_tokens=6000, output_tokens=16, cached_input_tokens=0, cache_write_tokens=5997
)


def test_flat_reservation_is_exceeded_by_a_cache_write_bill(tmp_path):
    # Exact-token reservation at the uncached rate (CF-171's unsound rule): the billed
    # cost of an all-write call exceeds it and the ledger latches a violation.
    ledger = _ledger(tmp_path, "flat")
    assert ledger.reserve("a", _plan(FLAT, 6000, 16))
    ledger.settle("a", with_billed_cost(CACHED, ALL_WRITE), FLAT)
    assert ledger.snapshot().violations


def test_class_aware_reservation_holds_for_any_split(tmp_path):
    for i, (cached, write) in enumerate(((0, 5997), (5997, 0), (0, 0), (3000, 2997))):
        ledger = _ledger(tmp_path, f"r{i}")
        assert ledger.reserve("a", _plan(CACHED, 6000, 16))
        usage = Usage(
            input_tokens=6000,
            output_tokens=16,
            cached_input_tokens=cached,
            cache_write_tokens=write,
        )
        ledger.settle("a", with_billed_cost(CACHED, usage), CACHED)
        snap = ledger.snapshot()
        assert not snap.violations
        assert snap.consumed_micro_usd == billed_cost(CACHED, usage)


def test_connection_models_accept_cache_prices():
    model = ConnectionModel(
        alias="luna",
        provider_model_id="gpt-6-luna",
        tier="small",
        context_limit=272_000,
        output_limit=400,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=500,
        cached_input_micro_usd_per_1k=10,
        cache_write_micro_usd_per_1k=125,
        price_source="https://developers.openai.com/api/docs/pricing",
        price_checked_on="2026-12-09",
    )
    assert model.cache_write_micro_usd_per_1k == 125

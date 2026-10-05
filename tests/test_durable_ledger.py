from concurrent.futures import ThreadPoolExecutor

import pytest

from computeflow.contracts import ComputeBudget, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import plan, profile
from computeflow.registry import MODELS
from computeflow.storage import Store


def test_database_atomic_admission_and_duplicate_settlement(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'durable.db'}")
    store.create("request", "prompt-hash")
    budget = ComputeBudget(max_model_calls=1)
    first = DurableBudgetLedger(budget, store, "request")
    second = DurableBudgetLedger(budget, store, "request")
    selected = plan(profile("Hello"), budget, MODELS)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(
            pool.map(lambda n: (first if n % 2 else second).reserve(str(n), selected), range(20))
        )
    assert sum(outcomes) == 1
    action_id = str(outcomes.index(True))
    first.settle(action_id, Usage(input_tokens=2, output_tokens=4), MODELS[0])
    assert second.snapshot().consumed_tokens == 6
    with pytest.raises(ValueError, match="already settled"):
        second.settle(action_id, Usage(input_tokens=2, output_tokens=4), MODELS[0])
    assert not second.reserve(action_id, selected)


def test_restart_marks_unsettled_billable_call_uncertain(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'recovery.db'}")
    store.create("request", "prompt-hash")
    store.set_status("request", "executing")
    budget = ComputeBudget()
    ledger = DurableBudgetLedger(budget, store, "request")
    selected = plan(profile("Hello"), budget, MODELS)
    assert ledger.reserve("action", selected)
    assert store.recover_interrupted() == 1
    recovered = DurableBudgetLedger(budget, store, "request")
    assert recovered.snapshot().usage_status == "unknown"
    assert recovered.snapshot().reserved_tokens == selected.reserved_tokens
    assert recovered.snapshot().consumed_micro_usd is None
    assert store.get("request")["status"] == "failed"

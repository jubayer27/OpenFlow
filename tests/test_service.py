"""Request lifecycle regressions: no stuck queue rows or lost uncertain allowances."""

import asyncio

import pytest

from computeflow.contracts import ExecuteRequest
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import plan, profile
from computeflow.registry import MODELS
from computeflow.service import RequestService
from computeflow.storage import Store


@pytest.mark.parametrize("while_waiting", [False, True])
def test_cancel_before_dispatch_has_terminal_result(tmp_path, while_waiting):
    async def run():
        store = Store(f"sqlite:///{tmp_path / 'cancel.db'}")
        service = RequestService(store)
        service.semaphore = asyncio.Semaphore(0)
        request_id, task = service.submit(ExecuteRequest(prompt="Hello"))
        if while_waiting:
            await asyncio.sleep(0)
        assert service.cancel(request_id)
        result = await asyncio.wait_for(task, 1)
        assert result.status == "cancelled"
        assert result.cost_micro_usd == 0
        assert result.budget["model_calls"] == 0
        assert result.budget["usage_status"] == "known"
        assert store.get(request_id)["result"]["status"] == "cancelled"
        assert not any(e["event_type"] == "dispatch_started" for e in store.events(request_id))
        await asyncio.sleep(0)
        assert not service.tasks

    asyncio.run(run())


@pytest.mark.parametrize("reserved", [False, True])
def test_unhandled_worker_error_is_safe_and_retains_reservation(tmp_path, monkeypatch, reserved):
    async def fail(request, store, request_id, started, **kwargs):
        if reserved:
            ledger = DurableBudgetLedger(request.constraints, store, request_id)
            selected = plan(profile(request.prompt), request.constraints, MODELS)
            assert ledger.reserve("uncertain-action", selected)
        raise RuntimeError("sensitive exception contents")

    monkeypatch.setattr("computeflow.service.execute", fail)

    async def run():
        store = Store(f"sqlite:///{tmp_path / 'failure.db'}")
        service = RequestService(store)
        request_id, task = service.submit(ExecuteRequest(prompt="Hello"))
        result = await task
        assert result.status == "failed"
        assert store.get(request_id)["status"] == "failed"
        assert "sensitive exception" not in str(store.get(request_id))
        assert "sensitive exception" not in str(store.events(request_id))
        assert result.budget["model_calls"] == int(reserved)
        assert result.budget["usage_status"] == ("unknown" if reserved else "known")
        assert (result.cost_micro_usd is None) == reserved
        if reserved:
            assert result.budget["reserved_tokens"] > 0
            assert result.budget["reserved_micro_usd"] > 0

    asyncio.run(run())


def test_shutdown_immediately_after_submit_finalizes_queue(tmp_path):
    async def run():
        store = Store(f"sqlite:///{tmp_path / 'shutdown.db'}")
        service = RequestService(store)
        ids = [service.submit(ExecuteRequest(prompt="Hello"))[0] for _ in range(4)]
        await service.shutdown()
        assert all(store.get(request_id)["status"] == "cancelled" for request_id in ids)
        assert not service.tasks

    asyncio.run(run())


def test_restart_recovers_queued_experiment_without_dispatch(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'experiment-restart.db'}")
    store.create_experiment("queued-experiment", {}, {})
    assert store.recover_interrupted() == 0
    assert store.experiment("queued-experiment")["status"] == "interrupted"

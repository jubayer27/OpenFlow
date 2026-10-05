import asyncio

import pytest

from computeflow.contracts import ExperimentConfig
from computeflow.experiments import ExperimentService, validate_config
from computeflow.policies import ensure_defaults
from computeflow.service import RequestService
from computeflow.storage import Store


def test_global_cap_validation_dispatches_nothing(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'experiments.db'}")
    with pytest.raises(ValueError, match="exceeds the global cap"):
        validate_config(ExperimentConfig(global_max_cost_usd="0.001"), store)
    assert not store.list_requests()


def test_common_harness_external_score_and_idempotent_resume(tmp_path):
    async def run():
        store = Store(f"sqlite:///{tmp_path / 'experiments.db'}")
        ensure_defaults(store)
        requests = RequestService(store)
        service = ExperimentService(store, requests)
        exp_id = service.create(ExperimentConfig(systems=["always-small-v0", "computeflow-v0"]))
        await service.tasks[exp_id]
        record = store.experiment(exp_id)
        assert record["status"] == "completed"
        assert len(record["items"]) == 6
        assert record["manifest"]["synthetic"] is True
        assert record["metrics"]["denominator"] == 6
        request_ids = {item["request_id"] for item in record["items"]}
        assert len(request_ids) == 6
        assert all(item["result"]["budget"]["model_calls"] <= 3 for item in record["items"])
        service.resume(exp_id)
        assert {item["request_id"] for item in store.experiment(exp_id)["items"]} == request_ids
        assert len(store.list_requests()) == 6

    asyncio.run(run())

import asyncio
from copy import deepcopy
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.connections import (
    ConnectionCreate,
    ConnectionUpdate,
    create_connection,
    list_connections,
    update_connection,
)
from computeflow.contracts import ComputeBudget, ExecuteRequest
from computeflow.controller import execute
from computeflow.provider import ProviderObservation
from computeflow.storage import Store
from tests.test_connections import connection_config


def nvidia_config():
    config = connection_config("nvidia")
    config["models"][0]["provider_model_id"] = "nvidia/fixture-model"
    return config


def test_nvidia_requires_full_id():
    config = nvidia_config()
    config["models"][0]["provider_model_id"] = "fixture-model"
    with pytest.raises(ValidationError, match="complete model ID"):
        ConnectionCreate(**config)


def test_model_edit_persists_and_invalid_update_is_atomic(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    store = Store("sqlite:///" + str(tmp_path / "db"))
    original = create_connection(store, ConnectionCreate(**nvidia_config()))
    edited = deepcopy(original["model_config"])
    edited[0]["provider_model_id"] = "nvidia/corrected-model"
    result = update_connection(store, original["id"], ConnectionUpdate(models=edited))
    assert result["model_config"][0]["provider_model_id"] == "nvidia/corrected-model"
    assert list_connections(store)[0]["model_config"] == result["model_config"]
    bad = deepcopy(edited)
    bad[0]["provider_model_id"] = "missing-namespace"
    with pytest.raises(ValidationError):
        update_connection(store, original["id"], ConnectionUpdate(models=bad, enabled=False))
    assert list_connections(store)[0]["enabled"]
    assert list_connections(store)[0]["model_config"] == result["model_config"]


def test_invalid_model_save_returns_422_not_vault_error_and_never_echoes_key(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", "sqlite:///" + str(tmp_path / "api.db"))
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    get_store.cache_clear()
    get_service.cache_clear()
    get_experiments.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        config = nvidia_config()
        saved = client.post("/v1/providers", json=config)
        assert saved.status_code == 201
        ident = saved.json()["id"]
        model = deepcopy(config["models"][0])
        model["provider_model_id"] = "incomplete"
        invalid = client.patch("/v1/providers/" + ident, json={"models": [model]})
        assert invalid.status_code == 422 and "complete model ID" in invalid.text
        assert config["api_key"] not in invalid.text
        duplicate = client.patch("/v1/providers/" + ident, json={"add_models": config["models"]})
        assert duplicate.status_code == 422 and "already exists" in duplicate.text
        assert "vault is unavailable" not in duplicate.text
    get_store.cache_clear()
    get_service.cache_clear()
    get_experiments.cache_clear()


def test_specific_provider_error_is_retained_without_fabricating_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    store = Store("sqlite:///" + str(tmp_path / "db"))
    connection = create_connection(store, ConnectionCreate(**nvidia_config()))

    async def failed(*args, **kwargs):
        return ProviderObservation(None, None, "error", "provider_http_404")

    monkeypatch.setattr("computeflow.live_provider.generate", failed)
    result = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="hello",
                execution_mode="live",
                model_pool=[connection["models"][0]],
                constraints=ComputeBudget(
                    max_cost_usd=Decimal(1),
                    max_total_tokens=4096,
                    max_model_calls=1,
                    accounting_mode="best_effort",
                ),
            ),
            store,
        )
    )
    assert result.provider_error == "provider_http_404"
    assert result.budget["usage_status"] == "unknown" and result.usage is None
    assert result.budget["model_calls"] == 1


def test_chat_bard_sends_subtasks_with_complete_history_and_reserves_payload(tmp_path, monkeypatch):
    from computeflow.contracts import ChatMessage, Usage, context_text
    from computeflow.planner import profile, reservation_input_tokens
    from computeflow.registry import MODELS

    model = MODELS[-1].model_copy(update={
        'synthetic': False, 'input_micro_usd_per_1k': 0,
        'output_micro_usd_per_1k': 0, 'context_limit': 100000,
    })
    monkeypatch.setattr('computeflow.controller.catalog', lambda *_: (model,))
    captured = []
    async def worker(store, selected, prompt, allowance, *, messages=None):
        captured.append((prompt, messages, allowance))
        return ProviderObservation(f'1. Work for packet {len(captured)}.\n2. Final answer: 42.',
                                   Usage(input_tokens=20, output_tokens=20), 'stop')
    monkeypatch.setattr('computeflow.live_provider.generate', worker)
    history = [ChatMessage(role='user', content='Remember project marker KEEP-789.'),
               ChatMessage(role='assistant', content='Project marker KEEP-789 retained.'),
               ChatMessage(role='user', content='Summarize this short release note and then calculate the total equation for 12 * 5 + 3.')]
    store = Store('sqlite:///' + str(tmp_path / 'context.db'))
    result = asyncio.run(execute(ExecuteRequest(prompt=context_text(history), messages=history,
        execution_mode='live', policy='bard-sr-v1', max_output_tokens=2048,
        constraints=ComputeBudget(max_cost_usd='0', max_total_tokens=24000,
                                  max_model_calls=6, max_verification_calls=6,
                                  accounting_mode='best_effort')), store))
    assert result.status == 'completed'
    assert len(captured) >= 2
    for (prompt, messages, allowance), plan in zip(captured, result.plans):
        assert messages[:3] == history
        assert messages[-1].content == prompt
        assert messages[-1].content != context_text(history)
        assert allowance == 2048
        bound = reservation_input_tokens(profile(context_text(messages)), model)
        assert plan.reserved_tokens >= bound + allowance
    assert 'Work for packet 1' in captured[-1][0]
    assert 'KEEP-789' in context_text(captured[-1][1])


def test_mismatch_reports_safe_model_identity_without_accepting_response(tmp_path, monkeypatch):
    import httpx

    from computeflow.live_provider import generate
    from computeflow.registry import catalog
    from tests.test_connections import fake_client

    monkeypatch.setenv('COMPUTEFLOW_VAULT_PATH', str(tmp_path / 'key'))
    store = Store('sqlite:///' + str(tmp_path / 'identity.db'))
    create_connection(store, ConnectionCreate(**nvidia_config()))
    fake_client(monkeypatch, lambda _: httpx.Response(200, json={
        'model': 'private/nvidia/other-model',
        'usage': {'prompt_tokens': 1, 'completion_tokens': 2},
        'choices': [{'message': {'content': 'unverified'}, 'finish_reason': 'stop'}]}))
    obs = asyncio.run(generate(store, catalog(store, 'live')[0], 'Hello', 128))
    assert obs.reported_model_id == 'private/nvidia/other-model'
    assert obs.error == 'provider_model_substitution_unverified'
    assert obs.answer is None and obs.usage is None

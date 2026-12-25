import pytest
from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.contracts import ChatComputeOptions, Usage
from computeflow.provider import ProviderObservation
from tests.test_connections import connection_config


@pytest.fixture
def local_app(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'chat.db'}")
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    monkeypatch.delenv("COMPUTEFLOW_PROVIDER_HOSTS", raising=False)
    for getter in (get_experiments, get_service, get_store):
        getter.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield client
    for getter in (get_experiments, get_service, get_store):
        getter.cache_clear()


def add_provider(client, kind, price):
    config = connection_config(kind)
    config["name"] = kind
    config["models"][0]["input_micro_usd_per_1k"] = price
    config["models"][0]["output_micro_usd_per_1k"] = price
    config["models"][0]["cache_write_micro_usd_per_1k"] = price
    config["models"][0]["free_quota_confirmed"] = price == 0
    response = client.post("/v1/providers", json=config)
    assert response.status_code == 201, response.text
    assert config["api_key"] not in response.text
    return response.json()


def test_scope_restricts_actual_dispatch_and_rejects_an_unfunded_mixed_turn(local_app, monkeypatch):
    local = add_provider(local_app, "ollama", 0)["models"][0]
    free = add_provider(local_app, "gemini", 0)["models"][0]
    opened = add_provider(local_app, "openai", 10)
    paid = opened["models"][0]
    assert opened["base_url"] == "https://api.openai.com/v1"
    calls = []

    async def observed(_store, model, _prompt, _tokens, **_kwargs):
        calls.append(model.id)
        return ProviderObservation(
            "Fixture reply",
            Usage(input_tokens=10, output_tokens=5),
            "stop",
            None,
        )

    monkeypatch.setattr("computeflow.live_provider.generate", observed)

    def chat(scope, *, target="computeflow/auto", cap="0"):
        return local_app.post(
            "/v1/chat/completions",
            json={
                "model": target,
                "messages": [{"role": "user", "content": "Draft a status update."}],
                "computeflow": {
                    "mode": "live",
                    "provider_scope": scope,
                    "max_cost_usd": cap,
                    "routing_priority": "cost",
                },
            },
        )

    assert chat("local").status_code == 200
    assert chat("local", target=free).status_code == 422
    assert chat("zero_price", target=free).status_code == 200
    assert chat("zero_price", target=paid, cap="1").status_code == 422
    assert chat("cloud_and_local", target=paid).status_code == 422
    assert chat("cloud_and_local", target=paid, cap="1").status_code == 200
    assert calls == [local, free, paid]


def test_no_local_model_never_falls_back_to_zero_price_cloud(local_app, monkeypatch):
    add_provider(local_app, "gemini", 0)

    async def unexpected(*_args, **_kwargs):
        pytest.fail("local-only execution dispatched a cloud model")

    monkeypatch.setattr("computeflow.live_provider.generate", unexpected)
    response = local_app.post(
        "/v1/chat/completions",
        json={
            "messages": [{"role": "user", "content": "Keep this draft local."}],
            "computeflow": {"mode": "live", "provider_scope": "local", "max_cost_usd": "0"},
        },
    )
    assert response.status_code == 200, response.text
    receipt = get_store().get(response.json()["computeflow"]["request_id"])
    assert receipt["result"]["budget"]["model_calls"] == 0


def test_legacy_chat_hash_input_omits_scope_until_explicitly_chosen():
    assert "provider_scope" not in ChatComputeOptions().model_dump()
    assert ChatComputeOptions(provider_scope="local").model_dump()["provider_scope"] == "local"


def test_ollama_cloud_model_cannot_be_registered_as_local(local_app):
    config = connection_config("ollama")
    config["models"][0]["provider_model_id"] = "model:120b-cloud"
    response = local_app.post("/v1/providers", json=config)
    assert response.status_code == 422 and "cloud model" in response.text

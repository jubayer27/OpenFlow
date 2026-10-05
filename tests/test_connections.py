"""All provider traffic uses an in-memory transport; no real calls or credentials."""

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.connections import ConnectionCreate, create_connection, list_connections
from computeflow.contracts import ComputeBudget, ExecuteRequest
from computeflow.controller import execute
from computeflow.live_provider import check_connection
from computeflow.storage import Store


def connection_config(kind="openrouter"):
    return {
        "name": "Offline test connection",
        "kind": kind,
        "api_key": "test-only-secret-key",
        "models": [
            {
                "alias": "example",
                "provider_model_id": "example-model",
                "tier": "small",
                "context_limit": 8192,
                "output_limit": 1024,
                "input_micro_usd_per_1k": 1000,
                "output_micro_usd_per_1k": 1000,
                "price_source": "https://example.invalid/test-fixture-prices",
                "price_checked_on": datetime.now(UTC).date().isoformat(),
                "token_parameter": "max_completion_tokens" if kind == "groq" else "max_tokens",
            }
        ],
    }


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'providers.db'}")
    monkeypatch.delenv("COMPUTEFLOW_API_KEY", raising=False)
    monkeypatch.delenv("COMPUTEFLOW_VAULT_KEY", raising=False)
    for factory in (get_experiments, get_service, get_store):
        factory.cache_clear()
    yield tmp_path
    for factory in (get_experiments, get_service, get_store):
        factory.cache_clear()


def fake_client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        "computeflow.live_provider.make_client", lambda: httpx.AsyncClient(transport=transport)
    )


def test_connections_encrypt_keys_and_reject_secret_echo(isolated):
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post("/v1/providers", json=connection_config())
        assert response.status_code == 201
        provider_id = response.json()["id"]
        assert "test-only-secret-key" not in response.text
        assert "encrypted_key" not in response.text
        assert "test-only-secret-key" not in client.get("/v1/providers").text
        config = connection_config()
        config["kind"] = "compatible"
        config["base_url"] = "http://127.0.0.1:8000"
        invalid = client.post("/v1/providers", json=config)
        assert invalid.status_code == 422
        assert "test-only-secret-key" not in invalid.text
        assert "input" not in invalid.json()["detail"][0]
        duplicated = connection_config()
        duplicated["models"][0]["price_source"] += "/test-only-secret-key"
        rejected = client.post("/v1/providers", json=duplicated)
        assert rejected.status_code == 422 and "test-only-secret-key" not in rejected.text
        rotated = client.patch(
            f"/v1/providers/{provider_id}", json={"api_key": "replacement-secret"}
        )
        assert rotated.status_code == 200 and "replacement-secret" not in rotated.text
        disabled = client.patch(f"/v1/providers/{provider_id}", json={"enabled": False})
        assert disabled.json()["enabled"] is False
        assert not any(
            m["enabled"] for m in client.get("/v1/models").json()["models"] if not m["synthetic"]
        )
        with get_store().engine.connect() as db:
            encrypted = db.execute(
                text("SELECT encrypted_key, config_json FROM provider_connections")
            ).one()
            assert all(
                "replacement-secret" not in value and "test-only-secret-key" not in value
                for value in encrypted
            )
    assert (isolated / "vault.key").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("kind", ["openrouter", "groq"])
def test_live_dispatch_reserved_and_cost_normalized(isolated, monkeypatch, kind):
    store = Store()
    connection = create_connection(store, ConnectionCreate.model_validate(connection_config(kind)))
    attempts = []

    def handler(request):
        attempts.append(request)
        records = store.list_requests()
        events = store.events(records[0]["request_id"])
        assert any(e["event_type"] == "reserved" for e in events)
        payload = json.loads(request.content)
        assert payload["model"] == "example-model"
        assert payload["max_completion_tokens" if kind == "groq" else "max_tokens"] == 128
        assert "api_key" not in payload and "tools" not in payload
        return httpx.Response(
            200,
            json={
                "model": "example-model",
                "choices": [
                    {"message": {"content": "Offline transport answer"}, "finish_reason": "stop"}
                ],
                "usage": {
                    "prompt_tokens": 5,
                    "completion_tokens": 6,
                    "total_tokens": 11,
                    "completion_tokens_details": {"reasoning_tokens": 2},
                    "cost": "0.0000201",
                },
            },
        )

    fake_client(monkeypatch, handler)
    result = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="Hello",
                execution_mode="live",
                model_pool=connection["models"],
                constraints=ComputeBudget(max_cost_usd="0.01", accounting_mode="best_effort"),
            ),
            store,
        )
    )
    assert len(attempts) == 1
    assert result.status == "completed" and result.synthetic is False
    assert result.cost_micro_usd == (21 if kind == "openrouter" else 11)
    assert result.cost_basis == ("provider_reported" if kind == "openrouter" else "user_price_estimate")
    assert result.usage.total_tokens == 11 and result.usage.reasoning_tokens == 2
    assert result.budget["consumed_tokens"] == 11  # Reasoning is a subset, not charged twice.
    assert "test-only-secret-key" not in str(store.events(result.request_id))


@pytest.mark.parametrize(
    "response_type",
    ["missing_usage", "bad_usage", "auth_error", "redirect", "substitution", "timeout"],
)
def test_uncertain_provider_calls_stop_without_hidden_retries(isolated, monkeypatch, response_type):
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection_config()))
    attempts = []

    def handler(request):
        attempts.append(request)
        if response_type == "timeout":
            raise httpx.ReadTimeout("sensitive exception", request=request)
        if response_type in ("auth_error", "redirect"):
            return httpx.Response(
                401 if response_type == "auth_error" else 302,
                headers={"Location": "https://attacker.invalid"},
                json={"error": "test-only-secret-key"},
            )
        data = {
            "model": "different-model" if response_type == "substitution" else "example-model",
            "choices": [{"message": {"content": "Answer"}, "finish_reason": "stop"}],
        }
        if response_type == "bad_usage":
            data["usage"] = {"prompt_tokens": -1, "completion_tokens": 3}
        return httpx.Response(200, json=data)

    fake_client(monkeypatch, handler)
    result = asyncio.run(
        execute(
            ExecuteRequest(
                prompt="Hello",
                execution_mode="live",
                constraints=ComputeBudget(
                    max_model_calls=3, max_cost_usd="0.01", accounting_mode="best_effort"
                ),
            ),
            store,
        )
    )
    assert len(attempts) == 1 and result.budget["model_calls"] == 1
    assert result.cost_micro_usd is None and result.usage is None
    assert result.budget["usage_status"] == "unknown"
    assert result.budget["reserved_micro_usd"] > 0
    assert "test-only-secret-key" not in str(store.events(result.request_id))
    assert "sensitive exception" not in str(store.events(result.request_id))


def test_metadata_check_makes_no_completion_call(isolated, monkeypatch):
    store = Store()
    connection = create_connection(store, ConnectionCreate.model_validate(connection_config()))

    def handler(request):
        assert request.method == "GET" and request.url.path.endswith("/models")
        return httpx.Response(200, json={"data": [{"id": "example-model"}]})

    fake_client(monkeypatch, handler)
    result = asyncio.run(check_connection(store, connection["id"]))
    assert result["model_ids"] == ["example-model"] and not result["inference_tested"]
    assert list_connections(store)[0]["health"] == "metadata_accessible"
    assert not store.list_requests()


def test_live_api_requires_explicit_budget_and_mode(isolated, monkeypatch):
    def handler(request):
        pytest.fail("No outbound call is permitted in this validation test")

    fake_client(monkeypatch, handler)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post("/v1/providers", json=connection_config()).status_code == 201
        for constraints in ({}, {"max_cost_usd": "0.01"}, {"accounting_mode": "best_effort"}):
            assert (
                client.post(
                    "/v1/execute",
                    json={"prompt": "Hello", "execution_mode": "live", "constraints": constraints},
                ).status_code
                == 422
            )
        assert not client.get("/v1/requests").json()["requests"]
        result = client.post("/v1/execute", json={"prompt": "Hello"}).json()
        assert result["synthetic"] and result["final_plan"]["model_id"].startswith("mock-")


def test_router_prefers_cheaper_feasible_model_in_same_tier(isolated):
    from computeflow.planner import plan, profile
    from computeflow.registry import catalog

    config = connection_config()
    expensive = dict(config["models"][0], alias="expensive", input_micro_usd_per_1k=10_000,
                     output_micro_usd_per_1k=10_000)
    config["models"].insert(0, expensive)
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(config))
    selected = plan(profile("Hello"), ComputeBudget(max_cost_usd="0.01"), catalog(store, "live"))
    assert selected.model_id.endswith(":example")
    assert selected.estimate_status == "user_prices_token_heuristic"


@pytest.mark.parametrize("kind,model_id", [("openrouter", "openrouter/auto"),
                                          ("openrouter", "example/model:online"),
                                          ("groq", "groq/compound")])
def test_implicit_gateway_routing_and_tools_are_rejected(isolated, kind, model_id):
    from pydantic import ValidationError

    config = connection_config(kind)
    config["models"][0]["provider_model_id"] = model_id
    with pytest.raises(ValidationError):
        ConnectionCreate.model_validate(config)


def test_reported_overspend_is_recorded_and_stops_dispatch(isolated, monkeypatch):
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection_config()))
    attempts = []
    def handler(request):
        attempts.append(request)
        return httpx.Response(200, json={"model": "example-model", "choices": [
            {"message": {"content": "Answer"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 6, "cost": "1"}})
    fake_client(monkeypatch, handler)
    result = asyncio.run(execute(ExecuteRequest(prompt="Hello", execution_mode="live",
        constraints=ComputeBudget(max_model_calls=3, max_cost_usd="0.01",
                                  accounting_mode="best_effort")), store))
    assert len(attempts) == 1
    assert result.cost_micro_usd == 1_000_000
    assert result.stop_reason == "provider_exceeded_reservation" and result.violations


def test_concurrent_first_connections_share_a_valid_vault(isolated):
    from concurrent.futures import ThreadPoolExecutor

    from computeflow.connections import load_connection

    store = Store()
    config = ConnectionCreate.model_validate(connection_config())
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda _: create_connection(store, config), range(4)))
    assert len({row["id"] for row in records}) == 4
    assert all(load_connection(store, row["id"])[1] == "test-only-secret-key" for row in records)

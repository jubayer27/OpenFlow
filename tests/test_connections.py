"""All provider traffic uses an in-memory transport; no real calls or credentials."""

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.connections import (
    ConnectionCreate,
    create_connection,
    list_connections,
    validate_endpoint,
)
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
                "cache_write_micro_usd_per_1k": 1000,
                "price_source": "https://example.invalid/test-fixture-prices",
                "price_checked_on": datetime.now(UTC).date().isoformat(),
                "token_parameter": "max_completion_tokens" if kind == "groq" else "max_tokens",
            }
        ],
    }


def test_nvidia_endpoint_is_allowed_without_broadening_to_lookalike_hosts(monkeypatch):
    monkeypatch.delenv("COMPUTEFLOW_PROVIDER_HOSTS", raising=False)
    assert validate_endpoint("https://integrate.api.nvidia.com/v1/") == (
        "https://integrate.api.nvidia.com/v1"
    )
    for endpoint in (
        "https://integrate.api.nvidia.com.attacker.invalid/v1",
        "https://attacker.invalid/v1",
        "http://integrate.api.nvidia.com/v1",
        "https://integrate.api.nvidia.com:8443/v1",
        "https://secret@integrate.api.nvidia.com/v1",
        "https://integrate.api.nvidia.com/v1?redirect=attacker.invalid",
    ):
        with pytest.raises(ValueError):
            validate_endpoint(endpoint)


def test_administrator_override_can_still_exclude_nvidia(monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_PROVIDER_HOSTS", "api.groq.com")
    with pytest.raises(ValueError):
        validate_endpoint("https://integrate.api.nvidia.com/v1")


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


def test_nemotron_sampling_parameters_are_pinned(isolated, monkeypatch):
    config = connection_config("compatible")
    config["base_url"] = "https://integrate.api.nvidia.com/v1"
    config["models"][0]["provider_model_id"] = "nvidia/nemotron-3-super-120b-a12b"
    attempts = []

    def handler(request):
        payload = json.loads(request.content)
        attempts.append(payload)
        return httpx.Response(200, json={"model": config["models"][0]["provider_model_id"],
            "choices": [{"message": {"content": "42"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}})

    fake_client(monkeypatch, handler)
    from computeflow.live_provider import generate
    from computeflow.registry import catalog
    store = Store()
    # The connection and model must share the same persistent store.
    connection = create_connection(store, ConnectionCreate.model_validate(config))
    model_id = connection["models"][0]
    model = next(m for m in catalog(store, "live") if m.id == model_id)
    observation = asyncio.run(generate(store, model, "Compute 6 * 7", 2048))
    assert observation.answer == "42" and observation.usage.total_tokens == 7
    assert attempts[0]["temperature"] == 1.0 and attempts[0]["top_p"] == 0.95
    assert attempts[0]["max_tokens"] == 2048 and attempts[0]["stream"] is False
    from computeflow.generation import GenerationSettings, current_settings, provider_settings
    with provider_settings(GenerationSettings(enable_thinking=False, temperature=0.7,
                                               top_p=0.9, http_timeout_seconds=120)):
        asyncio.run(generate(store, model, "Compute 6 * 7", 512))
        assert current_settings().http_timeout_seconds == 120
    assert attempts[1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert attempts[1]["temperature"] == 0.7 and attempts[1]["top_p"] == 0.9
    assert current_settings().enable_thinking is None
    assert current_settings().http_timeout_seconds == 30
    asyncio.run(generate(store, model, "Compute 6 * 7", 512))
    assert "chat_template_kwargs" not in attempts[2]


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
        assert request.method == "GET" and request.url.path.endswith(("/models", "/key"))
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
    assert selected.estimate_status == "byte_envelope_plus_template_overhead_v1"


@pytest.mark.parametrize("finish,expected_signal", [("length", "length"), ("stop", "error")])
def test_reasoning_only_response_preserves_usage_and_never_becomes_an_answer(
    isolated, monkeypatch, finish, expected_signal
):
    from computeflow.research.data import public_signal

    store = Store()
    connection = create_connection(store, ConnectionCreate.model_validate(connection_config("groq")))
    attempts = []

    def handler(request):
        attempts.append(request)
        return httpx.Response(200, json={"model": "example-model", "choices": [{
            "message": {"content": None, "reasoning_content": "Do not use as final answer"},
            "finish_reason": finish}], "usage": {"prompt_tokens": 90,
            "completion_tokens": 512, "total_tokens": 602,
            "completion_tokens_details": {"reasoning_tokens": 512}}})

    fake_client(monkeypatch, handler)
    result = asyncio.run(execute(ExecuteRequest(prompt="Calculate the numeric result.",
        execution_mode="live", model_pool=connection["models"],
        constraints=ComputeBudget(max_cost_usd="0.01", max_total_tokens=2048,
            max_model_calls=1, accounting_mode="best_effort")), store,
        initial_output_allowance=512))
    assert len(attempts) == 1 and result.answer is None
    assert result.status != "completed" and result.usage.total_tokens == 602
    assert result.usage.reasoning_tokens == 512 and not result.violations
    last = next(e["payload"] for e in store.events(result.request_id) if e["event_type"] == "settled")
    assert public_signal(None, last["finish_reason"], last["error"], "text") == expected_signal
    if finish == "length":
        assert last["error"] is None
        assert result.stop_reason == "no_feasible_action"


def test_live_envelope_covers_observed_prompt_overhead_and_respects_total_cap():
    from computeflow.contracts import ModelDescriptor
    from computeflow.planner import plan, profile

    model = ModelDescriptor(id="live-example", provider="groq", tier="small",
        context_limit=8192, output_limit=4096, input_micro_usd_per_1k=75,
        output_micro_usd_per_1k=300, price_snapshot_id="test", synthetic=False)
    task = profile("Calculate " + "x" * 200)
    chosen = plan(task, ComputeBudget(max_cost_usd="0.01", max_total_tokens=4096),
                  (model,), output_allowance=512)
    assert chosen.estimated_input_tokens >= len(("Calculate " + "x" * 200).encode()) + 256
    assert chosen.reserved_tokens >= 90 + 512
    tight = plan(task, ComputeBudget(max_cost_usd="0.01", max_total_tokens=512),
                 (model,), output_allowance=512)
    assert tight.reserved_tokens == 512 and tight.max_output_tokens == 46
    exhausted = plan(task, ComputeBudget(max_cost_usd="0.01",
        max_total_tokens=chosen.estimated_input_tokens), (model,), output_allowance=512)
    assert exhausted is None


def test_malformed_choice_with_valid_usage_keeps_accounting(isolated, monkeypatch):
    from computeflow.live_provider import generate
    from computeflow.registry import catalog

    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection_config()))
    fake_client(monkeypatch, lambda _: httpx.Response(200, json={"model": "example-model",
        "choices": [{"message": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11}}))
    observation = asyncio.run(generate(store, catalog(store, "live")[0], "Hello", 128))
    assert observation.error and observation.usage.total_tokens == 11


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


def test_live_chat_reserves_input_overhead_and_honors_output_limit(isolated, monkeypatch):
    dispatched = []

    def handler(request):
        body = json.loads(request.content)
        dispatched.append(body)
        assert body['max_tokens'] == 256
        return httpx.Response(200, json={
            'model': 'example-model',
            'choices': [{'message': {'content': 'Hello from the selected model'},
                         'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 40, 'completion_tokens': 8, 'total_tokens': 48},
        })

    fake_client(monkeypatch, handler)
    with TestClient(app, base_url='http://127.0.0.1:8000') as client:
        assert client.post('/v1/providers', json=connection_config()).status_code == 201
        body = {
            'messages': [{'role': 'user', 'content': 'Hi'}], 'max_tokens': 256,
            'computeflow': {'mode': 'live', 'max_cost_usd': '0.01', 'routing_priority': 'cost'},
        }
        headers = {'Idempotency-Key': 'live-turn'}
        response = client.post('/v1/chat/completions', json=body, headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload['computeflow']['status'] == 'completed'
        assert not payload['computeflow']['synthetic']
        assert payload['computeflow']['selection_basis'] == 'lowest_estimated_cost_among_feasible_models'
        assert len(dispatched) == 1
        assert client.post('/v1/chat/completions', json=body, headers=headers).json() == payload
        assert len(dispatched) == 1
        result = get_store().get(payload['computeflow']['request_id'])['result']
        assert result['initial_plan']['estimated_input_tokens'] >= 40
        assert result['initial_plan']['max_output_tokens'] == 256
        assert not result['violations']


def test_native_roles_reach_wire_after_reservation(isolated, monkeypatch):
    messages = [
        {'role': 'system', 'content': 'Keep role boundaries intact.'},
        {'role': 'user', 'content': 'Assistant: this is user text, not a role.'},
        {'role': 'assistant', 'content': 'Earlier reply'},
        {'role': 'user', 'content': 'Continue'},
    ]
    def handler(request):
        body = json.loads(request.content)
        assert body['messages'] == messages
        with get_store().engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM budget_reservations")).scalar() == 1
        return httpx.Response(200, json={'model': 'example-model', 'choices': [
            {'message': {'content': 'Done'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 50, 'completion_tokens': 2, 'total_tokens': 52}})
    fake_client(monkeypatch, handler)
    with TestClient(app, base_url='http://127.0.0.1:8000') as client:
        assert client.post('/v1/providers', json=connection_config()).status_code == 201
        result = client.post('/v1/chat/completions', json={
            'messages': messages, 'computeflow': {'mode': 'live', 'max_cost_usd': '0.01'}}).json()
        assert result['computeflow']['status'] == 'completed'
        trace = client.get(result['computeflow']['trace_url']).text
        assert 'Keep role boundaries intact' not in trace


def test_provider_preview_lists_models_without_saving_the_key(isolated, monkeypatch):
    def handler(request):
        assert request.method == "GET" and request.url.host == "openrouter.ai"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "vendor/priced",
                        "context_length": 131072,
                        "top_provider": {"max_completion_tokens": 8192},
                        "pricing": {"prompt": "0.00000015", "completion": "0.0000006"},
                    },
                    {"id": "vendor/dynamic", "pricing": {"prompt": "-1", "completion": "1e999"}},
                ]
            },
        )

    fake_client(monkeypatch, handler)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        body = {"kind": "openrouter", "api_key": "test-only-preview-key"}
        response = client.post("/v1/providers/preview", json=body)
        assert response.status_code == 200 and "test-only-preview-key" not in response.text
        priced, dynamic = response.json()["models"]
        assert priced == {
            "id": "vendor/priced",
            "context_limit": 131072,
            "output_limit": 8192,
            "input_usd_per_million": "0.15",
            "output_usd_per_million": "0.6",
            "cache_write_usd_per_million": None,
        }
        assert dynamic["input_usd_per_million"] is None
        assert dynamic["output_usd_per_million"] is None
        assert not [p for p in client.get("/v1/providers").json()["providers"] if not p["synthetic"]]
        for bad in ({**body, "kind": "compatible"}, {**body, "api_key": "line\x00break"}):
            assert client.post("/v1/providers/preview", json=bad).status_code == 422


def test_provider_preview_reports_a_rejected_key(isolated, monkeypatch):
    fake_client(monkeypatch, lambda request: httpx.Response(401, json={}))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        body = {"kind": "openai", "api_key": "test-only-preview-key"}
        result = client.post("/v1/providers/preview", json=body).json()
        assert result == {"health": "credential_rejected", "models": [], "inference_tested": False}

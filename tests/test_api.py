from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store


def test_api_plan_policy_and_sse_reconnect(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/health/ready").status_code == 200
        assert (
            client.post("/v1/execute", json={"prompt": "Hello", "policy": "missing"}).status_code
            == 422
        )
        preview = client.post("/v1/plan", json={"prompt": "Hello"}).json()
        assert preview["estimate_only"]
        cost_preview = client.post(
            "/v1/plan",
            json={"prompt": "Hello", "routing_priority": "cost"},
        ).json()
        quality_preview = client.post(
            "/v1/plan",
            json={"prompt": "Hello", "routing_priority": "quality"},
        ).json()
        assert cost_preview["plan"]["model_id"] == "mock-small"
        assert cost_preview["plan"]["selection_basis"] == (
            "lowest_estimated_cost_among_feasible_models"
        )
        assert quality_preview["plan"]["model_id"] == "mock-large"
        assert "not_evaluated" in quality_preview["plan"]["selection_basis"]
        assert not client.get("/v1/requests").json()["requests"]
        result = client.post("/v1/execute", json={"prompt": "Hello"}).json()
        request_id = result["request_id"]
        assert result["status"] == "completed"
        trace = client.get(f"/v1/traces/{request_id}").json()["events"]
        assert trace[-1]["event_type"] == "finished"
        events = client.get(f"/v1/requests/{request_id}/events", headers={"Last-Event-ID": "3"})
        assert "id: 3\n" not in events.text
        assert "event: complete" in events.text
        assert client.get("/v1/overview").json()["request_count"] == 1
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()


def test_openai_compatible_chat_completion_uses_reserved_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'chat.db'}")
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "computeflow/auto",
                "messages": [
                    {"role": "system", "content": "Answer briefly."},
                    {"role": "user", "content": "Hello"},
                ],
                "max_tokens": 32,
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["object"] == "chat.completion"
        assert payload["model"] == "mock-small"
        assert payload["choices"][0]["message"]["role"] == "assistant"
        assert payload["computeflow"]["synthetic"] is True
        assert payload["usage"]["total_tokens"] == (
            payload["usage"]["prompt_tokens"] + payload["usage"]["completion_tokens"]
        )
        requests = client.get("/v1/requests").json()["requests"]
        assert len(requests) == 1
        assert requests[0]["request_id"] == payload["computeflow"]["request_id"]
        events = client.get(
            f"/v1/traces/{payload['computeflow']['request_id']}"
        ).json()["events"]
        assert any(event["event_type"] == "reserved" for event in events)

        explicit = client.post(
            "/v1/chat/completions",
            json={
                "model": "mock-medium",
                "messages": [{"role": "user", "content": "Hello"}],
                "computeflow": {"mode": "mock"},
            },
        )
        assert explicit.status_code == 200
        assert explicit.json()["model"] == "mock-medium"
        assert client.get("/v1/requests").json()["requests"][0]["request_id"] == (
            explicit.json()["computeflow"]["request_id"]
        )
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()


def test_chat_completion_rejects_unsupported_or_uncapped_live_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'chat-errors.db'}")
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        body = {"messages": [{"role": "user", "content": "Hello"}]}
        stream = client.post("/v1/chat/completions", json={**body, "stream": True})
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert "data: [DONE]" in stream.text
        assert '"chat.completion.chunk"' in stream.text
        live = client.post(
            "/v1/chat/completions",
            json={**body, "computeflow": {"mode": "live"}},
        )
        assert live.status_code == 422
        assert "max_cost_usd" in live.json()["detail"]
        unsupported = client.post(
            "/v1/chat/completions",
            json={**body, "tools": [{"type": "function"}]},
        )
        assert unsupported.status_code == 422
        assert len(client.get("/v1/requests").json()["requests"]) == 1
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()


def test_api_auth_and_browser_boundaries(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'auth.db'}")
    monkeypatch.setenv("COMPUTEFLOW_API_KEY", "test-only-credential")
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            assert client.get("/v1/models").status_code == 401
            auth = {"Authorization": "Bearer test-only-credential"}
            assert client.get("/v1/models", headers=auth).status_code == 200
            assert client.get("/v1/models", headers={**auth, "Host": "attacker.invalid"}).status_code == 400
            assert client.post(
                "/v1/requests", json={"prompt": "Hello"},
                headers={**auth, "Origin": "https://attacker.invalid"},
            ).status_code == 403
            assert client.post(
                "/v1/requests", json={"prompt": "Hello"},
                headers={**auth, "Sec-Fetch-Site": "cross-site"},
            ).status_code == 403
            assert not client.get("/v1/requests", headers=auth).json()["requests"]
            response = client.post(
                "/v1/execute", json={"prompt": "Hello"},
                headers={**auth, "Origin": "http://127.0.0.1:3000"},
            )
            assert response.status_code == 200
            assert response.json()["status"] == "completed"
    finally:
        get_experiments.cache_clear()
        get_service.cache_clear()
        get_store.cache_clear()

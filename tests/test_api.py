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

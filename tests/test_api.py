from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store


def test_api_plan_policy_and_sse_reconnect(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    with TestClient(app) as client:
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

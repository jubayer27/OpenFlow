"""Synthetic dashboard API boundary, policy behavior and unknown accounting."""

import pytest
from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'demo.db'}")
    monkeypatch.delenv("COMPUTEFLOW_API_KEY", raising=False)
    for cached in (get_experiments, get_service, get_store): cached.cache_clear()
    # The demo must never reach inference or credential access.
    def forbidden(*args, **kwargs):
        raise AssertionError("Synthetic dashboard must not dispatch providers")
    monkeypatch.setattr("computeflow.live_provider.generate", forbidden)
    monkeypatch.setattr("computeflow.connections.vault", forbidden)
    with TestClient(app, base_url="http://127.0.0.1:8000") as instance:
        yield instance
    for cached in (get_experiments, get_service, get_store): cached.cache_clear()


@pytest.mark.parametrize("scenario", ["rescue", "harm", "low_support", "unknown_usage"])
def test_dashboard_runs_real_replay_without_provider_calls(client, scenario):
    response = client.post("/v1/research/paired-gain/demo", json={"scenario": scenario})
    assert response.status_code == 200
    report = response.json()
    assert report["synthetic"] and report["development_only"] and report["provider_calls"] == 0
    assert len(report["arms"]) == 4
    bounded = report["arms"]["paired_bound"]
    assert bounded["tasks"] == 12 and bounded["reservation_violations"] == 0
    assert bounded["escalations"] == (12 if scenario == "rescue" else 0)
    if scenario == "harm":
        assert bounded["successes"] == 12
        assert all(p["mean"] < 0 for p in report["predictions"])
    if scenario == "low_support":
        assert all(not p["supported"] for p in report["predictions"])
    if scenario == "unknown_usage":
        assert bounded["total_tokens"] is None
        assert bounded["unknown_actions"] == 12
        assert bounded["uncertain_reserved_tokens"] == 12*74
    assert client.get("/v1/requests").json()["requests"] == []
    assert "fitting_task_hashes" not in response.text and '"score"' not in response.text


@pytest.mark.parametrize("config", [
    {"max_model_calls": 1}, {"max_total_tokens": 123}, {"max_total_tokens": 0},
])
def test_dashboard_enforces_resource_caps(client, config):
    report = client.post("/v1/research/paired-gain/demo", json=config).json()
    assert report["arms"]["paired_bound"]["escalations"] == 0
    assert report["arms"]["paired_bound"]["reservation_violations"] == 0


@pytest.mark.parametrize("config", [
    {"scenario": "live"}, {"execution_mode": "live"}, {"model_id": "secret-provider"},
    {"max_model_calls": 3}, {"max_model_calls": True}, {"max_total_tokens": -1},
    {"max_total_tokens": 513}, {"max_total_tokens": 1.5}, {"path": "/private/labels"},
])
def test_dashboard_rejects_unbounded_or_nonfixture_requests(client, config):
    assert client.post("/v1/research/paired-gain/demo", json=config).status_code == 422


def test_dashboard_auth_and_origin_guards(client, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_API_KEY", "fixture-key")
    url = "/v1/research/paired-gain/demo"
    assert client.post(url, json={}).status_code == 401
    headers = {"Authorization": "Bearer fixture-key", "Origin": "https://foreign.invalid"}
    assert client.post(url, json={}, headers=headers).status_code == 403
    headers["Origin"] = "http://127.0.0.1:3000"
    assert client.post(url, json={}, headers=headers).status_code == 200

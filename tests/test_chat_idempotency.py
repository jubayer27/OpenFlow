"""Retries must not dispatch again, even across processes or uncertain failures."""
import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.contracts import ChatCompletionRequest
from computeflow.experiments import hash_json
from computeflow.storage import Store

BODY = {"messages": [{"role": "user", "content": "Hello"}], "max_tokens": 256}
HEADERS = {"Idempotency-Key": "one-user-turn"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'chat.db'}")
    for dependency in (get_experiments, get_service, get_store):
        dependency.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield client
    for dependency in (get_experiments, get_service, get_store):
        dependency.cache_clear()


def test_replay_conflict_restart_and_model_disabled(client):
    first = client.post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert first.status_code == 200
    payload = first.json()
    record = get_store().get(payload['computeflow']['request_id'])
    assert record['result']['initial_plan']['max_output_tokens'] == 256
    assert payload['computeflow']['selection_basis']
    assert payload['computeflow']['trace_url'].endswith(record['request_id'])
    # Fresh service and store, with no in-memory dedup cache.
    get_service.cache_clear()
    get_store.cache_clear()
    for model in ('mock-small', 'mock-medium', 'mock-large'):
        get_store().set_model_enabled(model, False)
    assert client.post('/v1/chat/completions', json=BODY, headers=HEADERS).json() == payload
    changed = {**BODY, 'computeflow': {'routing_priority': 'cost'}}
    assert client.post('/v1/chat/completions', json=changed, headers=HEADERS).status_code == 409
    assert len(get_store().list_requests()) == 1


def test_database_claim_is_unique_across_stores(tmp_path):
    url = f"sqlite:///{tmp_path / 'race.db'}"
    stores = [Store(url) for _ in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda store: store.claim_chat('key', 'body')[0], stores))
    assert sum(results) == 1


def test_concurrent_http_requests_dispatch_once(client, monkeypatch):
    import computeflow.service as service_module
    original = service_module.execute
    count = 0

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            nonlocal count
            count += 1
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(service_module, 'execute', delayed)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                    base_url='http://127.0.0.1:8000') as session:
            first = asyncio.create_task(session.post('/v1/chat/completions', json=BODY, headers=HEADERS))
            await asyncio.wait_for(entered.wait(), 3)
            second = await session.post('/v1/chat/completions', json=BODY, headers=HEADERS)
            assert second.status_code == 409
            release.set()
            response = await first
            assert response.status_code == 200
            replay = await session.post('/v1/chat/completions', json=BODY, headers=HEADERS)
            assert replay.json() == response.json()
        assert count == 1
    asyncio.run(run())


def test_orphan_claim_blocks_redispatch(client):
    key_hash = hashlib.sha256(HEADERS['Idempotency-Key'].encode()).hexdigest()
    payload_hash = hash_json(ChatCompletionRequest.model_validate(BODY).model_dump(mode='json'))
    get_store().claim_chat(key_hash, payload_hash)
    get_store().recover_interrupted()
    response = client.post('/v1/chat/completions', json=BODY, headers=HEADERS)
    assert response.status_code == 409
    assert get_store().list_requests() == []


def test_completed_result_replays_if_response_write_was_interrupted(client):
    first = client.post('/v1/chat/completions', json=BODY, headers=HEADERS).json()
    from sqlalchemy import update

    from computeflow.storage import ChatIdempotencyRow
    with get_store().engine.begin() as conn:
        conn.execute(update(ChatIdempotencyRow).values(response_json=None))
    assert client.post('/v1/chat/completions', json=BODY, headers=HEADERS).json() == first
    assert len(get_store().list_requests()) == 1


def test_invalid_input_does_not_consume_key(client):
    invalid = client.post(
        '/v1/chat/completions', json={**BODY, 'temperature': 0.5}, headers=HEADERS
    )
    assert invalid.status_code == 422
    assert client.post('/v1/chat/completions', json=BODY, headers=HEADERS).status_code == 200
    assert client.post('/v1/chat/completions', json=BODY,
                       headers={'Idempotency-Key': 'bad key'}).status_code == 422


def test_unknown_usage_is_replayed_without_dispatch(client, monkeypatch):
    from computeflow.durable_ledger import DurableBudgetLedger
    from computeflow.planner import plan, profile
    from computeflow.registry import MODELS

    async def interrupted(request, store, request_id, started, **kwargs):
        ledger = DurableBudgetLedger(request.constraints, store, request_id)
        assert ledger.reserve('unknown-action', plan(profile(request.prompt), request.constraints, MODELS))
        raise RuntimeError('simulated provider disconnect')

    monkeypatch.setattr('computeflow.service.execute', interrupted)
    first = client.post('/v1/chat/completions', json=BODY, headers=HEADERS)
    assert first.json()['computeflow']['usage_status'] == 'unknown'
    assert 'usage' not in first.json()
    assert client.post('/v1/chat/completions', json=BODY, headers=HEADERS).json() == first.json()
    assert len(get_store().list_requests()) == 1

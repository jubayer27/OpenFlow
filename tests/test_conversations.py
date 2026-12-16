"""Conversation context, durable retries, privacy, and admission invariants."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from computeflow import conversations
from computeflow.api import get_store
from computeflow.contracts import ChatMessage, ExecuteRequest, context_text
from computeflow.storage import ChatIdempotencyRow, ConfigRow, LedgerRow, Store
from tests.test_chat_idempotency import client as chat_client

client = chat_client


def send(client, cid, revision=0, turn_id="turn-one", content="Hello", **kwargs):
    return client.post(f'/v1/conversations/{cid}/turns', json={
        'turn_id': turn_id, 'revision': revision, 'content': content, **kwargs})


def test_native_context_retry_history_and_delete(client):
    cid = client.post('/v1/conversations').json()['id']
    first = send(client, cid)
    assert first.status_code == 200, first.text
    assert send(client, cid).json() == first.json()
    assert send(client, cid, content='different').status_code == 409
    second = send(client, cid, 1, 'turn-two', 'Remember my message')
    assert second.status_code == 200
    turns = second.json()['turns']
    assert [m['role'] for m in turns[-1]['body']['messages']] == ['system', 'user', 'assistant', 'user']
    with Session(get_store().engine) as session:
        configs = list(session.scalars(select(ConfigRow)))
        assert all('messages' not in json.loads(c.config_json) for c in configs)
        ledgers = [r.held_tokens for r in session.scalars(select(LedgerRow))]
    assert client.post(f'/v1/conversations/{cid}/delete').json()['accounting_retained']
    assert client.get(f'/v1/conversations/{cid}').status_code == 404
    with Session(get_store().engine) as session:
        assert ledgers == [r.held_tokens for r in session.scalars(select(LedgerRow))]
        for claim in session.scalars(select(ChatIdempotencyRow)):
            assert json.loads(claim.response_json)['choices'][0]['message']['content'] == ''
    assert all(r['result']['answer'] is None for r in get_store().list_requests())


def test_invalid_does_not_lock_conversation_and_stale_send_rejected(client):
    cid = client.post('/v1/conversations').json()['id']
    assert send(client, cid, model='not-a-model').status_code == 422
    assert send(client, cid, computeflow={'mode': 'live'}).status_code == 422
    assert client.get(f'/v1/conversations/{cid}').json()['revision'] == 0
    assert send(client, cid).status_code == 200
    assert send(client, cid, turn_id='turn-two').status_code == 409
    assert client.get('/v1/conversations/not-found').status_code == 404


def test_pending_claim_blocks_new_turn_and_deletion(client):
    cid = client.post('/v1/conversations').json()['id']
    conversations.prepare(get_store(), cid, conversations.TurnInput(
        turn_id='orphaned-turn', revision=0, content='pending'))
    assert send(client, cid, 1, 'new-turn').status_code == 409
    assert client.post(f'/v1/conversations/{cid}/delete').status_code == 409


def test_concurrent_append_single_winner(tmp_path):
    url = f'sqlite:///{tmp_path / "race.db"}'
    store = Store(url)
    cid = conversations.create(store)['id']
    stores = [Store(url) for _ in range(4)]
    def append(i):
        try:
            conversations.prepare(stores[i], cid, conversations.TurnInput(
                turn_id=f'turn-id-{i}', revision=0, content='hi'))
            return True
        except HTTPException as error:
            assert error.status_code == 409
            return False
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(append, range(4))) == 1


def test_context_trims_complete_pairs_and_rejects_oversize(client):
    cid = client.post('/v1/conversations').json()['id']
    for i in range(14):
        response = send(client, cid, i, f'turn-id-{i}', 'Hello')
        assert response.status_code == 200
    turn = response.json()['turns'][-1]
    assert len(turn['body']['messages']) <= 26
    assert turn['omitted_turns'] > 0
    assert turn['body']['messages'][0]['role'] == 'system'
    roles = [m['role'] for m in turn['body']['messages'][1:]]
    assert roles == ['user', 'assistant'] * (len(roles)//2) + ['user']
    assert send(client, cid, 14, 'too-long', '你'*16000).status_code == 422


def test_context_mismatch_cannot_underreserve():
    messages = [ChatMessage(role='system', content='system content')]
    with pytest.raises(ValueError):
        ExecuteRequest(prompt='short', messages=messages)
    assert ExecuteRequest(prompt=context_text(messages), messages=messages).messages == messages


def test_aggregate_chat_limit_returns_validation_error(client):
    response = client.post('/v1/chat/completions', json={
        'messages': [{'role': 'user', 'content': 'a'*60000}]*2})
    assert response.status_code == 422
    assert get_store().list_requests() == []


def test_unknown_usage_deletion_keeps_uncertain_reservation(client, monkeypatch):
    from computeflow.durable_ledger import DurableBudgetLedger
    from computeflow.planner import plan, profile
    from computeflow.registry import MODELS

    async def interrupted(request, store, request_id, started, **kwargs):
        ledger = DurableBudgetLedger(request.constraints, store, request_id)
        assert ledger.reserve('unknown-action', plan(profile(request.prompt), request.constraints, MODELS))
        raise RuntimeError('disconnect')
    monkeypatch.setattr('computeflow.service.execute', interrupted)
    cid = client.post('/v1/conversations').json()['id']
    result = send(client, cid).json()['turns'][0]['result']
    assert result['budget']['usage_status'] == 'unknown'
    assert result['usage'] is None
    assert client.post(f'/v1/conversations/{cid}/delete').status_code == 200
    saved = get_store().get(result['request_id'])['result']
    assert saved['budget'] == result['budget']
    assert saved['usage'] is None


def test_conversation_auth_and_foreign_origin(client, monkeypatch):
    monkeypatch.setenv('COMPUTEFLOW_API_KEY', 'local-test-key')
    assert client.get('/v1/conversations').status_code == 401
    assert client.post('/v1/conversations').status_code == 401
    assert client.get('/v1/conversations', headers={'Authorization': 'Bearer local-test-key'}).status_code == 200
    assert client.post('/v1/conversations', headers={
        'Authorization': 'Bearer local-test-key', 'Origin': 'https://foreign.invalid'}).status_code == 403

"""CF-178: every paid call counts once under the month and day allowance, and hard bounds hold."""

import json
import threading
import unicodedata
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from computeflow import api, live_provider
from computeflow.allowance import Allowance
from computeflow.connections import (
    LONG_PROMPT_TOKENS,
    ConnectionCreate,
    configured_models,
    create_connection,
)
from computeflow.contracts import ModelDescriptor
from computeflow.planner import estimate_cost, profile, reservation_input_tokens, token_bound
from computeflow.process_lock import DatabaseInUse, only_user_of
from computeflow.storage import Store
from tests.test_cf176_system_audit_fixes import (  # noqa: F401 - pytest fixtures
    answer,
    client,
    connection,
    env,
    respond,
)

DAY = date(2026, 12, 10)
PROXY = "/v1/workflow-proxy/chat/completions"
PNG = "data:image/png;base64,iVBORw0KGgo="


def add(client, **model) -> str:  # noqa: F811
    config = connection()
    config["models"][0].update(model)
    response = client.post("/v1/providers", json=config)
    assert response.status_code == 201, response.text
    return response.json()["models"][0]


def limit(client, usd: str) -> None:  # noqa: F811
    assert client.put(
        "/v1/allowance", json={"monthly_cap_usd": usd, "pacing": 31, "wrap_up_fraction": 0}
    ).status_code == 200


def month(client) -> dict:  # noqa: F811
    level = client.get("/v1/allowance").json()["month"]
    assert level["identity_exact"]
    return level


def proxy(client, model: str, workflow: str = "wf", headers: dict | None = None, **body):  # noqa: F811
    return client.post(
        PROXY,
        headers={"X-OpenFlow-Workflow-Id": workflow, **(headers or {})},
        json={
            "model": model,
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": 64,
            **body,
        },
    )


def execute_body(cap: str = "0.50") -> dict:
    return {
        "prompt": "Hello",
        "execution_mode": "live",
        "max_output_tokens": 64,
        "constraints": {"max_cost_usd": cap, "accounting_mode": "best_effort"},
    }


# Counting once -------------------------------------------------------------------------
@pytest.mark.parametrize("operation", ["settle", "reconcile", "release_unsent", "tighten"])
def test_two_callers_change_the_totals_once(tmp_path, operation):
    url = f"sqlite:///{tmp_path / 'race.db'}"
    allowances = [Allowance(Store(url)) for _ in range(2)]
    allowances[0].configure(
        monthly_cap_micro_usd=100_000_000, pacing=31, wrap_up_fraction=0, today=DAY
    )
    expected = 0
    for round_number in range(25):
        action = f"{operation}-{round_number}"
        assert allowances[0].reserve(action, 1000, today=DAY).admitted
        if operation in {"reconcile", "tighten"}:
            allowances[0].settle(action, None)
        barrier = threading.Barrier(2)

        def run(allowance, action=action, barrier=barrier):
            barrier.wait()
            try:
                if operation == "release_unsent":
                    allowance.release_unsent(action)
                elif operation == "tighten":
                    allowance.tighten_uncertain_hold(action, 400)
                else:
                    getattr(allowance, operation)(action, 400)
            except ValueError:
                pass  # the caller that lost

        threads = [threading.Thread(target=run, args=(a,)) for a in allowances]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        expected += 0 if operation == "release_unsent" else 400
        level = allowances[0].snapshot(today=DAY)["month"]
        assert level["held_micro_usd"] == expected and level["identity_exact"]


def test_refused_call_can_be_tried_again_under_the_same_name(tmp_path):
    allowance = Allowance(Store(f"sqlite:///{tmp_path / 'a.db'}"))
    allowance.configure(monthly_cap_micro_usd=10_000, pacing=31, wrap_up_fraction=0, today=DAY)
    assert allowance.reserve("a", 1000, today=DAY).admitted
    assert allowance.release_unsent("a")
    assert allowance.reserve("a", 1000, today=DAY).admitted
    with pytest.raises(ValueError, match="already exists"):
        allowance.reserve("a", 1000, today=DAY)
    assert allowance.snapshot(today=DAY)["month"]["held_micro_usd"] == 1000


# One limit for every paid route --------------------------------------------------------
def test_used_up_limit_stops_every_paid_route_before_dispatch(client, monkeypatch):  # noqa: F811
    calls = respond(monkeypatch, lambda _: answer())
    model = add(client)
    limit(client, "0")
    companion = {
        "prompt": "Hello", "execution_mode": "live", "decision_submitted": True,
        "max_cost_usd": "0.5",
    }
    refused = [
        client.post("/v1/execute", json=execute_body()),
        client.post("/v1/requests", json=execute_body()),
        client.post("/v1/companion/run", json=companion),
        proxy(client, model),
        proxy(client, model, stream=True),
    ]
    assert [r.status_code for r in refused] == [402] * 5
    assert all(r.headers["x-should-retry"] == "false" for r in refused)
    assert refused[3].json()["error"]["code"] == "allowance_denied"
    assert calls == [] and month(client)["held_micro_usd"] == 0


def test_paid_routes_settle_their_real_cost(client, monkeypatch):  # noqa: F811
    def reply(request):
        if not json.loads(request.content)["stream"]:
            return answer()
        event = {"model": "example-model", "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                 "choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

    respond(monkeypatch, reply)
    model = add(client)
    limit(client, "5")
    assert client.post("/v1/execute", json=execute_body()).status_code == 200
    assert month(client)["spent_micro_usd"] == 15  # 10 + 5 tokens at 1000 micro-USD per 1k
    assert proxy(client, model).status_code == 200
    assert proxy(client, model, "wf-stream", stream=True).status_code == 200
    level = month(client)
    assert level["spent_micro_usd"] == level["held_micro_usd"] == 45


def test_free_models_and_demo_requests_need_no_allowance(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: answer())
    model = add(
        client, input_micro_usd_per_1k=0, output_micro_usd_per_1k=0,
        cache_write_micro_usd_per_1k=None, free_quota_confirmed=True
    )
    limit(client, "0")
    assert proxy(client, model).status_code == 200
    assert client.post("/v1/execute", json=execute_body()).status_code == 200
    assert client.post("/v1/execute", json={"prompt": "Hello"}).status_code == 200


def test_unknown_proxy_usage_is_held_until_it_is_reconciled(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: httpx.Response(500))
    model = add(client)
    limit(client, "5")
    failed = proxy(client, model)
    assert failed.status_code == 502 and failed.headers["x-should-retry"] == "false"
    held = month(client)["uncertain_micro_usd"]
    assert held > 0
    action = failed.json()["openflow"]["action_id"]
    settled = client.post(
        "/v1/workflow-proxy/workflows/wf/reconcile",
        json={"action_id": action, "input_tokens": 10, "output_tokens": 5},
    )
    assert settled.status_code == 200, settled.text
    level = month(client)
    assert (level["uncertain_micro_usd"], level["spent_micro_usd"]) == (0, 15)


def test_workflow_denial_gives_the_monthly_hold_back(client, monkeypatch):  # noqa: F811
    calls = respond(monkeypatch, lambda _: answer())
    model = add(client)
    limit(client, "5")
    small = {"X-OpenFlow-Budget-Tokens": "64", "Idempotency-Key": "same"}
    for _ in range(2):  # a denial is not a dispatch, so the same key may be used again
        assert proxy(client, model, headers=small).json()["error"]["code"] == "budget_exhausted"
    assert calls == [] and month(client)["held_micro_usd"] == 0


def test_second_reconcile_click_is_a_conflict(client, monkeypatch):  # noqa: F811
    model = add(client)
    limit(client, "5")
    respond(monkeypatch, lambda _: httpx.Response(500))
    proxy(client, model)
    turn = client.get("/v1/allowance").json()["uncertain_turns"][0]
    body = {"action_id": turn["action_id"], "settle_at_reservation": True}
    assert turn["label"] == "Workflow wf"
    monkeypatch.setattr(Allowance, "uncertain_actions", lambda _self: [turn])  # both saw the hold
    assert client.post("/v1/allowance/reconcile", json=body).status_code == 200
    assert client.post("/v1/allowance/reconcile", json=body).status_code == 409


# Retries and transport -----------------------------------------------------------------
def test_idempotency_key_stops_a_second_paid_proxy_call(client, monkeypatch):  # noqa: F811
    calls = respond(monkeypatch, lambda _: answer())
    model = add(client)
    key = {"Idempotency-Key": "retry-me"}
    assert proxy(client, model, headers=key).status_code == 200
    again = proxy(client, model, headers=key)
    assert again.status_code == 409 and again.headers["x-should-retry"] == "false"
    assert proxy(client, model, "another", headers=key).status_code == 200
    assert len(calls) == 2


def test_call_that_never_left_costs_nothing_and_keeps_the_workflow_open(client, monkeypatch):  # noqa: F811
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    model = add(client)
    limit(client, "5")
    respond(monkeypatch, refuse)
    failed = proxy(client, model)
    assert failed.status_code == 502 and "x-should-retry" not in failed.headers
    assert failed.json()["error"]["code"] == "provider_unreachable"
    assert month(client)["held_micro_usd"] == 0
    respond(monkeypatch, lambda _: answer())
    assert proxy(client, model).status_code == 200


def test_streamed_tool_calls_have_an_index(client, monkeypatch):  # noqa: F811
    delta = {"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                             "function": {"name": "lookup", "arguments": "{}"}}]}
    events = [
        {"model": "example-model", "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        {"model": "example-model", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
    ]
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    respond(monkeypatch, lambda _: httpx.Response(200, text=text))
    model = add(client, supports_tools=True)
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    chat = client.post("/v1/chat/completions", json={
        "model": model, "stream": True, "max_tokens": 64, "tools": tools,
        "messages": [{"role": "user", "content": "Look it up"}],
        "computeflow": {"mode": "live", "max_cost_usd": "0.05", "max_tool_calls": 2},
    })
    for streamed in (proxy(client, model, stream=True, tools=tools), chat):
        assert streamed.status_code == 200, streamed.text
        chunks = [json.loads(line[6:]) for line in streamed.text.splitlines()
                  if line.startswith("data: {")]
        calls = [c["choices"][0]["delta"]["tool_calls"] for c in chunks
                 if c["choices"][0]["delta"].get("tool_calls")]
        assert [[call["index"] for call in batch] for batch in calls] == [[0]]


def test_long_paid_stream_is_read_to_its_end(client, monkeypatch):  # noqa: F811
    count = 8000
    padding = "x" * 200
    lines = [
        json.dumps({"model": "example-model", "id": padding,
                    "choices": [{"index": 0, "delta": {"content": "a"}, "finish_reason": None}]})
        for _ in range(count)
    ]
    lines.append(json.dumps({
        "model": "example-model", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": count},
    }))
    text = "".join(f"data: {line}\n\n" for line in lines) + "data: [DONE]\n\n"
    assert len(text) > live_provider.MAX_RESPONSE_BYTES
    respond(monkeypatch, lambda _: httpx.Response(200, text=text))
    model = add(client, context_limit=100_000, output_limit=10_000)
    response = proxy(client, model, headers={"X-OpenFlow-Budget-Tokens": "20000"},
                     stream=True, max_tokens=count)
    assert "provider_response_too_large" not in response.text
    assert f'"completion_tokens": {count}' in response.text


@pytest.mark.parametrize("stream", [False, True])
def test_openai_answer_at_another_service_tier_has_unknown_cost(client, monkeypatch, stream):  # noqa: F811
    def priority(request):
        assert json.loads(request.content)["service_tier"] == "default"
        body = {"model": "example-model", "service_tier": "priority",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        if not stream:
            return httpx.Response(200, json=body | {
                "choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}]})
        event = body | {"choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

    respond(monkeypatch, priority)
    model = client.post("/v1/providers", json=connection("openai")).json()["models"][0]
    assert proxy(client, model, stream=stream).status_code == 200
    state = client.get("/v1/workflow-proxy/workflows/wf").json()
    assert state["snapshot"]["usage_status"] == "unknown" and len(state["unknown_usage_holds"]) == 1


# Costs that must be known --------------------------------------------------------------
def test_zero_price_cloud_model_must_be_confirmed_as_free(client):  # noqa: F811
    config = connection(price=0)
    refused = client.post("/v1/providers", json=config)
    assert refused.status_code == 422 and "price of 0" in refused.json()["detail"]
    config["models"][0]["free_quota_confirmed"] = True
    assert client.post("/v1/providers", json=config).status_code == 201


def test_models_saved_before_the_check_can_still_be_edited(client):  # noqa: F811
    saved = create_connection(api.get_store(), ConnectionCreate.model_validate(connection(price=0)))
    url = f"/v1/providers/{saved['id']}"
    model = saved["model_config"][0]
    renamed = client.patch(url, json={"models": [model | {"provider_model_id": "other-model"}]})
    assert renamed.status_code == 200, renamed.text
    added = client.patch(url, json={"add_models": [model | {"alias": "second"}]})
    assert added.status_code == 422


def test_paid_images_need_a_token_maximum(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: answer())
    config = connection()
    config["models"][0]["supports_vision"] = True
    assert "one image" in client.post("/v1/providers", json=config).json()["detail"]
    old = create_connection(api.get_store(), ConnectionCreate.model_validate(config))
    content = [{"type": "text", "text": "What is this?"},
               {"type": "image_url", "image_url": {"url": PNG}}]
    messages = [{"role": "user", "content": content}]
    refused = proxy(client, old["models"][0], messages=messages)
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "image_cost_unknown"

    model = old["model_config"][0] | {"max_tokens_per_image": 3000}
    assert client.patch(f"/v1/providers/{old['id']}", json={"models": [model]}).status_code == 200
    assert configured_models(api.get_store())[0].supports_vision
    tight = proxy(client, old["models"][0], "wf-tight", messages=messages,
                  headers={"X-OpenFlow-Budget-Tokens": "3000"})
    assert tight.status_code == 402  # one image alone may use the whole budget
    assert proxy(client, old["models"][0], "wf-2", messages=messages).status_code == 200


def test_paid_prompt_that_could_reach_the_long_rate_is_not_sent(client, monkeypatch):  # noqa: F811
    calls = respond(monkeypatch, lambda _: answer())
    model = add(client, context_limit=1_000_000)
    assert configured_models(api.get_store())[0].context_limit == LONG_PROMPT_TOKENS
    messages = [{"role": "user", "content": "a" * 90_000}] * 3
    refused = proxy(client, model, messages=messages, headers={"X-OpenFlow-Budget-Tokens": "900000"})
    assert refused.status_code == 400 and calls == []
    assert refused.json()["error"]["code"] == "context_length_exceeded"


def test_one_hour_cache_writes_are_priced(client):  # noqa: F811
    add(client, extended_cache_write_micro_usd_per_1k=2000)
    assert estimate_cost(configured_models(api.get_store())[0], 1000, 0) == 2000


@pytest.mark.parametrize("text", ["plain text", "\u0fb9" * 50, "\U0001d160" * 50, "\ufdfa" * 50, "é" * 50])
def test_token_bound_covers_text_that_a_tokenizer_rewrites(text):
    model = ModelDescriptor(
        id="m", provider="p", tier="small", context_limit=8192, output_limit=64,
        input_micro_usd_per_1k=1, output_micro_usd_per_1k=1, price_snapshot_id="t",
        synthetic=False, input_token_overhead=0,
    )
    longest = max(
        len(form.encode()) for form in (text, *(unicodedata.normalize(f, text) for f in ("NFC", "NFKC")))
    )
    assert token_bound(text) == longest
    # One more, for the leading token that some tokenizers add.
    assert reservation_input_tokens(profile(text), model) >= longest + 1
    assert "input_token_bound" not in profile(text).model_dump()


# Process and server --------------------------------------------------------------------
def test_second_process_cannot_take_over_open_holds(env):  # noqa: F811
    running = TestClient(api.app, base_url="http://127.0.0.1:8000")
    with running, pytest.raises(DatabaseInUse), only_user_of(Store()):
        pass
    with only_user_of(Store()):
        pass


def test_launcher_keeps_its_own_lock(env, monkeypatch):  # noqa: F811
    with only_user_of(Store()):
        monkeypatch.setenv("COMPUTEFLOW_DATABASE_LOCK_HELD", "1")
        with only_user_of(Store()):
            pass


def test_new_database_is_private(tmp_path):
    Store(f"sqlite:///{tmp_path / 'new.db'}")
    assert (tmp_path / "new.db").stat().st_mode & 0o077 == 0


def test_unusual_key_is_refused_and_large_body_is_not_read(client, monkeypatch):  # noqa: F811
    big = b'{"model": "' + b"x" * 50_000_001 + b'"}'
    for path in (PROXY, "/v1/execute"):
        response = client.post(path, content=big, headers={"content-type": "application/json"})
        assert response.status_code == 413
    monkeypatch.setenv("COMPUTEFLOW_API_KEY", "right")
    assert client.get("/v1/models", headers={"Authorization": "Bearer é".encode()}).status_code == 401


def test_second_crash_in_one_workflow_leaves_no_stuck_hold(client, monkeypatch):  # noqa: F811
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    from computeflow.storage import RequestRow, ReservationRow

    respond(monkeypatch, lambda _: answer())
    model = add(client)
    assert proxy(client, model).status_code == 200
    store = api.get_store()
    with Session(store.engine) as session, session.begin():
        session.execute(update(RequestRow).values(status="failed"))  # after an earlier crash
        session.execute(update(ReservationRow).values(state="reserved"))  # call in flight again
    assert store.recover_interrupted() == 1
    with Session(store.engine) as session:
        assert {row.state for row in session.query(ReservationRow)} == {"uncertain"}


def test_slow_models_get_more_than_thirty_seconds(client, monkeypatch):  # noqa: F811
    waits = []

    def slow(request):
        waits.append(request.extensions["timeout"])
        return answer()

    make = live_provider.make_client
    respond(monkeypatch, slow)
    patched = live_provider.make_client

    def client_with_real_timeout():
        mocked = patched()
        mocked.timeout = make().timeout
        return mocked

    monkeypatch.setattr(live_provider, "make_client", client_with_real_timeout)
    model = add(client)
    assert proxy(client, model).status_code == 200
    assert client.post("/v1/execute", json=execute_body()).status_code == 200
    assert [(w["read"], w["connect"]) for w in waits] == [(300.0, 30.0)] * 2

"""CF-176: one regression test (or more) for each error in the 2026-12-23 system audit.

Every provider here is a local httpx mock. No test makes a network or paid call.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from computeflow import api, live_provider
from computeflow.allowance import Allowance, paced_day_cap
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.live_provider import _infer_local_tier, _same_model
from computeflow.live_workflow import HostedWorkflow, WorkflowRequest, WorkflowService
from computeflow.provider import ProviderObservation
from computeflow.registry import MODELS, catalog
from computeflow.storage import RequestRow, Store
from computeflow.workflow_proxy import WorkflowProxy
from tests.test_connections import connection_config

USD = 1_000_000
DAY = date(2026, 12, 10)
PAID = {"provider_scope": "cloud_and_local", "max_cost_usd": "0.05"}


def _clear() -> None:
    for name in (
        "get_store", "get_service", "get_experiments", "get_workflows", "get_workflow_proxy",
    ):
        getattr(getattr(api, name), "cache_clear", lambda: None)()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'audit.db'}")
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "keys" / "provider.key"))
    monkeypatch.setenv("COMPUTEFLOW_WORKFLOW_DIR", str(tmp_path / "workflows"))
    monkeypatch.delenv("COMPUTEFLOW_API_KEY", raising=False)
    _clear()
    yield tmp_path
    _clear()


@pytest.fixture
def client(env):
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client


def respond(monkeypatch, handler) -> list[httpx.Request]:
    calls: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(
        live_provider,
        "make_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(record), trust_env=False),
    )
    return calls


def connection(kind: str = "groq", model: str = "example-model", price: int = 1000) -> dict:
    config = connection_config(kind)
    config["models"] = [
        {
            **config["models"][0],
            "provider_model_id": model,
            "input_micro_usd_per_1k": price,
            "output_micro_usd_per_1k": price,
            "cache_write_micro_usd_per_1k": price,
        }
    ]
    return config


def answer(model: str = "example-model") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"content": "Answer"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def local_answer(_request=None) -> httpx.Response:
    return httpx.Response(
        200,
        json={"model": "local:3b", "message": {"content": "Local"}, "done": True,
              "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5},
    )


def send(client, conversation: str, revision: int, options: dict, *, stream=False, turn_id=None):
    return client.post(
        f"/v1/conversations/{conversation}/turns" + ("/stream" if stream else ""),
        json={
            "turn_id": turn_id or uuid.uuid4().hex,
            "revision": revision,
            "content": "Hello",
            "max_tokens": 64,
            "computeflow": {"mode": "live", "max_model_calls": 1, **options},
        },
    )


def new_conversation(client) -> str:
    return client.post("/v1/conversations").json()["id"]


def set_limit(client, usd: str) -> dict:
    return client.put("/v1/allowance", json={"monthly_cap_usd": usd, "pacing": 31}).json()


# 1. A changed monthly limit applies to the month in progress ------------------------------


def test_changed_limit_applies_to_current_month_and_day(tmp_path):
    allowance = Allowance(Store(f"sqlite:///{tmp_path / 'a.db'}"))
    allowance.configure(monthly_cap_micro_usd=10 * USD, pacing=1, wrap_up_fraction=0, today=DAY)
    assert allowance.reserve("a", 300_000, today=DAY).admitted
    allowance.settle("a", 300_000)

    allowance.configure(monthly_cap_micro_usd=50 * USD, pacing=1, wrap_up_fraction=0, today=DAY)
    snap = allowance.snapshot(today=DAY)
    assert snap["month"]["cap_micro_usd"] == 50 * USD
    # Today's own spending is not deducted a second time from today's share.
    assert snap["day"]["cap_micro_usd"] == paced_day_cap(50 * USD, 0, DAY, 1_000)
    assert snap["month"]["spent_micro_usd"] == snap["day"]["spent_micro_usd"] == 300_000
    assert allowance.reserve("b", USD, today=DAY).admitted
    assert allowance.release_unsent("b")

    allowance.configure(monthly_cap_micro_usd=100_000, today=DAY)
    lowered = allowance.snapshot(today=DAY)["month"]
    assert lowered["over_cap"] and lowered["remaining_micro_usd"] == 0
    assert lowered["held_micro_usd"] == 300_000 and lowered["identity_exact"]
    denied = allowance.reserve("c", 1, wrap_up=True, today=DAY)
    assert not denied.admitted and denied.kind == "exhausted"


# 2. A refused message does not lock its conversation ---------------------------------------


@pytest.mark.parametrize("stream", [False, True])
def test_limit_refusal_leaves_conversation_usable(client, monkeypatch, stream):
    calls = respond(monkeypatch, lambda request: answer())
    assert client.post("/v1/providers", json=connection()).status_code == 201
    set_limit(client, "0.01")
    cid = new_conversation(client)
    refused = send(client, cid, 0, PAID, stream=stream)
    assert refused.status_code == 402
    assert refused.json()["detail"]["code"] == "allowance_denied"
    saved = client.get(f"/v1/conversations/{cid}").json()
    assert saved["turns"] == [] and saved["revision"] == 0 and not calls

    set_limit(client, "20")
    accepted = send(client, cid, 0, PAID)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["turns"][0]["result"]["status"] == "completed"
    assert client.post(f"/v1/conversations/{cid}/delete").status_code == 200


@pytest.mark.parametrize("stream", [False, True])
def test_full_queue_leaves_conversation_usable(client, monkeypatch, stream):
    respond(monkeypatch, lambda request: answer())
    client.post("/v1/providers", json=connection())
    set_limit(client, "20")
    cid, turn_id = new_conversation(client), uuid.uuid4().hex
    service = api.get_service()
    service.tasks.update({f"busy-{i}": None for i in range(32)})
    assert send(client, cid, 0, PAID, stream=stream, turn_id=turn_id).status_code == 429
    service.tasks.clear()
    assert client.get("/v1/allowance").json()["month"]["held_micro_usd"] == 0
    assert send(client, cid, 0, PAID, turn_id=turn_id).status_code == 200


# 3. A used-up paid limit does not stop free local models ------------------------------------


def test_leftover_usd_cap_does_not_block_local_models(client, monkeypatch):
    respond(monkeypatch, local_answer)
    client.post("/v1/providers", json=connection("ollama", "local:3b", price=0))
    set_limit(client, "0")
    cid = new_conversation(client)
    reply = send(client, cid, 0, {"provider_scope": "local", "max_cost_usd": "5"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["turns"][0]["result"]["answer"] == "Local"
    assert client.get("/v1/allowance").json()["month"]["held_micro_usd"] == 0


def test_priced_local_model_still_needs_the_allowance(client, monkeypatch):
    calls = respond(monkeypatch, local_answer)
    client.post("/v1/providers", json=connection("ollama", "local:3b", price=1000))
    set_limit(client, "0")
    cid = new_conversation(client)
    reply = send(client, cid, 0, {"provider_scope": "local", "max_cost_usd": "5"})
    assert reply.status_code == 402 and not calls


# 4. The proxy settles a stream after the client disconnects ---------------------------------


def test_proxy_stream_settles_after_client_disconnect(tmp_path):
    model = MODELS[0].model_copy(update={"synthetic": False})

    async def upstream(m, messages, max_tokens, tools, choice, stream, preempt, *, on_delta=None):
        await on_delta("one")
        await asyncio.sleep(0.05)
        await on_delta("two")
        return ProviderObservation("onetwo", Usage(input_tokens=7, output_tokens=2), "stop")

    proxy = WorkflowProxy(Store(f"sqlite:///{tmp_path / 'p.db'}"), upstream=upstream, models=(model,))

    async def scenario():
        status, _, _, chunks = await proxy.handle_chat_completions_stream(
            {"model": model.id, "messages": [{"role": "user", "content": "hi"}], "stream": True},
            {"X-OpenFlow-Workflow-Id": "wf-disconnect"},
        )
        assert status == 200
        await anext(chunks)
        await chunks.aclose()  # what the server does when the client goes away
        await asyncio.gather(*proxy._stream_tasks)

    asyncio.run(scenario())
    info = proxy.inspect_workflow("wf-disconnect")
    assert info["reservation_breakdown"]["counts_by_state"] == {"settled": 1}
    assert info["snapshot"]["consumed_tokens"] == 9
    assert info["invariant"]["accounting_identity_exact"]


# 5. A cut-off stream is never recorded as a finished answer ---------------------------------


def sse(*events) -> httpx.Response:
    text = "".join(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


A_START = {"type": "message_start", "message": {"model": "example-model", "usage": {"input_tokens": 9, "output_tokens": 1}}}
A_TEXT = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "partial"}}


def a_end(reason: str) -> dict:
    return {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 40}}


def g_event(finish: str | None = None, tokens: int = 2) -> dict:
    candidate = {"content": {"parts": [{"text": "partial"}]}, **({"finishReason": finish} if finish else {})}
    return {"modelVersion": "example-model", "candidates": [candidate],
            "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": tokens}}


def o_event(finish: str | None = None, usage: bool = True) -> dict:
    return {"model": "example-model", "choices": [{"delta": {"content": "partial"}, "finish_reason": finish}],
            **({"usage": {"prompt_tokens": 9, "completion_tokens": 2}} if usage else {})}


OVERLOADED = {"type": "error", "error": {"type": "overloaded_error"}}
CASES = [
    ("anthropic", [A_START, A_TEXT], "provider_stream_incomplete", None),
    ("anthropic", [A_START, A_TEXT, OVERLOADED], "provider_stream_error", None),
    ("anthropic", [A_START, A_TEXT, a_end("refusal")], "unsupported_provider_response", 40),
    ("anthropic", [A_START, A_TEXT, a_end("end_turn"), {"type": "message_stop"}], None, 40),
    ("gemini", [g_event()], "provider_stream_incomplete", None),
    ("gemini", [g_event(), {"error": {"code": 503}}], "provider_stream_error", None),
    ("gemini", [g_event("SAFETY")], "unsupported_provider_response", 2),
    ("gemini", [g_event(), g_event("STOP", 6)], None, 6),
    ("groq", [o_event()], "provider_stream_incomplete", None),
    ("groq", [o_event(), "[DONE]"], None, 2),
    ("groq", [o_event("stop")], None, 2),
]


@pytest.mark.parametrize(("kind", "events", "error", "output_tokens"), CASES)
def test_stream_needs_its_final_event(env, monkeypatch, kind, events, error, output_tokens):
    respond(monkeypatch, lambda request: sse(*events))
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection(kind)))
    model = next(m for m in catalog(store, "live"))
    seen = asyncio.run(live_provider.generate(store, model, "hi", 64, stream=True))
    assert seen.error == error
    assert (seen.usage.output_tokens if seen.usage else None) == output_tokens
    assert (seen.answer is None) == (error is not None)


@pytest.mark.parametrize("kind", ["anthropic", "gemini", "groq"])
def test_stream_stopped_early_by_openflow_has_unknown_usage(env, monkeypatch, kind):
    text = "x" * 400
    events = {
        "anthropic": [A_START, {**A_TEXT, "delta": {"type": "text_delta", "text": text}}],
        "gemini": [{**g_event(), "candidates": [{"content": {"parts": [{"text": text}]}}]}],
        "groq": [{**o_event(), "choices": [{"delta": {"content": text}}]}],
    }[kind]
    respond(monkeypatch, lambda request: sse(*events))
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection(kind)))
    model = next(m for m in catalog(store, "live"))
    seen = asyncio.run(
        live_provider.generate(store, model, "hi", 64, stream=True, preempt_at_token_budget=8)
    )
    assert seen.error == "stream_preempted_budget_cap" and seen.answer
    assert seen.usage is None


# 6. One unknown run does not block Compound workflow for good -------------------------------


def _stopped_workflow(store, base, model: ModelDescriptor) -> str:
    async def no_usage(*_args):
        return ProviderObservation("text", None, "stop")

    job = HostedWorkflow(
        WorkflowRequest(prompt="Two totals.", planner_model=model.id, worker_models=[model.id], authorize_live=True),
        store, base, pool=(model,), transport=no_usage, attestation={"attested_on": "2026-12-23"},
    )
    return asyncio.run(job.run())["request_id"]


def test_unknown_hosted_run_can_be_counted_as_used(client, env):
    store = api.get_store()
    first = _stopped_workflow(store, env / "workflows", MODELS[0])
    with pytest.raises(ValueError, match="needs usage reconciliation"):
        _stopped_workflow(store, env / "workflows", MODELS[0])

    runs = client.get("/v1/workflows/unresolved").json()["runs"]
    assert [(r["request_id"], r["unknown_calls"]) for r in runs] == [(first, 1)]
    settled = client.post(f"/v1/workflows/{first}/reconcile")
    assert settled.status_code == 200 and settled.json()["runs"] == []
    ledger = WorkflowProxy(store).inspect_workflow(first)
    assert ledger["snapshot"]["usage_status"] == "known"
    assert ledger["snapshot"]["consumed_tokens"] == runs[0]["held_tokens"]
    assert ledger["invariant"]["accounting_identity_exact"]
    assert any(e["event_type"] == "late_usage_reconciled" for e in store.events(first))
    assert client.post(f"/v1/workflows/{first}/reconcile").status_code == 409
    _stopped_workflow(store, env / "workflows", MODELS[0])  # a new run starts again


def test_unknown_local_run_does_not_block_the_next_one(env):
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection("ollama", "local:3b", price=0)))
    model = next(m for m in catalog(store, "live"))
    first = _stopped_workflow(store, env / "workflows", model)
    assert WorkflowService(store).unresolved() == []
    _stopped_workflow(store, env / "workflows", model)
    # It is still recorded as unknown, never as zero.
    assert WorkflowProxy(store).inspect_workflow(first)["snapshot"]["usage_status"] == "unknown"


# 7. A streamed turn can be recovered -------------------------------------------------------


def test_streamed_turn_is_recovered_without_a_second_call(client, monkeypatch):
    calls = respond(monkeypatch, lambda request: sse(o_event("stop"), "[DONE]"))
    client.post("/v1/providers", json=connection())
    cid, turn_id = new_conversation(client), uuid.uuid4().hex
    assert send(client, cid, 0, PAID, stream=True, turn_id=turn_id).status_code == 200
    recovered = send(client, cid, 0, PAID, turn_id=turn_id)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["turns"][0]["result"]["answer"] == "partial"
    assert len(calls) == 1


def test_interrupted_streamed_turn_reports_its_state_and_frees_the_chat(client, monkeypatch):
    respond(monkeypatch, lambda request: sse(o_event("stop"), "[DONE]"))
    client.post("/v1/providers", json=connection())
    cid, turn_id = new_conversation(client), uuid.uuid4().hex
    send(client, cid, 0, PAID, stream=True, turn_id=turn_id)
    store = api.get_store()
    request_id = client.get(f"/v1/conversations/{cid}").json()["turns"][0]["request_id"]
    key = hashlib.sha256(api.conversations.key_for(cid, turn_id).encode()).hexdigest()
    with Session(store.engine) as session:  # the state a restart leaves behind
        row = session.get(RequestRow, request_id)
        row.status, row.result_json = "failed", None
        session.get(api.conversations.ChatIdempotencyRow, key).response_json = None
        session.commit()
    retry = send(client, cid, 0, PAID, turn_id=turn_id)
    assert retry.status_code == 409
    assert retry.json()["detail"]["code"] == "request_in_progress_or_interrupted"
    assert send(client, cid, 1, PAID).status_code == 200


# 8. The dated version of the requested model is accepted ------------------------------------


@pytest.mark.parametrize(
    ("reported", "requested", "gemini", "same"),
    [
        ("gpt-4o-mini-2024-07-18", "gpt-4o-mini", False, True),
        ("claude-3-5-haiku-20241022", "claude-3-5-haiku-latest", False, True),
        ("gemini-1.5-flash-002", "gemini-1.5-flash", True, True),
        ("gpt-4o-mini-2024-07-18", "gpt-4o", False, False),
        ("gpt-4o-2024-08-06", "gpt-4o-2024-05-13", False, False),
        ("gpt-4o-002", "gpt-4o", False, False),
        ("gemini-1.5-flash-8b", "gemini-1.5-flash", True, False),
        (None, "gpt-4o", False, False),
    ],
)
def test_only_a_dated_version_of_the_same_model_matches(reported, requested, gemini, same):
    assert _same_model(reported, requested, gemini=gemini) is same


def test_dated_model_answer_is_kept_and_its_version_recorded(client, monkeypatch):
    respond(monkeypatch, lambda request: answer("example-model-2026-07-18"))
    client.post("/v1/providers", json=connection())
    set_limit(client, "20")
    cid = new_conversation(client)
    turn = send(client, cid, 0, PAID).json()["turns"][0]
    assert turn["result"]["answer"] == "Answer"
    events = json.dumps(api.get_store().events(turn["request_id"]))
    assert "example-model-2026-07-18" in events
    assert client.get("/v1/allowance").json()["month"]["uncertain_micro_usd"] == 0


# 9. A rejected call can be settled as not charged -------------------------------------------


@pytest.mark.parametrize(
    ("status", "reason"), [(401, "provider_auth_rejected"), (429, "provider_rate_limited")]
)
def test_rejected_call_names_its_reason_and_settles_at_zero(client, monkeypatch, status, reason):
    respond(monkeypatch, lambda request: httpx.Response(status, json={}))
    client.post("/v1/providers", json=connection())
    set_limit(client, "20")
    send(client, new_conversation(client), 0, PAID)
    meter = client.get("/v1/allowance").json()
    held = meter["uncertain_turns"]
    # Usage stays unknown until the owner says otherwise; it is never assumed to be zero.
    assert meter["month"]["uncertain_micro_usd"] == 50_000
    assert [(h["label"], h["reason"]) for h in held] == [("Hello", reason)]
    settled = client.post(
        "/v1/allowance/reconcile", json={"action_id": held[0]["action_id"], "cost_usd": "0"}
    ).json()
    assert settled["month"]["held_micro_usd"] == 0 and settled["uncertain_turns"] == []


# 10. Local model size is read as a whole number ---------------------------------------------


@pytest.mark.parametrize(
    ("name", "tier"),
    [
        ("llama3.2:1b", "small"), ("qwen3.5:0.8b", "small"), ("gemma3n:e4b", "small"),
        ("phi3:mini", "small"), ("llama3.1:8b", "medium"), ("phi4:14b", "medium"),
        ("gemma3:12b", "medium"), ("mistral:latest", "medium"), ("mistral-small:24b", "large"),
        ("qwen3:32b", "large"), ("qwen2.5:72b-instruct-q4_K_M", "large"),
        ("deepseek-r1:671b", "large"), ("mixtral:8x7b", "large"),
        ("nvidia/nemotron-3-30b-a3b", "large"),
    ],
)
def test_local_tier_follows_parameter_count(name, tier):
    assert _infer_local_tier(name) == tier


# 11. Paid Tasks count towards the monthly limit, as the dashboard now says ------------------


def test_paid_task_counts_towards_monthly_limit(client, monkeypatch):
    respond(monkeypatch, lambda request: answer())
    client.post("/v1/providers", json=connection())
    set_limit(client, "20")
    task = client.post("/v1/conversations?kind=task").json()["id"]
    run = client.post(
        f"/v1/tasks/{task}/run",
        json={"turn_id": uuid.uuid4().hex, "revision": 0, "content": "Hello",
              "route": "cloud_and_local", "usd_cap": "0.05"},
    )
    assert run.status_code == 200, run.text
    assert client.get("/v1/allowance").json()["month"]["spent_micro_usd"] > 0


# 12. The proxy applies request settings or says why it cannot -------------------------------


def proxy_call(kind: str, monkeypatch, **body):
    sent = respond(monkeypatch, lambda request: answer() if kind == "groq" else httpx.Response(500))
    store = Store()
    create_connection(store, ConnectionCreate.model_validate(connection(kind)))
    model = next(m for m in catalog(store, "live"))
    status, payload, _ = asyncio.run(
        WorkflowProxy(store).handle_chat_completions(
            {"model": model.id, "messages": [{"role": "user", "content": "hi"}], **body},
            {"X-OpenFlow-Workflow-Id": f"wf-{time.monotonic_ns()}"},
        )
    )
    return status, payload, [json.loads(r.content) for r in sent]


TOOL = {"type": "function", "function": {"name": "lookup", "description": "d", "parameters": {"type": "object"}}}
CHOICE = {"type": "function", "function": {"name": "lookup"}}


def test_proxy_forwards_settings(env, monkeypatch):
    settings = {"temperature": 0.2, "top_p": 0.9, "stop": ["END"], "tools": [TOOL],
                "tool_choice": CHOICE, "response_format": {"type": "json_object"}}
    status, payload, sent = proxy_call("groq", monkeypatch, **settings, seed=7)
    assert status == 200
    assert {k: sent[0][k] for k in settings if k != "tools"} == {
        k: v for k, v in settings.items() if k != "tools"
    }
    assert payload["openflow"]["ignored_parameters"] == ["seed"]
    # The settings belong to that call only.
    assert live_provider.current_call_options().temperature is None


def test_proxy_translates_settings_for_each_provider(env, monkeypatch):
    settings = {"temperature": 0.2, "stop": "END", "tools": [TOOL], "tool_choice": CHOICE}
    _, _, sent = proxy_call("anthropic", monkeypatch, **settings)
    assert sent[0]["temperature"] == 0.2 and sent[0]["stop_sequences"] == ["END"]
    assert sent[0]["tool_choice"] == {"type": "tool", "name": "lookup"}


def test_proxy_translates_settings_for_gemini(env, monkeypatch):
    _, _, sent = proxy_call("gemini", monkeypatch, temperature=0.2, stop="END", tools=[TOOL],
                            tool_choice=CHOICE, response_format={"type": "json_object"})
    config = sent[0]["generationConfig"]
    assert config["temperature"] == 0.2 and config["stopSequences"] == ["END"]
    assert config["responseMimeType"] == "application/json"
    assert sent[0]["toolConfig"]["functionCallingConfig"]["allowedFunctionNames"] == ["lookup"]


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("groq", {"max_tokens": "abc"}),
        ("groq", {"n": 2}),
        ("groq", {"temperature": 9}),
        ("groq", {"tool_choice": CHOICE}),
        ("groq", {"tool_choice": "sometimes"}),
        ("groq", {"response_format": {"type": "xml"}}),
        ("anthropic", {"response_format": {"type": "json_object"}}),
    ],
)
def test_proxy_rejects_bad_settings_before_dispatch(env, monkeypatch, kind, body):
    status, payload, sent = proxy_call(kind, monkeypatch, **body)
    assert status == 400 and payload["error"]["code"] == "invalid_or_unsupported_parameter"
    assert not sent

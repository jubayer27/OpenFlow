"""CF-179: a charge without a saved price stays unknown and held; it is never booked too low."""

import asyncio
import json

import httpx
import pytest

from computeflow import api, live_provider
from computeflow.connections import (
    ConnectionCreate,
    configured_models,
    create_connection,
    long_prompt_tokens,
)
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.planner import estimate_cost, max_input_rate, with_billed_cost
from tests.test_cf176_system_audit_fixes import (  # noqa: F401 - pytest fixtures
    PAID,
    client,
    connection,
    env,
    new_conversation,
    respond,
    send,
)
from tests.test_cf178_limits import limit, month, proxy

WRITE = "cache_write_micro_usd_per_1k"


def saved_earlier(kind: str = "openai", **model) -> str:
    """A connection from before CF-179, when the cache-write price was optional."""
    config = connection(kind)
    del config["models"][0][WRITE]
    config["models"][0] |= {"input_micro_usd_per_1k": 1000, "output_micro_usd_per_1k": 4000, **model}
    return create_connection(api.get_store(), ConnectionCreate(**config))["models"][0]


def openai_answer(written: int, extended: int | None = None) -> httpx.Response:
    details = {"cached_tokens": 0, "cache_write_tokens": written}
    if extended is not None:
        details["cache_write_12h_tokens"] = extended
    return httpx.Response(200, json={
        "model": "example-model", "service_tier": "default",
        "choices": [{"message": {"content": "Answer"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 200, "completion_tokens": 5, "prompt_tokens_details": details},
    })


def anthropic_answer(written: int, one_hour: int = 0) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "model": "example-model",
        "content": [{"type": "text", "text": "Answer"}], "stop_reason": "end_turn",
        "usage": {
            "input_tokens": 3, "output_tokens": 5, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": written + one_hour,
            "cache_creation": {
                "ephemeral_5m_input_tokens": written, "ephemeral_1h_input_tokens": one_hour,
            },
        },
    })


# Settling ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kind", "reply"),
    [("openai", lambda _: openai_answer(197)), ("anthropic", lambda _: anthropic_answer(197)),
     ("anthropic", lambda _: anthropic_answer(0, 197))],
)
def test_cache_write_without_a_price_keeps_the_hold(client, monkeypatch, kind, reply):  # noqa: F811
    respond(monkeypatch, reply)
    model = saved_earlier(kind)
    limit(client, "5")
    response = proxy(client, model)
    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "Answer"
    assert response.headers["x-openflow-usage-status"] == "unknown"
    level = month(client)
    assert level["spent_micro_usd"] == 0
    # Held at 1.25 times the input price for every token, not at the plain input price.
    assert level["uncertain_micro_usd"] > 197 * 1.25
    [hold] = client.get("/v1/allowance").json()["uncertain_turns"]
    assert hold["reason"] == "cache_write_price_missing"


@pytest.mark.parametrize(
    ("kind", "reply"),
    [("openai", lambda _: openai_answer(197)), ("anthropic", lambda _: anthropic_answer(197))],
)
def test_cache_write_with_a_price_is_booked_at_it(client, monkeypatch, kind, reply):  # noqa: F811
    respond(monkeypatch, reply)
    model = saved_earlier(kind, **{WRITE: 1250})
    limit(client, "5")
    assert proxy(client, model).status_code == 200
    # 3 plain tokens, 197 written at 1.25 (rounded up together) and 5 out at 4.
    assert month(client)["spent_micro_usd"] == 250 + 20
    assert client.get("/v1/allowance").json()["uncertain_turns"] == []


def test_answer_without_cache_writes_needs_no_price(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: openai_answer(0))
    model = saved_earlier()
    limit(client, "5")
    assert proxy(client, model).headers["x-openflow-usage-status"] == "known"
    assert month(client)["spent_micro_usd"] == 200 + 20


def test_chat_shows_the_answer_and_says_why_the_cost_is_held(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: openai_answer(197))
    saved_earlier()
    limit(client, "20")
    send(client, conversation := new_conversation(client), 0, PAID)
    [turn] = client.get(f"/v1/conversations/{conversation}").json()["turns"]
    assert turn["result"]["answer"] == "Answer"
    assert turn["result"]["provider_error"] == "cache_write_price_missing"
    assert month(client)["spent_micro_usd"] == 0 and month(client)["uncertain_micro_usd"] > 0


def test_longer_cache_write_needs_its_own_price():
    model = ModelDescriptor(
        id="m", provider="p", tier="small", context_limit=1000, output_limit=100,
        input_micro_usd_per_1k=1000, output_micro_usd_per_1k=0, price_snapshot_id="t",
        cache_write_micro_usd_per_1k=1250,
    )
    usage = Usage(
        input_tokens=100, output_tokens=0, cache_write_tokens=0, extended_cache_write_tokens=100
    )
    assert not with_billed_cost(model, usage).known
    priced = model.model_copy(update={"extended_cache_write_micro_usd_per_1k": 2500})
    assert with_billed_cost(priced, usage).reported_cost_micro_usd == 250
    # A total that the provider states itself needs no price here.
    stated = usage.model_copy(update={"reported_cost_micro_usd": 7})
    assert with_billed_cost(model, stated) == stated


def test_monthly_limit_bounds_the_bill_when_every_prompt_is_written(client, monkeypatch):  # noqa: F811
    """The reported case: the bill passed the limit while the app showed money left."""
    text = "a" * 2000  # one token per byte is the worst case that the hold must cover

    def reply(_):
        details = {"cached_tokens": 0, "cache_write_tokens": 2000}
        return httpx.Response(200, json={
            "model": "example-model", "service_tier": "default",
            "choices": [{"message": {"content": "A"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2000, "completion_tokens": 64,
                      "prompt_tokens_details": details},
        })

    calls = respond(monkeypatch, reply)
    model = saved_earlier(input_token_overhead=0)
    limit(client, "0.05")
    for i in range(60):
        messages = [{"role": "user", "content": text}]
        if proxy(client, model, f"wf{i}", messages=messages).status_code != 200:
            break
    bill = len(calls) * (2000 * 1.25 + 64 * 4)
    assert 0 < len(calls) < 60 and bill <= 50_000
    assert bill <= month(client)["held_micro_usd"]


# Asking for the price ------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["openai", "anthropic", "openrouter", "nvidia"])
def test_new_paid_model_needs_a_cache_write_price(client, kind):  # noqa: F811
    config = connection(kind, model="maker/example-model")
    config["models"][0].pop(WRITE)
    refused = client.post("/v1/providers", json=config)
    assert refused.status_code == 422 and "cache-write price" in refused.json()["detail"]
    config["models"][0][WRITE] = 1000
    assert client.post("/v1/providers", json=config).status_code == 201


def test_gemini_groq_free_and_local_models_are_not_asked(client):  # noqa: F811
    for kind in ("gemini", "groq", "ollama"):
        config = connection(kind)
        config["models"][0].pop(WRITE)
        added = client.post("/v1/providers", json=config)
        assert added.status_code == 201, added.text
        assert added.json()["missing_cache_write_price_models"] == []
    assert all(max_input_rate(m) == 1000 for m in configured_models(api.get_store()))


def test_model_saved_earlier_keeps_working_and_can_get_its_price(client):  # noqa: F811
    provider = saved_earlier().split(":")[0]
    [model] = configured_models(api.get_store())
    assert model.enabled and max_input_rate(model) == 1250
    assert estimate_cost(model, 1000, 0) == 1250
    assert "cache_write_price_missing" not in model.model_dump()  # saved catalogs are unchanged

    def listed():
        rows = client.get("/v1/providers").json()["providers"]
        return next(p for p in rows if p["id"] == provider)

    row = listed()
    assert row["missing_cache_write_price_models"] == ["example"]
    # Another change to the connection does not need the price first.
    assert client.patch(
        f"/v1/providers/{provider}", json={"models": row["model_config"]}
    ).status_code == 200
    changed = [{**row["model_config"][0], "input_micro_usd_per_1k": 900}]
    assert client.patch(f"/v1/providers/{provider}", json={"models": changed}).status_code == 422
    changed[0][WRITE] = 1125
    assert client.patch(f"/v1/providers/{provider}", json={"models": changed}).status_code == 200
    assert listed()["missing_cache_write_price_models"] == []
    assert max_input_rate(configured_models(api.get_store())[0]) == 1125
    changed[0][WRITE] = None  # and it cannot be taken away again
    assert client.patch(f"/v1/providers/{provider}", json={"models": changed}).status_code == 422


# Price step ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("model_id", "longest"),
    [("claude-haiku-5-5", 99_999), ("anthropic/claude-haiku-5.5", 99_999),
     ("claude-haiku-5-5-20261001", 99_999), ("claude-haiku-4-5", 200_000),
     ("claude-sonnet-5-6", 200_000), ("gpt-6.2-sol", 200_000)],
)
def test_prompts_stop_where_the_price_goes_up(client, monkeypatch, model_id, longest):  # noqa: F811
    assert long_prompt_tokens(model_id) == longest
    calls = respond(monkeypatch, lambda _: httpx.Response(500))
    model = saved_earlier(
        "openrouter", provider_model_id=model_id, context_limit=1_000_000, **{WRITE: 1250}
    )
    assert configured_models(api.get_store())[0].context_limit == longest
    third = {"role": "user", "content": "a" * (longest // 3 + 1)}
    refused = proxy(client, model, messages=[third] * 3)
    assert refused.status_code == 400 and f"{longest:,}" in refused.json()["error"]["message"]
    assert not calls


# Keys ----------------------------------------------------------------------------------
def test_pasted_key_loses_spaces_and_line_breaks(client, monkeypatch):  # noqa: F811
    calls = respond(monkeypatch, lambda _: httpx.Response(200, json={"data": []}))
    config = connection("openai") | {"api_key": " first-\nkey \n"}
    provider = client.post("/v1/providers", json=config).json()["id"]
    client.post(f"/v1/providers/{provider}/check")
    replaced = client.patch(f"/v1/providers/{provider}", json={"api_key": "\tsecond-\r\nkey  "})
    assert replaced.status_code == 200
    client.post(f"/v1/providers/{provider}/check")
    client.post("/v1/providers/preview", json={"kind": "openai", "api_key": "third-\nkey\n"})
    assert [c.headers["authorization"] for c in calls] == [
        "Bearer first-key", "Bearer second-key", "Bearer third-key"
    ]
    for unusable in (" \n ", "“quoted-key”"):
        refused = client.patch(f"/v1/providers/{provider}", json={"api_key": unusable})
        assert refused.status_code == 422


@pytest.mark.parametrize(
    ("kind", "status", "health"),
    [("openai", 401, "credential_rejected"), ("openai", 403, "credential_forbidden"),
     ("gemini", 400, "credential_rejected"), ("openai", 400, "unreachable")],
)
def test_refused_key_and_missing_permission_are_told_apart(monkeypatch, kind, status, health):
    respond(monkeypatch, lambda _: httpx.Response(status, json={}))
    result = asyncio.run(live_provider.preview_provider_models(kind, "key"))
    assert result["health"] == health


def test_call_without_permission_names_its_reason(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: httpx.Response(403, json={}))
    model = saved_earlier(**{WRITE: 1250})
    limit(client, "5")
    assert proxy(client, model).json()["error"]["code"] == "provider_permission_denied"
    [hold] = client.get("/v1/allowance").json()["uncertain_turns"]
    assert hold["reason"] == "provider_permission_denied"


def test_setup_list_carries_the_advertised_cache_write_price(monkeypatch):
    item = {"id": "a/b", "pricing": {"prompt": "0.000002", "input_cache_write": "0.0000025"}}
    respond(monkeypatch, lambda _: httpx.Response(200, content=json.dumps({"data": [item]})))
    result = asyncio.run(live_provider.preview_provider_models("openrouter", "key"))
    assert result["models"][0]["cache_write_usd_per_million"] == "2.5"


# Refusals name their limit ---------------------------------------------------------------
def test_refusal_names_the_limit_that_refused(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: openai_answer(0))
    model = saved_earlier(**{WRITE: 1250})

    def refused(workflow, **caps):
        names = {"tokens": "Tokens", "usd": "Cost-Usd", "ms": "Latency-Ms"}
        headers = {"X-OpenFlow-Budget-Tokens": "100000"}
        headers |= {f"X-OpenFlow-Budget-{names[k]}": v for k, v in caps.items()}
        for _ in range(8):
            response = proxy(client, model, workflow, headers)
            if response.status_code == 402:
                break
        assert response.status_code == 402
        assert response.json()["error"]["denial_kind"] == "exhausted"
        return response.json()["error"]["message"], response.json()["openflow"]

    message, facts = refused("dollars", usd="0.0011")
    asked, left = facts["requested_micro_usd"], facts["remaining_micro_usd"]
    assert asked > left and "tokens" not in message
    assert f"up to ${asked / 1e6:.6f}".rstrip("0") in message
    assert f"only ${left / 1e6:.6f}".rstrip("0") in message and "of $0.0011 remains" in message
    message, _ = refused("tokens", tokens="1000", usd="1")
    assert "tokens but only" in message and "of 1,000 remain" in message and "$" not in message
    message, _ = refused("both", tokens="64", usd="0.0001")
    assert "of 64 remain" in message and "of $0.0001 remains" in message


def test_dollar_refusal_caused_by_a_hold_says_so(client, monkeypatch):  # noqa: F811
    respond(monkeypatch, lambda _: httpx.Response(500))
    model = saved_earlier(**{WRITE: 1250})
    headers = {"X-OpenFlow-Budget-Tokens": "100000", "X-OpenFlow-Budget-Cost-Usd": "0.0011",
               "X-OpenFlow-Policy": "budgeted_continuation"}
    assert proxy(client, model, "held", headers).status_code == 502
    refused = proxy(client, model, "held", headers)
    assert refused.status_code == 402
    error = refused.json()["error"]
    assert error["denial_kind"] == "hold" and " and $0.0" in error["message"]
    # A call that is too dear even without the hold is not told to settle the hold first.
    larger = proxy(client, model, "held", headers, max_tokens=1000).json()["error"]
    assert larger["denial_kind"] == "exhausted" and "could cost up to" in larger["message"]

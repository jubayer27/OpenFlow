"""CF-181: provider lists arrive complete with limits, and tool calls survive a second turn."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from computeflow import connections, live_provider
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.contracts import ChatMessage
from computeflow.registry import catalog
from computeflow.storage import Store
from tests.test_cf176_system_audit_fixes import (  # noqa: F401 - pytest fixtures
    TOOL,
    connection,
    env,
    proxy_call,
    respond,
)


def preview(monkeypatch, kind: str, body: dict):
    calls = respond(monkeypatch, lambda _: httpx.Response(200, json=body))
    result = asyncio.run(live_provider.preview_provider_models(kind, "key"))
    return result["models"], calls[0]


@pytest.mark.parametrize(
    ("kind", "body", "query"),
    [
        ("anthropic", {"data": [{"id": "m", "max_input_tokens": 1000, "max_tokens": 100}]},
         {"limit": "1000"}),
        ("gemini", {"models": [{"name": "models/m", "inputTokenLimit": 1000,
                                "outputTokenLimit": 100}]}, {"pageSize": "1000"}),
        ("groq", {"data": [{"id": "m", "context_window": 1000, "max_completion_tokens": 100}]}, {}),
    ],
)
def test_list_is_complete_and_carries_the_limits(monkeypatch, kind, body, query):
    [model], request = preview(monkeypatch, kind, body)
    assert (model["id"], model["context_limit"], model["output_limit"]) == ("m", 1000, 100)
    assert dict(request.url.params) == query


def test_models_that_cannot_answer_are_not_offered(monkeypatch):
    ids = ["gpt-5", "text-embedding-3-small", "whisper-1", "gpt-4o-mini-tts", "tts-1", "dall-e-3"]
    models, _ = preview(monkeypatch, "openai", {"data": [{"id": i} for i in ids]})
    assert [m["id"] for m in models] == ["gpt-5"]
    listed = [{"name": "models/chat", "supportedGenerationMethods": ["generateContent"]},
              {"name": "models/video", "supportedGenerationMethods": ["predictLongRunning"]}]
    models, _ = preview(monkeypatch, "gemini", {"models": listed})
    assert [m["id"] for m in models] == ["chat"]


def test_public_openrouter_list_does_not_hide_a_wrong_key(monkeypatch):
    def handler(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"data": [{"id": "a/b"}]})

    respond(monkeypatch, handler)
    result = asyncio.run(live_provider.preview_provider_models("openrouter", "key"))
    assert result["health"] == "credential_rejected" and result["models"] == []


def gemini(messages: list[dict]):
    store = Store()
    model = next(iter(catalog(store, "live")), None)
    if model is None:
        create_connection(store, ConnectionCreate.model_validate(connection("gemini")))
        model = next(iter(catalog(store, "live")))
    return asyncio.run(live_provider.generate(
        store, model, "x", 100, messages=[ChatMessage.model_validate(m) for m in messages]
    ))


def test_gemini_tool_results_go_back_in_the_shape_it_accepts(env, monkeypatch):  # noqa: F811
    parts = [
        {"functionCall": {"name": "lookup", "args": {"q": 1}}, "thoughtSignature": "signed"},
        {"functionCall": {"name": "search", "args": {}}},
    ]
    calls = respond(monkeypatch, lambda _: httpx.Response(200, json={
        "modelVersion": "example-model",
        "candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5},
    }))
    ask = {"role": "user", "content": "hi"}
    first, second = gemini([ask]).tool_calls
    again = gemini([ask]).tool_calls
    assert len({first.id, second.id, *(c.id for c in again)}) == 4

    follow_up = [
        ask,
        {"role": "assistant", "tool_calls": [first.model_dump(), second.model_dump()]},
        {"role": "tool", "tool_call_id": first.id, "content": "one"},
        {"role": "tool", "tool_call_id": second.id, "content": "two"},
    ]
    gemini(follow_up)
    _, model_turn, results = json.loads(calls[-1].content)["contents"]
    assert model_turn["parts"] == parts
    assert [p["functionResponse"]["name"] for p in results["parts"]] == ["lookup", "search"]

    # After a restart the signature is gone, and only the first call needs the stand-in.
    live_provider._gemini_signatures.clear()
    gemini(follow_up)
    sent = json.loads(calls[-1].content)["contents"][1]["parts"]
    assert sent[0]["thoughtSignature"] == live_provider.GEMINI_SIGNATURE_UNKNOWN
    assert "thoughtSignature" not in sent[1]


def test_anthropic_is_told_not_to_use_tools(env, monkeypatch):  # noqa: F811
    _, _, sent = proxy_call("anthropic", monkeypatch, tools=[TOOL], tool_choice="none")
    assert sent[0]["tool_choice"] == {"type": "none"}


def test_example_settings_allow_every_cloud_preset(monkeypatch):
    lines = (Path(__file__).parents[1] / ".env.example").read_text().splitlines()
    hosts = next(x for x in lines if x.startswith("COMPUTEFLOW_PROVIDER_HOSTS=")).split("=")[1]
    monkeypatch.setenv("COMPUTEFLOW_PROVIDER_HOSTS", hosts)
    for kind, url in connections.PRESETS.items():
        assert connections.validate_endpoint(url, kind=kind) == url

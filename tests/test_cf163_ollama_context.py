"""CF-163: Ollama native context sizing and silent prompt-truncation detection."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import computeflow.live_provider as lp
from computeflow.contracts import ChatMessage, ModelDescriptor, ToolDefinition, Usage

MODEL = ModelDescriptor(
    id="local:q",
    provider="local",
    tier="small",
    context_limit=32768,
    output_limit=4096,
    input_micro_usd_per_1k=0,
    output_micro_usd_per_1k=0,
    price_snapshot_id="fixture",
    provider_model_id="qwen3.5:0.8b",
)
CONFIG = {"kind": "ollama", "base_url": "http://127.0.0.1:11434/v1"}
LONG = "word " * 6000 + "\nWhat is 2+2?"


def _patch(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    orig = httpx.AsyncClient
    monkeypatch.setattr(lp, "make_client", lambda: orig(transport=transport))


def test_num_ctx_is_sized_to_need_and_capped_by_the_model_limit():
    assert lp.ollama_num_ctx(100, 512, 32768) == 4096
    assert lp.ollama_num_ctx(len(LONG), 30, 32768) == 16384
    assert lp.ollama_num_ctx(10**7, 512, 32768) == 32768
    assert lp.ollama_num_ctx(10**7, 512, 8192) == 8192


def test_truncation_check_flags_the_observed_ollama_v1_drop_but_not_short_or_honest_counts():
    # Observed 2026-12-09 on Ollama 0.35.0 /v1: 30k-char prompt reported 2050 prompt tokens.
    assert lp.prompt_truncation_suspected(len(LONG), Usage(input_tokens=2050, output_tokens=2))
    assert not lp.prompt_truncation_suspected(len(LONG), Usage(input_tokens=6025, output_tokens=2))
    assert not lp.prompt_truncation_suspected(400, Usage(input_tokens=3, output_tokens=2))
    assert not lp.prompt_truncation_suspected(len(LONG), None)


@pytest.mark.parametrize("stream", [False, True])
def test_native_path_sends_num_ctx_and_reads_counts(monkeypatch, stream):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        seen.append(body)
        final = {
            "model": "qwen3.5:0.8b",
            "message": {"role": "assistant", "content": "" if stream else "4"},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 6025,
            "eval_count": 2,
        }
        if not stream:
            return httpx.Response(200, json=final)
        lines = [
            {
                "model": "qwen3.5:0.8b",
                "message": {"role": "assistant", "thinking": "hm"},
                "done": False,
            },
            {
                "model": "qwen3.5:0.8b",
                "message": {"role": "assistant", "content": "4"},
                "done": False,
            },
            final,
        ]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines) + "\n")

    _patch(monkeypatch, handler)
    deltas: list[str] = []

    async def on_delta(piece: str) -> None:
        deltas.append(piece)

    obs = asyncio.run(
        lp._generate_ollama_native(
            CONFIG,
            "ollama",
            MODEL,
            LONG,
            30,
            stream=stream,
            on_delta=on_delta,
            ollama_reasoning_effort="none",
        )
    )
    assert obs.error is None and obs.answer == "4" and obs.finish_reason == "stop"
    assert obs.usage == Usage(input_tokens=6025, output_tokens=2, reasoning_tokens=0)
    assert seen[0]["options"] == {"num_ctx": 16384, "num_predict": 30}
    assert seen[0]["think"] is False
    assert deltas == (["4"] if stream else [])


def test_native_path_refuses_an_answer_built_from_a_truncated_prompt(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen3.5:0.8b:latest",
                "message": {"role": "assistant", "content": "4"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 2050,
                "eval_count": 2,
            },
        )

    _patch(monkeypatch, handler)
    obs = asyncio.run(lp._generate_ollama_native(CONFIG, "ollama", MODEL, LONG, 30))
    assert obs.error == "provider_prompt_truncated" and obs.answer is None
    assert obs.usage is not None and obs.usage.input_tokens == 2050  # usage stays known


def test_native_path_rejects_model_substitution(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "other",
                "message": {"content": "4"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 5,
                "eval_count": 1,
            },
        )

    _patch(monkeypatch, handler)
    obs = asyncio.run(lp._generate_ollama_native(CONFIG, "ollama", MODEL, "hi", 30))
    assert obs.error == "provider_model_substitution_unverified"


def test_eligibility_keeps_tools_cloud_tags_and_non_ollama_on_the_v1_path(monkeypatch):
    plain = [ChatMessage(role="user", content="hi")]
    assert lp._ollama_native_eligible(CONFIG, MODEL, plain, None)
    tool = ToolDefinition.model_validate(
        {"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}
    )
    assert not lp._ollama_native_eligible(CONFIG, MODEL, plain, [tool])
    assert not lp._ollama_native_eligible({**CONFIG, "kind": "lmstudio"}, MODEL, plain, None)
    cloud = MODEL.model_copy(update={"provider_model_id": "gpt-oss:120b-cloud"})
    assert not lp._ollama_native_eligible(CONFIG, cloud, plain, None)
    monkeypatch.setenv("COMPUTEFLOW_OLLAMA_NATIVE", "0")
    assert not lp._ollama_native_eligible(CONFIG, MODEL, plain, None)

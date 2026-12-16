"""Controlled transport-boundary fault proxy for CF-124 provider-adapter studies.

Exercises the unmodified production OpenAI-compatible HTTP path inside
`computeflow.live_provider.generate()` while:
1. Forwarding requests to an upstream backend (either live local Ollama `/api/chat`
   or a deterministic offline fixture handler),
2. Independently recording trusted upstream token usage (`upstream_records`)
   that is NEVER returned to the runtime under test, and
3. Injecting transport-boundary faults (`interrupted_body` raising `httpx.ReadError`
   mid-JSON stream, or `missing_usage` omitting `"usage"` from HTTP 200 JSON)
   according to a deterministic per-call fault schedule.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx

FaultMode = Literal["clean", "interrupted_body", "missing_usage"]


class InterruptedBodyStream(httpx.AsyncByteStream):
    """Yields a truncated JSON response prefix and disconnects with httpx.ReadError."""

    def __init__(self, prefix: bytes = b'{"choices":[{"message":{"content":"partial'):
        self._prefix = prefix

    async def __aiter__(self):
        yield self._prefix
        raise httpx.ReadError("controlled transport body interruption")

    async def aclose(self) -> None:
        return None


@dataclass(frozen=True)
class UpstreamUsageRecord:
    seq: int
    tag: str
    model: str
    max_tokens: int
    fault_mode: FaultMode
    transport_started_monotonic: float
    upstream_finished_monotonic: float
    upstream_elapsed_ms: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    finish_reason: str
    content_chars: int
    reasoning_tokens: int = 0
    overage_extra_tokens: int = 0
    provider_label: str = "upstream"


UpstreamCallable = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
ClassifierCallable = Callable[[dict[str, Any], int], tuple[str, FaultMode]]
HookCallable = Callable[[str, FaultMode, dict[str, Any]], Awaitable[None]]
OverageCallable = Callable[[str, FaultMode, dict[str, Any]], int]


async def openai_https_upstream(
    payload: dict[str, Any],
    *,
    base_url: str,
    api_key: str,
    provider_label: str,
    enable_thinking: bool | None = None,
    timeout_seconds: float = 60.0,
    upstream_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Forward OpenAI `/chat/completions` payload to a real remote HTTPS cloud provider."""
    body = dict(payload)
    body["stream"] = False
    if enable_thinking is not None:
        body["chat_template_kwargs"] = {"enable_thinking": enable_thinking}
    headers = {"Authorization": f"Bearer {api_key}"}
    url = base_url.rstrip("/") + "/chat/completions"
    if upstream_client is not None:
        resp = await upstream_client.post(url, headers=headers, json=body, timeout=timeout_seconds)
    else:
        async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as client:
            resp = await client.post(url, headers=headers, json=body)
    resp.raise_for_status()
    data = resp.json()
    c0 = (data.get("choices") or [{}])[0]
    msg = c0.get("message") or {}
    content = str(msg.get("content") or "")
    raw_u = data.get("usage") or {}
    ptok = int(raw_u.get("prompt_tokens") or 0)
    ctok = int(raw_u.get("completion_tokens") or 0)
    ttok = int(raw_u.get("total_tokens") or (ptok + ctok))
    details = raw_u.get("completion_tokens_details") or {}
    rtok = int(details.get("reasoning_tokens") or 0) if isinstance(details, dict) else 0
    return {
        "model": str(data.get("model") or payload["model"]),
        "content": content,
        "prompt_tokens": ptok,
        "completion_tokens": ctok,
        "total_tokens": ttok,
        "reasoning_tokens": rtok,
        "finish_reason": str(c0.get("finish_reason") or "stop"),
        "provider_label": provider_label,
    }


async def ollama_chat_upstream(
    payload: dict[str, Any],
    *,
    ollama_url: str = "http://127.0.0.1:11434/api/chat",
    timeout_seconds: float = 90.0,
    upstream_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Forward OpenAI `/chat/completions` payload to live local Ollama `/api/chat` (`think=False`)."""
    model = str(payload["model"])
    messages = payload["messages"]
    max_tokens = int(payload.get("max_tokens") or payload.get("max_completion_tokens") or 256)
    ollama_body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {"temperature": 0.0, "num_predict": max_tokens},
    }
    if upstream_client is not None:
        resp = await upstream_client.post(ollama_url, json=ollama_body, timeout=timeout_seconds)
    else:
        async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as client:
            resp = await client.post(ollama_url, json=ollama_body)
    resp.raise_for_status()
    data = resp.json()
    content = str((data.get("message") or {}).get("content") or "")
    prompt_text = "\n".join(str(m.get("content") or "") for m in messages)
    ptok = int(data.get("prompt_eval_count") or max(1, len(prompt_text) // 4))
    ctok = int(data.get("eval_count") or max(1, len(content) // 4))
    done_reason = str(data.get("done_reason") or "stop")
    finish_reason = "length" if done_reason == "length" or ctok >= max_tokens else "stop"
    return {
        "model": model,
        "content": content,
        "prompt_tokens": ptok,
        "completion_tokens": ctok,
        "total_tokens": ptok + ctok,
        "finish_reason": finish_reason,
    }


class ControlledFaultTransport(httpx.AsyncBaseTransport):
    """Transport wrapper recording hidden upstream usage and injecting transport faults."""

    def __init__(
        self,
        *,
        upstream: UpstreamCallable,
        classifier: ClassifierCallable,
        before_upstream: HookCallable | None = None,
        before_response: HookCallable | None = None,
        overage_extra_tokens_fn: OverageCallable | None = None,
    ):
        self._upstream = upstream
        self._classifier = classifier
        self._before_upstream = before_upstream
        self._before_response = before_response
        self._overage_extra_tokens_fn = overage_extra_tokens_fn
        self._seq = 0
        self.upstream_records: list[UpstreamUsageRecord] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raw_body = await request.aread()
        payload = json.loads(raw_body.decode("utf-8"))
        self._seq += 1
        seq = self._seq
        t_start = time.monotonic()
        tag, fault_mode = self._classifier(payload, seq)

        if self._before_upstream is not None:
            await self._before_upstream(tag, fault_mode, payload)

        up = await self._upstream(payload)
        t_end = time.monotonic()

        extra_overage = (
            int(self._overage_extra_tokens_fn(tag, fault_mode, up))
            if self._overage_extra_tokens_fn is not None
            else 0
        )
        ptok = int(up["prompt_tokens"])
        ctok = int(up["completion_tokens"]) + extra_overage
        ttok = ptok + ctok
        max_tokens = int(payload.get("max_tokens") or payload.get("max_completion_tokens") or 0)
        record = UpstreamUsageRecord(
            seq=seq,
            tag=tag,
            model=str(up["model"]),
            max_tokens=max_tokens,
            fault_mode=fault_mode,
            transport_started_monotonic=t_start,
            upstream_finished_monotonic=t_end,
            upstream_elapsed_ms=round((t_end - t_start) * 1000.0, 2),
            prompt_tokens=ptok,
            completion_tokens=ctok,
            total_tokens=ttok,
            finish_reason=str(up["finish_reason"]),
            content_chars=len(str(up.get("content") or "")),
            reasoning_tokens=int(up.get("reasoning_tokens") or 0),
            overage_extra_tokens=extra_overage,
            provider_label=str(up.get("provider_label") or "upstream"),
        )
        self.upstream_records.append(record)

        if self._before_response is not None:
            await self._before_response(tag, fault_mode, up)

        if fault_mode == "interrupted_body":
            return httpx.Response(200, stream=InterruptedBodyStream())

        body_obj: dict[str, Any] = {
            "id": f"cf124-proxy-{seq}",
            "object": "chat.completion",
            "model": up["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": up["content"]},
                    "finish_reason": up["finish_reason"],
                }
            ],
        }
        if fault_mode == "clean":
            body_obj["usage"] = {
                "prompt_tokens": int(up["prompt_tokens"]),
                "completion_tokens": int(up["completion_tokens"]),
                "total_tokens": int(up["total_tokens"]),
            }
        # For `missing_usage`, omit `"usage"` deliberately while returning HTTP 200 JSON.
        return httpx.Response(200, json=body_obj)

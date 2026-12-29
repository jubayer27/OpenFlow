"""Multi-protocol live provider adapters (OpenAI-compatible, Anthropic, Gemini).

One HTTP attempt per admitted 6D reservation; zero hidden retries, strict model
identity checks, and fail-closed unknown-usage handling for both buffered and
reservation-safe SSE streaming calls.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy.orm import Session

from computeflow.connections import (
    LOCAL_KINDS,
    LOCAL_PRESETS,
    PRESETS,
    is_embedding_model,
    is_ollama_cloud_model,
    load_connection,
    validate_endpoint,
)
from computeflow.contracts import (
    ChatMessage,
    ModelDescriptor,
    ToolCall,
    ToolDefinition,
    ToolFunctionCall,
    Usage,
    message_text,
)
from computeflow.generation import current_call_options, current_settings
from computeflow.planner import with_billed_cost
from computeflow.provider import ProviderObservation
from computeflow.storage import ProviderConnectionRow, Store

ANTHROPIC_VERSION = "2023-06-01"
MAX_RESPONSE_BYTES = 2_000_000
# Providers wrap each streamed token in its own JSON event, usually 200 to 400 bytes.
RESPONSE_BYTES_PER_TOKEN = 2_048
OLLAMA_DEFAULT_KEEP_ALIVE = "30m"
_SHARED_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[float, httpx.AsyncClient]
] = weakref.WeakKeyDictionary()


def _response_limit(allowance: int) -> int:
    """Raw bytes to accept for an answer of up to `allowance` tokens, which was already paid for."""
    return MAX_RESPONSE_BYTES + RESPONSE_BYTES_PER_TOKEN * max(0, allowance)


def make_client() -> httpx.AsyncClient:
    seconds = current_settings().http_timeout_seconds
    return httpx.AsyncClient(
        timeout=httpx.Timeout(seconds, connect=min(seconds, 30.0)),
        follow_redirects=False,
        trust_env=False,
        limits=httpx.Limits(
            max_connections=32,
            max_keepalive_connections=16,
            keepalive_expiry=60.0,
        ),
    )


_DEFAULT_MAKE_CLIENT = make_client


@asynccontextmanager
async def _acquire_client():
    """Reuse a persistent keep-alive AsyncClient per event loop unless make_client is patched."""
    if make_client is not _DEFAULT_MAKE_CLIENT:
        async with make_client() as client:
            yield client
        return
    loop = asyncio.get_running_loop()
    timeout_s = float(current_settings().http_timeout_seconds)
    per_loop = _SHARED_CLIENTS.get(loop)
    if per_loop is None:
        per_loop = {}
        _SHARED_CLIENTS[loop] = per_loop
    client = per_loop.get(timeout_s)
    if client is None or client.is_closed:
        client = make_client()
        per_loop[timeout_s] = client
    yield client


async def close_shared_clients() -> None:
    """Close and clear all pooled keep-alive HTTP clients."""
    clients = [c for per_loop in list(_SHARED_CLIENTS.values()) for c in per_loop.values()]
    _SHARED_CLIENTS.clear()
    for client in clients:
        if not client.is_closed:
            await client.aclose()


def detect_streaming_think_starvation(
    accumulated_text: str, allowance: int, *, ratio: float = 0.65
) -> bool:
    """Return True if an unclosed <think> block has already consumed most of the output cap."""
    if allowance < 32 or "<think>" not in accumulated_text or "</think>" in accumulated_text:
        return False
    # Conservative ~3.2 chars/token threshold to spot runaway thinking loops early.
    return len(accumulated_text) >= int(allowance * 3.2 * ratio)


@dataclass
class StreamBudgetGuard:
    """Real-time mid-stream SSE output, reasoning, and tool-argument token guard.

    Enforces a transport-level upper bound without fabricating billing usage: if a
    provider stream crosses `max_output_tokens` (counted via either incremental provider
    usage or conservative char-to-token conversion across visible, reasoning, and
    streamed tool-call JSON deltas), the caller trims/aborts the HTTP stream immediately
    before emitting over-budget chunks while preserving partial output.

    When `preempt_only_unclosed_thinking=True`, preemption triggers ONLY if hidden
    reasoning (or an unclosed `<think>` prefix with zero visible content outside it)
    hits `max_output_tokens`, permitting normal visible generations to continue to
    their full `allowance`.
    """

    max_output_tokens: int
    chars_per_token: float = 3.2
    preempt_only_unclosed_thinking: bool = False
    output_chars: int = 0
    reasoning_chars: int = 0
    tool_args_chars: int = 0
    chunks_seen: int = 0
    reported_output_tokens: int = 0
    preempted: bool = False

    @property
    def total_tracked_chars(self) -> int:
        return self.output_chars + self.reasoning_chars + self.tool_args_chars

    @property
    def max_tracked_chars(self) -> int:
        return max(1, int(self.max_output_tokens * max(0.5, self.chars_per_token)))

    @property
    def estimated_output_tokens(self) -> int:
        tot = self.total_tracked_chars
        char_est = math.ceil(tot / max(0.5, self.chars_per_token)) if tot > 0 else 0
        return max(self.reported_output_tokens, char_est)

    def clip_content_piece(self, content_piece: str) -> str:
        """Trim a visible content delta so adding it cannot push char estimate past max_output_tokens."""
        if not content_piece or self.preempt_only_unclosed_thinking:
            return content_piece
        remaining = max(0, self.max_tracked_chars - self.total_tracked_chars)
        return content_piece[:remaining]

    def observe(
        self,
        *,
        content_piece: str = "",
        reasoning_piece: str = "",
        tool_args_piece: str = "",
        reported_output_tokens: int | None = None,
    ) -> bool:
        self.chunks_seen += 1
        if content_piece:
            self.output_chars += len(content_piece)
        if reasoning_piece:
            self.reasoning_chars += len(reasoning_piece)
        if tool_args_piece:
            self.tool_args_chars += len(tool_args_piece)
        if reported_output_tokens is not None and reported_output_tokens > self.reported_output_tokens:
            self.reported_output_tokens = int(reported_output_tokens)
        if self.preempt_only_unclosed_thinking:
            # Only preempt runaway thinking loops (reasoning deltas accumulated before visible answer).
            if self.output_chars > 0:
                return False
            rsn_tok = (
                math.ceil(self.reasoning_chars / max(0.5, self.chars_per_token))
                if self.reasoning_chars > 0
                else 0
            )
            if rsn_tok >= self.max_output_tokens:
                self.preempted = True
                return True
            return False
        if self.estimated_output_tokens >= self.max_output_tokens:
            self.preempted = True
            return True
        return False


def _safe_reported_model(reported_model: Any, key: str) -> str | None:
    if (
        isinstance(reported_model, str)
        and re.fullmatch(r"[A-Za-z0-9_./:@-]{1,160}", reported_model)
        and (not key or key not in reported_model)
    ):
        return reported_model
    return None


# A provider may answer an alias with the dated version behind it, for example
# gpt-4o-mini -> gpt-4o-mini-2024-07-18 or claude-3-5-haiku-latest -> claude-3-5-haiku-20241022.
_DATED_VERSION = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{8})")
_GEMINI_VERSION = re.compile(r"-\d{3}")


def _same_model(
    reported: Any, requested: str | None, *, local: bool = False, gemini: bool = False
) -> bool:
    """True for the requested model or a pinned version of the requested alias; nothing else."""
    if not isinstance(reported, str) or not requested:
        return False
    if reported == requested:
        return True
    if local:
        return reported.removesuffix(":latest") == requested.removesuffix(":latest")
    base = requested.removesuffix("-latest")
    if not reported.startswith(base):
        return False
    version = reported[len(base):]
    return bool(
        _DATED_VERSION.fullmatch(version) or (gemini and _GEMINI_VERSION.fullmatch(version))
    )


# No connection was opened, so no request left this computer.
NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _unreachable() -> ProviderObservation:
    """The provider never got the request, so its usage is known to be zero."""
    return ProviderObservation(
        None, Usage(input_tokens=0, output_tokens=0), "error", "provider_unreachable"
    )


def _http_error_code(status_code: int) -> str:
    if status_code == 401:
        return "provider_auth_rejected"
    if status_code == 403:
        return "provider_permission_denied"
    if status_code == 429:
        return "provider_rate_limited"
    return f"provider_http_{status_code}"


def _redact(text: str, key: str) -> str:
    return text.replace(key, "[redacted]") if key else text


def normalized_usage(raw: Any, *, accept_usd_cost: bool = False) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    input_tokens, output_tokens = raw.get("prompt_tokens"), raw.get("completion_tokens")
    if any(
        type(n) is not int or n < 0 or n > 2_147_483_647 for n in (input_tokens, output_tokens)
    ):
        return None
    total = raw.get("total_tokens", input_tokens + output_tokens)
    if type(total) is not int or total != input_tokens + output_tokens:
        return None
    details = raw.get("completion_tokens_details") or {}
    reasoning = details.get("reasoning_tokens", 0) if isinstance(details, dict) else 0
    if type(reasoning) is not int or reasoning < 0 or reasoning > output_tokens:
        return None
    prompt_details = raw.get("prompt_tokens_details")
    cached_in = write_in = ext_write_in = None
    if isinstance(prompt_details, dict):
        # CF-168 / CF-174: OpenAI Chat Completions / Responses report billing classes as
        # subsets of prompt_tokens (cached_tokens, cache_write_tokens, cache_write_12h_tokens).
        cached_in = prompt_details.get("cached_tokens")
        write_in = prompt_details.get("cache_write_tokens")
        ext_write_in = prompt_details.get("cache_write_12h_tokens")
        for n in (cached_in, write_in, ext_write_in):
            if n is not None and (type(n) is not int or n < 0):
                return None
        if (
            write_in is not None
            and ext_write_in is not None
            and write_in >= ext_write_in
            and (cached_in or 0) + write_in <= input_tokens
            and (cached_in or 0) + write_in + ext_write_in > input_tokens
        ):
            # When total cache_write_tokens includes 12h tokens, split 30m vs 12h cleanly.
            write_in = write_in - ext_write_in
        if (cached_in or 0) + (write_in or 0) + (ext_write_in or 0) > input_tokens:
            return None
    cost = None
    if accept_usd_cost and raw.get("cost") is not None:
        try:
            dollars = Decimal(str(raw["cost"]))
            if not dollars.is_finite() or dollars < 0 or dollars > Decimal(9223372036854):
                return None
            cost = int((dollars * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
        except (InvalidOperation, ValueError, OverflowError):
            return None
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning,
        reported_cost_micro_usd=cost,
        cached_input_tokens=cached_in,
        cache_write_tokens=write_in,
        extended_cache_write_tokens=ext_write_in,
    )


def _normalized_anthropic_usage(raw: Any) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    in_tok = raw.get("input_tokens")
    out_tok = raw.get("output_tokens")
    has_cache_fields = (
        "cache_creation_input_tokens" in raw
        or "cache_read_input_tokens" in raw
        or "cache_creation" in raw
    )
    cache_create = raw.get("cache_creation_input_tokens", 0)
    cache_read = raw.get("cache_read_input_tokens", 0)
    if any(
        type(n) is not int or n < 0 or n > 2_147_483_647
        for n in (in_tok, out_tok, cache_create, cache_read)
    ):
        return None
    ext_create = None
    cc_detail = raw.get("cache_creation")
    if isinstance(cc_detail, dict) and "ephemeral_1h_input_tokens" in cc_detail:
        e1h = cc_detail.get("ephemeral_1h_input_tokens")
        e5m = cc_detail.get("ephemeral_5m_input_tokens", 0)
        if any(type(n) is not int or n < 0 or n > 2_147_483_647 for n in (e1h, e5m)):
            return None
        if cache_create == 0 and (e1h + e5m) > 0:
            cache_create = e5m
            ext_create = e1h
        elif e1h <= cache_create:
            cache_create = cache_create - e1h
            ext_create = e1h
        else:
            return None
    total_in = in_tok + cache_create + (ext_create or 0) + cache_read
    if total_in > 2_147_483_647:
        return None
    return Usage(
        input_tokens=total_in,
        output_tokens=out_tok,
        reasoning_tokens=0,
        cached_input_tokens=cache_read if has_cache_fields else None,
        cache_write_tokens=cache_create if has_cache_fields else None,
        extended_cache_write_tokens=ext_create,
    )


def _normalized_gemini_usage(raw: Any) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    in_tok = raw.get("promptTokenCount")
    cand_tok = raw.get("candidatesTokenCount", 0)
    thoughts_tok = raw.get("thoughtsTokenCount", 0)
    cached_tok = raw.get("cachedContentTokenCount")
    if any(
        type(n) is not int or n < 0 or n > 2_147_483_647 for n in (in_tok, cand_tok, thoughts_tok)
    ):
        return None
    if cached_tok is not None and (type(cached_tok) is not int or cached_tok < 0 or cached_tok > in_tok):
        return None
    # OpenFlow contract: output_tokens includes reasoning_tokens.
    out_tok = cand_tok + thoughts_tok
    return Usage(
        input_tokens=in_tok,
        output_tokens=out_tok,
        reasoning_tokens=thoughts_tok,
        cached_input_tokens=cached_tok,
    )


def _serialize_openai_messages(
    prompt: str, messages: list[ChatMessage] | None
) -> list[dict[str, Any]]:
    if messages is None:
        return [{"role": "user", "content": prompt}]
    out: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg.content, str) and msg.tool_calls is None and msg.tool_call_id is None:
            out.append({"role": msg.role, "content": msg.content})
            continue
        item: dict[str, Any] = {"role": msg.role}
        if isinstance(msg.content, list):
            parts = []
            for p in msg.content:
                if p.type == "text":
                    parts.append({"type": "text", "text": p.text})
                elif p.image_url is not None:
                    parts.append(
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": p.image_url.url,
                                "detail": p.image_url.detail,
                            },
                        }
                    )
            item["content"] = parts
        elif msg.content is not None:
            item["content"] = msg.content
        if msg.tool_calls is not None:
            item["tool_calls"] = [tc.model_dump() for tc in msg.tool_calls]
        if msg.tool_call_id is not None:
            item["tool_call_id"] = msg.tool_call_id
        out.append(item)
    return out


def _parse_openai_tool_calls(raw_calls: Any, key: str) -> tuple[ToolCall, ...]:
    if not isinstance(raw_calls, list):
        return ()
    parsed: list[ToolCall] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            continue
        fn = item.get("function")
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
            continue
        args = fn.get("arguments", "{}")
        if not isinstance(args, str):
            args = json.dumps(args)
        parsed.append(
            ToolCall(
                id=str(item.get("id") or f"call_{idx}"),
                function=ToolFunctionCall(name=fn["name"], arguments=_redact(args, key)),
            )
        )
    return tuple(parsed)


def _parse_data_uri(uri: str) -> tuple[str, str] | None:
    match = re.match(r"^data:(image/(?:png|jpeg|jpg|webp|gif));base64,(.+)$", uri, re.DOTALL)
    if not match:
        return None
    mime = "image/jpeg" if match.group(1) == "image/jpg" else match.group(1)
    return mime, re.sub(r"\s+", "", match.group(2))


async def _generate_openai_compatible(
    config: dict[str, Any],
    key: str,
    model: ModelDescriptor,
    prompt: str,
    allowance: int,
    *,
    messages: list[ChatMessage] | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: str | None = None,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    preempt_at_token_budget: int | None = None,
    preempt_chars_per_token: float = 3.2,
    preempt_only_unclosed_thinking: bool = False,
    ollama_reasoning_effort: str | None = None,
) -> ProviderObservation:
    payload: dict[str, Any] = {
        "model": model.provider_model_id,
        "messages": _serialize_openai_messages(prompt, messages),
        "stream": bool(stream),
        model.token_parameter: allowance,
    }
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if tools:
        payload["tools"] = [t.model_dump() for t in tools]
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
    if (model.provider_model_id or "").startswith("nvidia/nemotron-3"):
        payload.update(temperature=1.0, top_p=0.95)
    settings = current_settings()
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    if settings.top_p is not None:
        payload["top_p"] = settings.top_p
    if settings.enable_thinking is not None:
        if not (model.provider_model_id or "").startswith("nvidia/nemotron-3"):
            return ProviderObservation(None, None, "error", "unsupported_thinking_configuration")
        payload["chat_template_kwargs"] = {"enable_thinking": settings.enable_thinking}
    call = current_call_options()
    if call.temperature is not None:
        payload["temperature"] = call.temperature
    if call.top_p is not None:
        payload["top_p"] = call.top_p
    if call.stop:
        payload["stop"] = list(call.stop)
    if call.response_format is not None:
        payload["response_format"] = call.response_format.model_dump(exclude_none=True)
    if tools and call.named_tool is not None:
        payload["tool_choice"] = call.named_tool.model_dump()
    if config["kind"] == "openrouter":
        payload["provider"] = {"allow_fallbacks": False, "require_parameters": True}
    if config.get("kind") == "ollama":
        payload["keep_alive"] = OLLAMA_DEFAULT_KEEP_ALIVE
        if ollama_reasoning_effort is not None:
            payload["reasoning_effort"] = ollama_reasoning_effort

    # OpenAI's tiers have different prices. Without this field the project's own default applies.
    checks_tier = urlsplit(config["base_url"]).hostname == "api.openai.com"
    if checks_tier:
        payload["service_tier"] = "default"

    usage = None
    is_local = config.get("kind") in LOCAL_KINDS
    try:
        async with (
            _acquire_client() as client,
            client.stream(
                "POST",
                config["base_url"] + "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            ) as response,
        ):
            if response.status_code != 200:
                return ProviderObservation(None, None, "error", _http_error_code(response.status_code))

            if stream:
                chunks: list[str] = []
                tool_buf: dict[int, dict[str, str]] = {}
                reported_model: str | None = None
                finish: str | None = None
                saw_done = False
                other_tier = False
                total_bytes = 0
                guard = (
                    StreamBudgetGuard(
                        max_output_tokens=preempt_at_token_budget,
                        chars_per_token=preempt_chars_per_token,
                        preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
                    )
                    if preempt_at_token_budget is not None and preempt_at_token_budget >= 1
                    else None
                )
                async for line in response.aiter_lines():
                    total_bytes += len(line.encode("utf-8"))
                    if total_bytes > _response_limit(allowance):
                        return ProviderObservation(None, None, "error", "provider_response_too_large")
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    raw_data = stripped[5:].strip()
                    if raw_data == "[DONE]":
                        saw_done = True
                        break
                    ev = json.loads(raw_data)
                    if isinstance(ev.get("model"), str):
                        reported_model = ev["model"]
                    if checks_tier and ev.get("service_tier") not in (None, "default"):
                        other_tier = True
                    if ev.get("usage") is not None:
                        usage = normalized_usage(
                            ev["usage"], accept_usd_cost=config["kind"] == "openrouter"
                        )
                    if other_tier:
                        usage = None  # billed at a price this model does not have
                    choices = ev.get("choices") or []
                    if choices and isinstance(choices[0], dict):
                        c0 = choices[0]
                        if c0.get("finish_reason"):
                            finish = str(c0["finish_reason"])
                        delta = c0.get("delta") or {}
                        piece = delta.get("content")
                        reasoning_piece = delta.get("reasoning_content") or delta.get("reasoning")
                        safe_piece = ""
                        if isinstance(piece, str) and piece:
                            raw_safe = _redact(piece, key)
                            safe_piece = guard.clip_content_piece(raw_safe) if guard is not None else raw_safe
                            if safe_piece:
                                chunks.append(safe_piece)
                                if on_delta is not None:
                                    await on_delta(safe_piece)
                        tool_delta_chars: list[str] = []
                        for tc in delta.get("tool_calls") or []:
                            if not isinstance(tc, dict):
                                continue
                            idx = int(tc.get("index", 0))
                            entry = tool_buf.setdefault(idx, {"id": f"call_{idx}", "name": "", "arguments": ""})
                            if tc.get("id"):
                                entry["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                nm = str(fn["name"])
                                entry["name"] += nm
                                tool_delta_chars.append(nm)
                            if fn.get("arguments"):
                                ag = str(fn["arguments"])
                                entry["arguments"] += ag
                                tool_delta_chars.append(ag)
                        if guard is not None and guard.observe(
                            content_piece=safe_piece,
                            reasoning_piece=reasoning_piece if isinstance(reasoning_piece, str) else "",
                            tool_args_piece="".join(tool_delta_chars),
                            reported_output_tokens=usage.output_tokens if usage is not None else None,
                        ):
                            break
                    elif guard is not None and usage is not None and guard.observe(
                        reported_output_tokens=usage.output_tokens
                    ):
                        break
                safe_model = _safe_reported_model(reported_model, key)
                if not _same_model(reported_model, model.provider_model_id, local=is_local):
                    return ProviderObservation(
                        None, None, "error", "provider_model_substitution_unverified", safe_model
                    )
                parsed_tools = tuple(
                    ToolCall(
                        id=entry["id"],
                        function=ToolFunctionCall(
                            name=entry["name"], arguments=_redact(entry["arguments"] or "{}", key)
                        ),
                    )
                    for _, entry in sorted(tool_buf.items())
                    if entry["name"]
                )
                joined = "".join(chunks) if chunks else None
                if guard is not None and guard.preempted:
                    return ProviderObservation(
                        joined,
                        # Counts sent before the finish are running totals, not final usage.
                        usage if finish is not None else None,
                        "length",
                        error="stream_preempted_budget_cap",
                        reported_model_id=safe_model,
                        tool_calls=parsed_tools,
                    )
                if finish is None and not saw_done:
                    return ProviderObservation(
                        None, None, "error", "provider_stream_incomplete", safe_model
                    )
                finish_norm = finish or ("tool_calls" if parsed_tools else "stop")
                if finish_norm not in ("stop", "length", "tool_calls"):
                    return ProviderObservation(None, usage, "error", "unsupported_provider_response")
                return ProviderObservation(
                    joined,
                    usage,
                    finish_norm,
                    reported_model_id=safe_model,
                    tool_calls=parsed_tools,
                )

            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _response_limit(allowance):
                    return ProviderObservation(None, None, "error", "provider_response_too_large")
        data = json.loads(body)
        usage = normalized_usage(data.get("usage"), accept_usd_cost=config["kind"] == "openrouter")
        if checks_tier and data.get("service_tier") not in (None, "default"):
            usage = None  # billed at a price this model does not have
        if usage is None and is_local:
            p_eval = data.get("prompt_eval_count")
            c_eval = data.get("eval_count")
            if isinstance(p_eval, int) and isinstance(c_eval, int) and p_eval >= 0 and c_eval >= 0:
                usage = Usage(input_tokens=p_eval, output_tokens=c_eval, reasoning_tokens=0)
        reported_model = data.get("model")
        safe_model = _safe_reported_model(reported_model, key)
        if not _same_model(reported_model, model.provider_model_id, local=is_local):
            return ProviderObservation(
                None, None, "error", "provider_model_substitution_unverified", safe_model
            )
        choices = data["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        msg_obj = choice["message"]
        answer = msg_obj.get("content")
        finish = choice.get("finish_reason")
        parsed_tools = _parse_openai_tool_calls(msg_obj.get("tool_calls"), key)
        if parsed_tools and finish in ("tool_calls", "stop"):
            return ProviderObservation(
                _redact(answer, key) if isinstance(answer, str) else None,
                usage,
                "tool_calls",
                reported_model_id=safe_model,
                tool_calls=parsed_tools,
            )
        if answer is None and finish == "length":
            return ProviderObservation(None, usage, "length")
        if not isinstance(answer, str) or finish not in ("stop", "length"):
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        return ProviderObservation(
            _redact(answer, key), usage, finish, reported_model_id=safe_model
        )
    except NOT_SENT:
        return _unreachable()
    except httpx.TimeoutException:
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return ProviderObservation(None, usage, "error", "provider_response_or_transport_error")


async def _generate_anthropic(
    config: dict[str, Any],
    key: str,
    model: ModelDescriptor,
    prompt: str,
    allowance: int,
    *,
    messages: list[ChatMessage] | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: str | None = None,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    preempt_at_token_budget: int | None = None,
    preempt_chars_per_token: float = 3.2,
    preempt_only_unclosed_thinking: bool = False,
) -> ProviderObservation:
    system_parts: list[str] = []
    anth_messages: list[dict[str, Any]] = []
    source = messages if messages is not None else [ChatMessage(role="user", content=prompt)]
    for msg in source:
        if msg.role == "system":
            system_parts.append(message_text(msg))
            continue
        if msg.role == "tool":
            anth_messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg.tool_call_id or "tool_call",
                            "content": message_text(msg),
                        }
                    ],
                }
            )
            continue
        blocks: list[dict[str, Any]] = []
        if isinstance(msg.content, str):
            blocks.append({"type": "text", "text": msg.content})
        elif isinstance(msg.content, list):
            for part in msg.content:
                if part.type == "text" and part.text:
                    blocks.append({"type": "text", "text": part.text})
                elif part.type == "image_url" and part.image_url is not None:
                    parsed_uri = _parse_data_uri(part.image_url.url)
                    if parsed_uri is not None:
                        mime, b64 = parsed_uri
                        blocks.append(
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": mime, "data": b64},
                            }
                        )
                    else:
                        blocks.append(
                            {
                                "type": "image",
                                "source": {"type": "url", "url": part.image_url.url},
                            }
                        )
        if msg.tool_calls:
            for tc in msg.tool_calls:
                try:
                    tool_input = json.loads(tc.function.arguments or "{}")
                except ValueError:
                    tool_input = {"raw": tc.function.arguments}
                blocks.append(
                    {"type": "tool_use", "id": tc.id, "name": tc.function.name, "input": tool_input}
                )
        anth_messages.append({"role": msg.role, "content": blocks})

    payload: dict[str, Any] = {
        "model": model.provider_model_id,
        "max_tokens": allowance,
        "messages": anth_messages,
        "stream": bool(stream),
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if tools:
        payload["tools"] = [
            {
                "name": t.function.name,
                "description": t.function.description,
                "input_schema": t.function.parameters,
            }
            for t in tools
        ]
        if tool_choice == "required":
            payload["tool_choice"] = {"type": "any"}
        elif tool_choice in ("auto", "none"):
            payload["tool_choice"] = {"type": tool_choice}
    call = current_call_options()
    if call.temperature is not None:
        payload["temperature"] = call.temperature
    if call.top_p is not None:
        payload["top_p"] = call.top_p
    if call.stop:
        payload["stop_sequences"] = list(call.stop)
    if tools and call.named_tool is not None:
        payload["tool_choice"] = {"type": "tool", "name": call.named_tool.function.name}

    headers = {
        "x-api-key": key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    usage = None
    try:
        async with (
            _acquire_client() as client,
            client.stream("POST", config["base_url"] + "/messages", headers=headers, json=payload) as response,
        ):
            if response.status_code != 200:
                return ProviderObservation(None, None, "error", _http_error_code(response.status_code))

            if stream:
                chunks: list[str] = []
                tool_buf: dict[int, dict[str, str]] = {}
                reported_model: str | None = None
                stop_reason: str | None = None
                final_usage = False
                stream_failed = False
                in_tok: int | None = None
                out_tok: int | None = None
                cache_create_tok = 0
                cache_read_tok = 0
                total_bytes = 0
                guard = (
                    StreamBudgetGuard(
                        max_output_tokens=preempt_at_token_budget,
                        chars_per_token=preempt_chars_per_token,
                        preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
                    )
                    if preempt_at_token_budget is not None and preempt_at_token_budget >= 1
                    else None
                )
                async for line in response.aiter_lines():
                    total_bytes += len(line.encode("utf-8"))
                    if total_bytes > _response_limit(allowance):
                        return ProviderObservation(None, None, "error", "provider_response_too_large")
                    stripped = line.strip()
                    if not stripped.startswith("data:"):
                        continue
                    ev = json.loads(stripped[5:].strip())
                    etype = ev.get("type")
                    if etype == "message_start":
                        msg_ev = ev.get("message") or {}
                        reported_model = msg_ev.get("model")
                        u = msg_ev.get("usage") or {}
                        if isinstance(u.get("input_tokens"), int):
                            in_tok = u["input_tokens"]
                        if isinstance(u.get("output_tokens"), int):
                            out_tok = u["output_tokens"]
                        if isinstance(u.get("cache_creation_input_tokens"), int):
                            cache_create_tok = u["cache_creation_input_tokens"]
                        if isinstance(u.get("cache_read_input_tokens"), int):
                            cache_read_tok = u["cache_read_input_tokens"]
                    elif etype == "content_block_start":
                        idx = int(ev.get("index", 0))
                        blk = ev.get("content_block") or {}
                        if blk.get("type") == "tool_use":
                            tool_buf[idx] = {
                                "id": str(blk.get("id") or f"toolu_{idx}"),
                                "name": str(blk.get("name") or ""),
                                "arguments": "",
                            }
                    elif etype == "content_block_delta":
                        idx = int(ev.get("index", 0))
                        delta = ev.get("delta") or {}
                        if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                            raw_piece = _redact(delta["text"], key)
                            piece = guard.clip_content_piece(raw_piece) if guard is not None else raw_piece
                            if piece:
                                chunks.append(piece)
                                if on_delta is not None:
                                    await on_delta(piece)
                            if guard is not None and guard.observe(content_piece=piece):
                                break
                        elif delta.get("type") == "thinking_delta" and isinstance(
                            delta.get("thinking"), str
                        ):
                            if guard is not None and guard.observe(
                                reasoning_piece=delta["thinking"]
                            ):
                                break
                        elif delta.get("type") == "input_json_delta" and idx in tool_buf:
                            pjson = str(delta.get("partial_json", ""))
                            tool_buf[idx]["arguments"] += pjson
                            if guard is not None and guard.observe(tool_args_piece=pjson):
                                break
                    elif etype == "error":
                        stream_failed = True
                        break
                    elif etype == "message_delta":
                        d = ev.get("delta") or {}
                        if d.get("stop_reason"):
                            stop_reason = str(d["stop_reason"])
                        u = ev.get("usage") or {}
                        if isinstance(u.get("output_tokens"), int):
                            out_tok = u["output_tokens"]
                            final_usage = True
                            if guard is not None and guard.observe(reported_output_tokens=out_tok):
                                break
                # message_start carries only a starting output count; message_delta has the total.
                if final_usage and in_tok is not None and out_tok is not None:
                    usage = _normalized_anthropic_usage(
                        {
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "cache_creation_input_tokens": cache_create_tok,
                            "cache_read_input_tokens": cache_read_tok,
                        }
                    )
                safe_model = _safe_reported_model(reported_model, key)
                if stream_failed:
                    return ProviderObservation(
                        None, None, "error", "provider_stream_error", safe_model
                    )
                if not _same_model(reported_model, model.provider_model_id):
                    return ProviderObservation(
                        None, None, "error", "provider_model_substitution_unverified", safe_model
                    )
                parsed_tools = tuple(
                    ToolCall(
                        id=entry["id"],
                        function=ToolFunctionCall(
                            name=entry["name"], arguments=_redact(entry["arguments"] or "{}", key)
                        ),
                    )
                    for _, entry in sorted(tool_buf.items())
                    if entry["name"]
                )
                if guard is not None and guard.preempted:
                    return ProviderObservation(
                        "".join(chunks) if chunks else None,
                        None,
                        "length",
                        error="stream_preempted_budget_cap",
                        reported_model_id=safe_model,
                        tool_calls=parsed_tools,
                    )
                finish_map = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "tool_use": "tool_calls"}
                if stop_reason is None:
                    return ProviderObservation(
                        None, None, "error", "provider_stream_incomplete", safe_model
                    )
                finish_norm = finish_map.get(stop_reason)
                if finish_norm is None:
                    return ProviderObservation(
                        None, usage, "error", "unsupported_provider_response", safe_model
                    )
                return ProviderObservation(
                    "".join(chunks) if chunks else None,
                    usage,
                    finish_norm,
                    reported_model_id=safe_model,
                    tool_calls=parsed_tools,
                )

            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _response_limit(allowance):
                    return ProviderObservation(None, None, "error", "provider_response_too_large")
        data = json.loads(body)
        usage = _normalized_anthropic_usage(data.get("usage"))
        reported_model = data.get("model")
        safe_model = _safe_reported_model(reported_model, key)
        if not _same_model(reported_model, model.provider_model_id):
            return ProviderObservation(
                None, None, "error", "provider_model_substitution_unverified", safe_model
            )
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for blk in data.get("content") or []:
            if not isinstance(blk, dict):
                continue
            if blk.get("type") == "text" and isinstance(blk.get("text"), str):
                text_parts.append(_redact(blk["text"], key))
            elif blk.get("type") == "tool_use" and isinstance(blk.get("name"), str):
                tool_calls.append(
                    ToolCall(
                        id=str(blk.get("id") or f"toolu_{len(tool_calls)}"),
                        function=ToolFunctionCall(
                            name=blk["name"],
                            arguments=_redact(json.dumps(blk.get("input") or {}), key),
                        ),
                    )
                )
        stop_reason = data.get("stop_reason")
        finish_map = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "tool_use": "tool_calls"}
        finish = finish_map.get(stop_reason)
        if finish is None:
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        return ProviderObservation(
            "".join(text_parts) if text_parts else None,
            usage,
            finish,
            reported_model_id=safe_model,
            tool_calls=tuple(tool_calls),
        )
    except NOT_SENT:
        return _unreachable()
    except httpx.TimeoutException:
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return ProviderObservation(None, usage, "error", "provider_response_or_transport_error")


# Gemini 3 and later refuse the next request unless each function call comes back with the
# signature it was sent with. OpenAI-style tool calls have no field for it, so it is kept here
# under the call's ID. After a restart, Google's documented stand-in value is sent instead.
# https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures
GEMINI_SIGNATURE_UNKNOWN = "skip_thought_signature_validator"
_MAX_GEMINI_SIGNATURES = 2_048
_gemini_signatures: OrderedDict[str, str] = OrderedDict()


def _gemini_tool_call(part: dict[str, Any], key: str) -> ToolCall:
    """A function call with an ID that stays unique across the turns of a conversation."""
    call = part["functionCall"]
    call_id = f"gem_call_{uuid4().hex}"
    signature = part.get("thoughtSignature")
    # A parallel call without a signature is normal, and it must go back without one too.
    _gemini_signatures[call_id] = signature if isinstance(signature, str) else ""
    while len(_gemini_signatures) > _MAX_GEMINI_SIGNATURES:
        _gemini_signatures.popitem(last=False)
    return ToolCall(
        id=call_id,
        function=ToolFunctionCall(
            name=str(call["name"]), arguments=_redact(json.dumps(call.get("args") or {}), key)
        ),
    )


async def _generate_gemini(
    config: dict[str, Any],
    key: str,
    model: ModelDescriptor,
    prompt: str,
    allowance: int,
    *,
    messages: list[ChatMessage] | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: str | None = None,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    preempt_at_token_budget: int | None = None,
    preempt_chars_per_token: float = 3.2,
    preempt_only_unclosed_thinking: bool = False,
) -> ProviderObservation:
    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []
    tool_names: dict[str, str] = {}
    answering_tools = False
    source = messages if messages is not None else [ChatMessage(role="user", content=prompt)]
    for msg in source:
        if msg.role == "system":
            system_parts.append({"text": message_text(msg)})
            continue
        if msg.role == "tool":
            call_id = msg.tool_call_id or "tool"
            result = {
                "functionResponse": {
                    "name": tool_names.get(call_id, call_id),
                    "response": {"content": message_text(msg)},
                }
            }
            # Gemini expects the results of parallel calls together in one turn.
            if answering_tools:
                contents[-1]["parts"].append(result)
            else:
                contents.append({"role": "user", "parts": [result]})
            answering_tools = True
            continue
        answering_tools = False
        role = "model" if msg.role == "assistant" else "user"
        parts: list[dict[str, Any]] = []
        if isinstance(msg.content, str):
            parts.append({"text": msg.content})
        elif isinstance(msg.content, list):
            for p in msg.content:
                if p.type == "text" and p.text:
                    parts.append({"text": p.text})
                elif p.type == "image_url" and p.image_url is not None:
                    parsed_uri = _parse_data_uri(p.image_url.url)
                    if parsed_uri is not None:
                        mime, b64 = parsed_uri
                        parts.append({"inlineData": {"mimeType": mime, "data": b64}})
                    else:
                        parts.append({"fileData": {"mimeType": "image/png", "fileUri": p.image_url.url}})
        if msg.tool_calls:
            for position, tc in enumerate(msg.tool_calls):
                tool_names[tc.id] = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments or "{}")
                except ValueError:
                    fn_args = {"raw": tc.function.arguments}
                part = {"functionCall": {"name": tc.function.name, "args": fn_args}}
                # Only the first call of a step must carry a signature.
                unknown = "" if position else GEMINI_SIGNATURE_UNKNOWN
                if signature := _gemini_signatures.get(tc.id, unknown):
                    part["thoughtSignature"] = signature
                parts.append(part)
        contents.append({"role": role, "parts": parts})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": allowance},
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    if tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t.function.name,
                        "description": t.function.description,
                        "parameters": t.function.parameters,
                    }
                    for t in tools
                ]
            }
        ]
        if tool_choice == "required":
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        elif tool_choice == "none":
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
    call = current_call_options()
    if call.temperature is not None:
        payload["generationConfig"]["temperature"] = call.temperature
    if call.top_p is not None:
        payload["generationConfig"]["topP"] = call.top_p
    if call.stop:
        payload["generationConfig"]["stopSequences"] = list(call.stop)
    if call.response_format is not None and call.response_format.type == "json_object":
        payload["generationConfig"]["responseMimeType"] = "application/json"
    if tools and call.named_tool is not None:
        payload["toolConfig"] = {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": [call.named_tool.function.name],
            }
        }

    model_path = (model.provider_model_id or "").removeprefix("models/")
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    url = f"{config['base_url']}/models/{model_path}:{action}"
    headers = {"x-goog-api-key": key, "content-type": "application/json"}
    usage = None
    try:
        async with (
            _acquire_client() as client,
            client.stream("POST", url, headers=headers, json=payload) as response,
        ):
            if response.status_code != 200:
                return ProviderObservation(None, None, "error", _http_error_code(response.status_code))

            if stream:
                chunks: list[str] = []
                tool_calls: list[ToolCall] = []
                reported_model: str | None = None
                raw_finish: str | None = None
                stream_failed = False
                total_bytes = 0
                guard = (
                    StreamBudgetGuard(
                        max_output_tokens=preempt_at_token_budget,
                        chars_per_token=preempt_chars_per_token,
                        preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
                    )
                    if preempt_at_token_budget is not None and preempt_at_token_budget >= 1
                    else None
                )
                async for line in response.aiter_lines():
                    total_bytes += len(line.encode("utf-8"))
                    if total_bytes > _response_limit(allowance):
                        return ProviderObservation(None, None, "error", "provider_response_too_large")
                    stripped = line.strip()
                    if not stripped.startswith("data:"):
                        continue
                    ev = json.loads(stripped[5:].strip())
                    if ev.get("error"):
                        stream_failed = True
                        break
                    if isinstance(ev.get("modelVersion"), str):
                        reported_model = ev["modelVersion"]
                    if ev.get("usageMetadata"):
                        usage = _normalized_gemini_usage(ev["usageMetadata"])
                    if (ev.get("promptFeedback") or {}).get("blockReason"):
                        raw_finish = "PROMPT_BLOCKED"
                    preempt_now = False
                    for cand in ev.get("candidates") or []:
                        if cand.get("finishReason"):
                            raw_finish = str(cand["finishReason"])
                        content_obj = cand.get("content") or {}
                        for p in content_obj.get("parts") or []:
                            if isinstance(p.get("text"), str) and p["text"]:
                                raw_piece = _redact(p["text"], key)
                                piece = guard.clip_content_piece(raw_piece) if guard is not None else raw_piece
                                if piece:
                                    chunks.append(piece)
                                    if on_delta is not None:
                                        await on_delta(piece)
                                if guard is not None and guard.observe(
                                    content_piece=piece,
                                    reported_output_tokens=usage.output_tokens if usage else None,
                                ):
                                    preempt_now = True
                                    break
                            elif isinstance(p.get("functionCall"), dict):
                                tool_call = _gemini_tool_call(p, key)
                                tool_calls.append(tool_call)
                                if guard is not None and guard.observe(
                                    tool_args_piece=tool_call.function.name
                                    + tool_call.function.arguments,
                                    reported_output_tokens=usage.output_tokens if usage else None,
                                ):
                                    preempt_now = True
                                    break
                        if preempt_now:
                            break
                    if preempt_now or (
                        guard is not None
                        and usage is not None
                        and guard.observe(reported_output_tokens=usage.output_tokens)
                    ):
                        break
                safe_model = _safe_reported_model(reported_model, key)
                if stream_failed:
                    return ProviderObservation(
                        None, None, "error", "provider_stream_error", safe_model
                    )
                if reported_model is not None and not _same_model(
                    reported_model, model_path, gemini=True
                ):
                    return ProviderObservation(
                        None, None, "error", "provider_model_substitution_unverified", safe_model
                    )
                if guard is not None and guard.preempted:
                    return ProviderObservation(
                        "".join(chunks) if chunks else None,
                        # Counts sent before the finish are running totals, not final usage.
                        usage if raw_finish is not None else None,
                        "length",
                        error="stream_preempted_budget_cap",
                        reported_model_id=safe_model,
                        tool_calls=tuple(tool_calls),
                    )
                if raw_finish is None:
                    return ProviderObservation(
                        None, None, "error", "provider_stream_incomplete", safe_model
                    )
                if raw_finish not in ("STOP", "MAX_TOKENS"):
                    return ProviderObservation(
                        None, usage, "error", "unsupported_provider_response", safe_model
                    )
                finish = (
                    "tool_calls" if tool_calls else "length" if raw_finish == "MAX_TOKENS" else "stop"
                )
                return ProviderObservation(
                    "".join(chunks) if chunks else None,
                    usage,
                    finish,
                    reported_model_id=safe_model,
                    tool_calls=tuple(tool_calls),
                )

            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _response_limit(allowance):
                    return ProviderObservation(None, None, "error", "provider_response_too_large")
        data = json.loads(body)
        usage = _normalized_gemini_usage(data.get("usageMetadata"))
        candidates = data.get("candidates") or []
        if not isinstance(candidates, list) or not candidates:
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        cand = candidates[0]
        raw_finish = cand.get("finishReason", "STOP")
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for p in (cand.get("content") or {}).get("parts") or []:
            if isinstance(p.get("text"), str):
                text_parts.append(_redact(p["text"], key))
            elif isinstance(p.get("functionCall"), dict):
                tool_calls.append(_gemini_tool_call(p, key))
        if tool_calls:
            finish = "tool_calls"
        elif raw_finish == "MAX_TOKENS":
            finish = "length"
        elif raw_finish in ("STOP", None):
            finish = "stop"
        else:
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        reported = data.get("modelVersion") or model.provider_model_id
        return ProviderObservation(
            "".join(text_parts) if text_parts else None,
            usage,
            finish,
            reported_model_id=_safe_reported_model(reported, key),
            tool_calls=tuple(tool_calls),
        )
    except NOT_SENT:
        return _unreachable()
    except httpx.TimeoutException:
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return ProviderObservation(None, usage, "error", "provider_response_or_transport_error")


# --- CF-163: Ollama native /api/chat path with need-sized context window -------------------
# Ollama's OpenAI-compatible /v1 endpoint ignores options.num_ctx and runs at the server
# default context (4096 on Ollama 0.35.0), silently dropping the front of longer prompts
# (observed 2026-12-09: a ~6k-token prompt reported prompt_eval_count=2050). The native
# endpoint honours options.num_ctx, so plain-text local turns go there with a window sized
# to the request; tool and image turns keep the /v1 path and get truncation detection.
OLLAMA_NUM_CTX_BUCKETS = (4096, 8192, 16384, 32768, 65536, 131072)
# Lower-bound chars-per-token for the truncation check: generous so that unusually
# compressible text cannot produce a false alarm.
TRUNCATION_CHARS_PER_TOKEN_LOWER_BOUND = 6.0
TRUNCATION_REPORTED_RATIO = 0.75
TRUNCATION_MIN_ESTIMATED_TOKENS = 1024


def ollama_native_enabled() -> bool:
    return os.environ.get("COMPUTEFLOW_OLLAMA_NATIVE", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _prompt_chars(prompt: str, messages: list[ChatMessage] | None) -> int:
    if messages is None:
        return len(prompt)
    return sum(len(message_text(m)) for m in messages)


def _prompt_bytes(prompt: str, messages: list[ChatMessage] | None) -> int:
    texts = [prompt] if messages is None else [message_text(m) for m in messages]
    return sum(len(text.encode("utf-8", "replace")) for text in texts)


def ollama_num_ctx(prompt_chars: int, allowance: int, context_limit: int) -> int:
    """Smallest bucket that fits a conservative prompt estimate plus the output allowance."""
    need = math.ceil(prompt_chars / 3.0) + max(0, int(allowance)) + 256
    limit = max(OLLAMA_NUM_CTX_BUCKETS[0], int(context_limit))
    for bucket in OLLAMA_NUM_CTX_BUCKETS:
        if bucket >= need:
            return min(bucket, limit)
    return limit


def prompt_truncation_suspected(prompt_chars: int, usage: Usage | None) -> bool:
    """True when the provider reports far fewer prompt tokens than the text can hold."""
    if usage is None:
        return False
    floor_tokens = prompt_chars / TRUNCATION_CHARS_PER_TOKEN_LOWER_BOUND
    if floor_tokens < TRUNCATION_MIN_ESTIMATED_TOKENS:
        return False
    return usage.input_tokens < floor_tokens * TRUNCATION_REPORTED_RATIO


def _ollama_native_eligible(
    config: dict[str, Any],
    model: ModelDescriptor,
    messages: list[ChatMessage] | None,
    tools: list[ToolDefinition] | None,
) -> bool:
    if config.get("kind") != "ollama" or tools or not ollama_native_enabled():
        return False
    if is_ollama_cloud_model(model.provider_model_id or ""):
        return False
    if not str(config.get("base_url", "")).rstrip("/").endswith("/v1"):
        return False
    for m in messages or []:
        if not isinstance(m.content, str) or m.tool_calls is not None or m.tool_call_id is not None:
            return False
        if m.role not in ("system", "user", "assistant"):
            return False
    return True


def _ollama_usage(ev: dict[str, Any]) -> Usage | None:
    p_eval, c_eval = ev.get("prompt_eval_count"), ev.get("eval_count")
    if isinstance(p_eval, int) and isinstance(c_eval, int) and p_eval >= 0 and c_eval >= 0:
        return Usage(input_tokens=p_eval, output_tokens=c_eval, reasoning_tokens=0)
    return None


async def _generate_ollama_native(
    config: dict[str, Any],
    key: str,
    model: ModelDescriptor,
    prompt: str,
    allowance: int,
    *,
    messages: list[ChatMessage] | None = None,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    preempt_at_token_budget: int | None = None,
    preempt_chars_per_token: float = 3.2,
    preempt_only_unclosed_thinking: bool = False,
    ollama_reasoning_effort: str | None = None,
) -> ProviderObservation:
    settings = current_settings()
    if settings.enable_thinking is not None:
        return ProviderObservation(None, None, "error", "unsupported_thinking_configuration")
    prompt_chars = _prompt_chars(prompt, messages)
    options: dict[str, Any] = {
        # Bytes, not characters: scripts such as Chinese need about one token per character.
        "num_ctx": ollama_num_ctx(_prompt_bytes(prompt, messages), allowance, model.context_limit),
        "num_predict": int(allowance),
    }
    if settings.temperature is not None:
        options["temperature"] = settings.temperature
    if settings.top_p is not None:
        options["top_p"] = settings.top_p
    call = current_call_options()
    if call.temperature is not None:
        options["temperature"] = call.temperature
    if call.top_p is not None:
        options["top_p"] = call.top_p
    if call.stop:
        options["stop"] = list(call.stop)
    payload: dict[str, Any] = {
        "model": model.provider_model_id,
        "messages": _serialize_openai_messages(prompt, messages),
        "stream": bool(stream),
        # Refuse a prompt that does not fit instead of silently dropping its start.
        "truncate": False,
        "keep_alive": OLLAMA_DEFAULT_KEEP_ALIVE,
        "options": options,
    }
    if call.response_format is not None and call.response_format.type != "text":
        schema = (call.response_format.json_schema or {}).get("schema")
        payload["format"] = schema if isinstance(schema, dict) else "json"
    if ollama_reasoning_effort is not None:
        payload["think"] = ollama_reasoning_effort != "none"
    url = str(config["base_url"]).rstrip("/").removesuffix("/v1") + "/api/chat"

    def identity(reported: Any) -> tuple[bool, str | None]:
        safe = _safe_reported_model(reported, key)
        ok = isinstance(reported, str) and reported.removesuffix(":latest") == (
            model.provider_model_id or ""
        ).removesuffix(":latest")
        return ok, safe

    def finish_of(reason: Any) -> str | None:
        return reason if reason in ("stop", "length") else None

    usage: Usage | None = None
    try:
        async with (
            _acquire_client() as client,
            client.stream("POST", url, json=payload) as response,
        ):
            if response.status_code == 400:
                detail = (await response.aread())[:2000].lower()
                if b"context" in detail and b"exceed" in detail:
                    return ProviderObservation(None, None, "error", "provider_prompt_too_long")
            if response.status_code != 200:
                return ProviderObservation(None, None, "error", _http_error_code(response.status_code))
            if stream:
                chunks: list[str] = []
                reported_model: Any = None
                done_reason: Any = None
                saw_done = False
                total_bytes = 0
                guard = (
                    StreamBudgetGuard(
                        max_output_tokens=preempt_at_token_budget,
                        chars_per_token=preempt_chars_per_token,
                        preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
                    )
                    if preempt_at_token_budget is not None and preempt_at_token_budget >= 1
                    else None
                )
                async for line in response.aiter_lines():
                    total_bytes += len(line.encode("utf-8"))
                    if total_bytes > _response_limit(allowance):
                        return ProviderObservation(None, None, "error", "provider_response_too_large")
                    if not line.strip():
                        continue
                    ev = json.loads(line)
                    if not isinstance(ev, dict) or ev.get("error"):
                        return ProviderObservation(None, None, "error", "unsupported_provider_response")
                    if ev.get("model") is not None:
                        reported_model = ev["model"]
                    msg = ev.get("message") or {}
                    piece = msg.get("content")
                    thinking = msg.get("thinking")
                    safe_piece = ""
                    if isinstance(piece, str) and piece:
                        raw_safe = _redact(piece, key)
                        safe_piece = guard.clip_content_piece(raw_safe) if guard is not None else raw_safe
                        if safe_piece:
                            chunks.append(safe_piece)
                            if on_delta is not None:
                                await on_delta(safe_piece)
                    if ev.get("done"):
                        saw_done = True
                        done_reason = ev.get("done_reason")
                        usage = _ollama_usage(ev)
                        break
                    if guard is not None and guard.observe(
                        content_piece=safe_piece,
                        reasoning_piece=thinking if isinstance(thinking, str) else "",
                    ):
                        break
                ok, safe_model = identity(reported_model)
                if not ok:
                    return ProviderObservation(
                        None, None, "error", "provider_model_substitution_unverified", safe_model
                    )
                joined = "".join(chunks) if chunks else None
                if guard is not None and guard.preempted:
                    # Aborted before Ollama's final counts: usage stays unknown, never zero.
                    return ProviderObservation(
                        joined,
                        None,
                        "length",
                        error="stream_preempted_budget_cap",
                        reported_model_id=safe_model,
                    )
                if not saw_done or finish_of(done_reason) is None:
                    return ProviderObservation(None, usage, "error", "unsupported_provider_response")
                if prompt_truncation_suspected(prompt_chars, usage):
                    return ProviderObservation(
                        None, usage, "error", "provider_prompt_truncated", safe_model
                    )
                return ProviderObservation(
                    joined, usage, finish_of(done_reason) or "stop", reported_model_id=safe_model
                )
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _response_limit(allowance):
                    return ProviderObservation(None, None, "error", "provider_response_too_large")
        data = json.loads(body)
        usage = _ollama_usage(data)
        ok, safe_model = identity(data.get("model"))
        if not ok:
            return ProviderObservation(
                None, None, "error", "provider_model_substitution_unverified", safe_model
            )
        answer = (data.get("message") or {}).get("content")
        finish = finish_of(data.get("done_reason"))
        if not data.get("done") or finish is None or not isinstance(answer, str):
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        if prompt_truncation_suspected(prompt_chars, usage):
            return ProviderObservation(None, usage, "error", "provider_prompt_truncated", safe_model)
        return ProviderObservation(_redact(answer, key), usage, finish, reported_model_id=safe_model)
    except NOT_SENT:
        return _unreachable()
    except httpx.TimeoutException:
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return ProviderObservation(None, usage, "error", "provider_response_or_transport_error")


def _priced(observation: ProviderObservation, model: ModelDescriptor) -> ProviderObservation:
    """CF-168: settle at the provider's billing classes when it reports them."""
    return replace(observation, usage=with_billed_cost(model, observation.usage))


async def generate(
    store: Store,
    model: ModelDescriptor,
    prompt: str,
    allowance: int,
    *,
    messages: list[ChatMessage] | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: str | None = None,
    stream: bool = False,
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    preempt_at_token_budget: int | None = None,
    preempt_chars_per_token: float = 3.2,
    preempt_only_unclosed_thinking: bool = False,
    ollama_reasoning_effort: str | None = None,
) -> ProviderObservation:
    try:
        config, key = load_connection(store, model.provider)
    except (ValueError, OSError):
        return ProviderObservation(None, None, "error", "provider_configuration_unavailable")
    kind = config.get("kind", "compatible")
    if kind == "anthropic":
        observation = await _generate_anthropic(
            config,
            key,
            model,
            prompt,
            allowance,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            stream=stream,
            on_delta=on_delta,
            preempt_at_token_budget=preempt_at_token_budget,
            preempt_chars_per_token=preempt_chars_per_token,
            preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
        )
        return _priced(observation, model)
    if kind == "gemini":
        observation = await _generate_gemini(
            config,
            key,
            model,
            prompt,
            allowance,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            stream=stream,
            on_delta=on_delta,
            preempt_at_token_budget=preempt_at_token_budget,
            preempt_chars_per_token=preempt_chars_per_token,
            preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
        )
        return _priced(observation, model)
    if _ollama_native_eligible(config, model, messages, tools):
        return await _generate_ollama_native(
            config,
            key,
            model,
            prompt,
            allowance,
            messages=messages,
            stream=stream,
            on_delta=on_delta,
            preempt_at_token_budget=preempt_at_token_budget,
            preempt_chars_per_token=preempt_chars_per_token,
            preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
            ollama_reasoning_effort=ollama_reasoning_effort,
        )
    observation = await _generate_openai_compatible(
        config,
        key,
        model,
        prompt,
        allowance,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
        stream=stream,
        on_delta=on_delta,
        preempt_at_token_budget=preempt_at_token_budget,
        preempt_chars_per_token=preempt_chars_per_token,
        preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
        ollama_reasoning_effort=ollama_reasoning_effort,
    )
    if (
        kind in LOCAL_KINDS
        and observation.error is None
        and prompt_truncation_suspected(_prompt_chars(prompt, messages), observation.usage)
    ):
        return ProviderObservation(
            None,
            observation.usage,
            "error",
            "provider_prompt_truncated",
            observation.reported_model_id,
        )
    return _priced(observation, model)


def _advertised_model(item: dict) -> dict:
    """Limits and prices the provider itself publishes (OpenRouter does); absent values stay None."""
    top = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
    pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}

    def limit(value) -> int | None:
        return value if type(value) is int and value > 0 else None

    def usd_per_million(value) -> str | None:
        try:
            price = Decimal(str(value)) * 1_000_000
        except InvalidOperation:
            return None
        if not price.is_finite() or not 0 <= price <= 1_000_000:
            return None
        return format(price, "f").rstrip("0").rstrip(".") if price else "0"

    return {
        # OpenRouter, Gemini, Anthropic and Groq each use their own names for the same two limits.
        "context_limit": limit(item.get("context_length"))
        or limit(item.get("inputTokenLimit"))
        or limit(item.get("max_input_tokens"))
        or limit(item.get("context_window")),
        "output_limit": limit(top.get("max_completion_tokens"))
        or limit(item.get("outputTokenLimit"))
        or limit(item.get("max_tokens"))
        or limit(item.get("max_completion_tokens")),
        "input_usd_per_million": usd_per_million(pricing.get("prompt")),
        "output_usd_per_million": usd_per_million(pricing.get("completion")),
        "cache_write_usd_per_million": usd_per_million(pricing.get("input_cache_write")),
    }


# Without these, Anthropic lists 20 models and Gemini 50, and the rest are silently missing.
_FULL_LIST = {"anthropic": {"limit": "1000"}, "gemini": {"pageSize": "1000"}}
_OTHER_ENDPOINT = re.compile(
    r"whisper|(?:^|[/_-])tts(?:[-_]|$)|dall-e|moderation|transcribe|realtime", re.IGNORECASE
)


# Room for a provider that lists more; OpenRouter had 491 models on 2026-12-28.
MAX_LISTED_MODELS = 2_000
MAX_MODEL_LIST_BYTES = 8_000_000


def _key_problem(kind: str, status_code: int) -> str | None:
    # Gemini answers 400 to a key that it does not know.
    if status_code == 401 or (kind == "gemini" and status_code == 400):
        return "credential_rejected"
    return "credential_forbidden" if status_code == 403 else None


def _answers_messages(item: dict, model_id: str) -> bool:
    """False for listed models that a chat request cannot use, such as speech or embeddings."""
    methods = item.get("supportedGenerationMethods")
    if isinstance(methods, list) and "generateContent" not in methods:
        return False
    return not (is_embedding_model(model_id) or _OTHER_ENDPOINT.search(model_id))


@asynccontextmanager
async def _model_list_response(
    client: httpx.AsyncClient, kind: str, base_url: str, headers: dict[str, str]
):
    """The model list, or the refusal of a key that the list itself would not have checked."""
    if kind == "openrouter":
        # Its model list is public, so a wrong key would look accepted until the first message.
        async with client.stream("GET", base_url + "/key", headers=headers) as response:
            if _key_problem(kind, response.status_code):
                yield response
                return
    async with client.stream(
        "GET", base_url + "/models", headers=headers, params=_FULL_LIST.get(kind)
    ) as response:
        yield response


async def _fetch_model_metadata(kind: str, base_url: str, key: str) -> tuple[str, list[dict]]:
    """List a provider's models. Never requests a completion."""
    status = "unreachable"
    models: list[dict] = []
    if kind == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
    elif kind == "gemini":
        headers = {"x-goog-api-key": key}
    else:
        headers = {"Authorization": f"Bearer {key}"}
    try:
        async with (
            make_client() as client,
            _model_list_response(client, kind, base_url, headers) as response,
        ):
            if problem := _key_problem(kind, response.status_code):
                status = problem
            elif response.status_code == 200:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_MODEL_LIST_BYTES:
                        raise ValueError
                parsed = json.loads(body)
                if kind == "gemini":
                    items = parsed.get("models")
                    if not isinstance(items, list):
                        raise ValueError
                    models = [
                        {
                            "id": item["name"].removeprefix("models/"),
                            "answers": _answers_messages(item, item["name"]),
                            **_advertised_model(item),
                        }
                        for item in items
                        if isinstance(item, dict)
                        and isinstance(item.get("name"), str)
                        and key not in item["name"]
                    ][:MAX_LISTED_MODELS]
                else:
                    items = parsed["data"]
                    if not isinstance(items, list):
                        raise ValueError
                    models = [
                        {
                            "id": item["id"],
                            "answers": _answers_messages(item, item["id"]),
                            **_advertised_model(item),
                        }
                        for item in items
                        if isinstance(item, dict)
                        and isinstance(item.get("id"), str)
                        and key not in item["id"]
                    ][:MAX_LISTED_MODELS]
                status = "metadata_accessible"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        status = "unreachable"
    return status, models


async def preview_provider_models(kind: str, api_key: str) -> dict:
    """Setup helper: list models for a key on a preset cloud host without saving the key."""
    status, models = await _fetch_model_metadata(
        kind, validate_endpoint(PRESETS[kind], kind=kind), api_key
    )
    usable = [
        {name: value for name, value in model.items() if name != "answers"}
        for model in models
        if model["answers"]
    ]
    return {"health": status, "models": usable, "inference_tested": False}


async def check_connection(store: Store, connection_id: str) -> dict:
    config, key = load_connection(store, connection_id)
    status, models = await _fetch_model_metadata(
        config.get("kind", "compatible"), config["base_url"], key
    )
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        row.health = status
        session.commit()
    return {
        "id": connection_id,
        "health": status,
        "model_ids": [model["id"] for model in models],
        "inference_tested": False,
        "notice": "Metadata check only; no completion requested",
    }


def _infer_local_tier(model_id: str) -> str:
    """Tier from the parameter count in the name: up to 4b is small, 20b or more is large."""
    lower = model_id.lower()
    # Whole numbers only, so 32b is not read as 2b. Mixtures such as 8x7b count every expert.
    sizes = [
        int(experts or 1) * float(size)
        for experts, size in re.findall(
            r"(?<![a-z0-9.])(?:(\d+)x|e)?(\d+(?:\.\d+)?)b(?![a-z0-9])", lower
        )
    ]
    # Very small models are named in millions, for example 360m.
    sizes += [int(size) / 1000 for size in re.findall(r"(?<![a-z0-9.])(\d{2,3})m(?![a-z0-9])", lower)]
    if sizes:
        return "small" if max(sizes) <= 4 else "large" if max(sizes) >= 20 else "medium"
    if any(tok in lower for tok in ("mini", "nano")):
        return "small"
    return "medium"


def _local_alias(model_id: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", model_id.lower()).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"local-{cleaned}" if cleaned else "local-model"
    return cleaned[:50]


DISCOVERED_CONTEXT_CAP = 32_768


def _discovered_model(kind: str, item: Any, source_url: str) -> dict | None:
    """One usable model from an Ollama ``/api/tags`` or OpenAI-style ``/models`` entry."""
    if not isinstance(item, dict):
        return None
    mid = item.get("name") if "name" in item else item.get("id")
    if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9_./:@-]{1,160}", mid):
        return None
    if kind == "ollama" and is_ollama_cloud_model(mid):
        return None
    capabilities = item.get("capabilities")
    if not isinstance(capabilities, list):
        capabilities = None
    details = item.get("details")
    reported = details.get("context_length") if isinstance(details, dict) else None
    known = isinstance(reported, int) and not isinstance(reported, bool) and reported > 0
    # Never claim more context than the model has: a longer prompt would lose its start.
    context = min(reported, DISCOVERED_CONTEXT_CAP) if known else DISCOVERED_CONTEXT_CAP
    return {
        "answers": "completion" in capabilities if capabilities else not is_embedding_model(mid),
        "model": {
            "alias": _local_alias(mid),
            "provider_model_id": mid,
            "tier": _infer_local_tier(mid),
            "context_limit": context,
            "output_limit": max(1, min(4096, context // 2)),
            "input_micro_usd_per_1k": 0,
            "output_micro_usd_per_1k": 0,
            "price_source": source_url,
            "price_checked_on": datetime.now(UTC).date().isoformat(),
            "token_parameter": "max_tokens",
            "input_token_overhead": 128,
            "supports_tools": "tools" in (capabilities or ()),
            "supports_vision": "vision" in (capabilities or ()),
        },
    }


async def _local_model_list(client: httpx.AsyncClient, kind: str, base_url: str) -> list | None:
    """Raw model entries, or None when the runtime does not answer."""
    if kind == "ollama":
        # Ollama's own list also reports what a model can do and its real context length.
        try:
            response = await client.get(base_url.removesuffix("/v1") + "/api/tags")
            payload = response.json() if response.status_code == 200 else None
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("models"), list):
            return payload["models"]
    response = await client.get(f"{base_url}/models")
    payload = response.json() if response.status_code == 200 else None
    items = payload.get("data") if isinstance(payload, dict) else None
    return items if isinstance(items, list) else None


async def discover_local_llms() -> dict:
    """List the models that Ollama and LM Studio offer on this computer. Sends no prompt."""
    probes = (
        ("ollama", "Local Ollama", LOCAL_PRESETS["ollama"], "https://ollama.com/library"),
        ("lmstudio", "Local LM Studio", LOCAL_PRESETS["lmstudio"], "https://lmstudio.ai"),
    )
    runtimes = []
    async with httpx.AsyncClient(timeout=1.2, follow_redirects=False, trust_env=False) as client:
        for kind, display_name, base_url, source_url in probes:
            try:
                items = await _local_model_list(client, kind, base_url)
            except (httpx.HTTPError, ValueError, TypeError):
                items = None
            models: list[dict] = []
            skipped: list[str] = []
            aliases: set[str] = set()
            for item in items or []:
                found = _discovered_model(kind, item, source_url)
                if found is None:
                    continue
                model = found["model"]
                if not found["answers"]:
                    skipped.append(model["provider_model_id"])
                    continue
                if len(models) == 30:
                    break
                while model["alias"] in aliases:
                    model["alias"] = f"{model['alias'][:46]}-{len(aliases)}"
                aliases.add(model["alias"])
                models.append(model)
            runtimes.append(
                {
                    "kind": kind,
                    "name": display_name,
                    "base_url": base_url,
                    "status": "offline" if items is None else "running",
                    "models": models,
                    "skipped_models": skipped,
                }
            )
    return {"runtimes": runtimes, "checked_at": datetime.now(UTC).isoformat()}

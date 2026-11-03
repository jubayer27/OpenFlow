"""Nonstreaming compatible chat adapter. One HTTP attempt per admitted action."""

import json
from decimal import ROUND_CEILING, Decimal, InvalidOperation

import httpx
from sqlalchemy.orm import Session

from computeflow.connections import load_connection
from computeflow.contracts import ChatMessage, ModelDescriptor, Usage
from computeflow.generation import current_settings
from computeflow.provider import ProviderObservation
from computeflow.storage import ProviderConnectionRow, Store


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=current_settings().http_timeout_seconds,
                            follow_redirects=False, trust_env=False)


def normalized_usage(raw, *, accept_usd_cost: bool = False) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    input_tokens, output_tokens = raw.get("prompt_tokens"), raw.get("completion_tokens")
    if any(type(n) is not int or n < 0 or n > 2_147_483_647 for n in (input_tokens, output_tokens)):
        return None
    total = raw.get("total_tokens", input_tokens + output_tokens)
    if type(total) is not int or total != input_tokens + output_tokens:
        return None
    details = raw.get("completion_tokens_details") or {}
    reasoning = details.get("reasoning_tokens", 0) if isinstance(details, dict) else 0
    if type(reasoning) is not int or reasoning < 0 or reasoning > output_tokens:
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
    )


async def generate(
    store: Store, model: ModelDescriptor, prompt: str, allowance: int,
    *, messages: list[ChatMessage] | None = None,
) -> ProviderObservation:
    try:
        config, key = load_connection(store, model.provider)
    except (ValueError, OSError):
        return ProviderObservation(None, None, "error", "provider_configuration_unavailable")
    payload = {
        "model": model.provider_model_id,
        "messages": [m.model_dump() for m in messages] if messages is not None
        else [{"role": "user", "content": prompt}],
        "stream": False,
        model.token_parameter: allowance,
    }
    # NVIDIA's current Nemotron model cards recommend this common sampling
    # configuration. Pin it explicitly for reproducible research requests;
    # retain provider defaults for unrelated compatible providers.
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
    # Disable gateway fallbacks; no tools, plugins, automatic routing or SDK retries.
    if config["kind"] == "openrouter":
        payload["provider"] = {"allow_fallbacks": False, "require_parameters": True}
    usage = None
    try:
        async with (
            make_client() as client,
            client.stream(
                "POST",
                config["base_url"] + "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            ) as response,
        ):
            if response.status_code != 200:
                error = (
                    "provider_auth_rejected"
                    if response.status_code in (401, 403)
                    else (
                        "provider_rate_limited"
                        if response.status_code == 429
                        else "provider_http_error"
                    )
                )
                return ProviderObservation(None, None, "error", error)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 2_000_000:
                    return ProviderObservation(None, None, "error", "provider_response_too_large")
        data = json.loads(body)
        usage = normalized_usage(data.get("usage"), accept_usd_cost=config["kind"] == "openrouter")
        if data.get("model") != model.provider_model_id:
            return ProviderObservation(
                None, None, "error", "provider_model_substitution_unverified"
            )
        choices = data["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        answer = choice["message"].get("content")
        finish = choice.get("finish_reason")
        if answer is None and finish == "length":
            # Reasoning may exhaust the output budget before any final content.
            # Retain usage and the truncation signal; never substitute reasoning
            # text or present a missing final answer as a successful completion.
            return ProviderObservation(None, usage, "length")
        if not isinstance(answer, str) or finish not in ("stop", "length"):
            return ProviderObservation(None, usage, "error", "unsupported_provider_response")
        return ProviderObservation(answer.replace(key, "[redacted]"), usage, finish)
    except httpx.TimeoutException:
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return ProviderObservation(None, usage, "error", "provider_response_or_transport_error")


async def check_connection(store: Store, connection_id: str) -> dict:
    config, key = load_connection(store, connection_id)
    status = "unreachable"
    model_ids = []
    try:
        async with (
            make_client() as client,
            client.stream(
                "GET", config["base_url"] + "/models", headers={"Authorization": f"Bearer {key}"}
            ) as response,
        ):
            if response.status_code in (401, 403):
                status = "credential_rejected"
            elif response.status_code == 200:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 2_000_000:
                        raise ValueError
                data = json.loads(body)["data"]
                if not isinstance(data, list):
                    raise ValueError
                model_ids = [
                    item["id"]
                    for item in data
                    if isinstance(item, dict)
                    and isinstance(item.get("id"), str)
                    and key not in item["id"]
                ][:500]
                status = "metadata_accessible"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        status = "unreachable"
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, connection_id)
        row.health = status
        session.commit()
    return {
        "id": connection_id,
        "health": status,
        "model_ids": model_ids,
        "inference_tested": False,
        "notice": "Metadata check only; no completion requested",
    }

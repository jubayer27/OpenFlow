"""Low-volume NVIDIA API diagnostic; never logs credentials or model text.

Run from the repository root with the configured local SQLite store. This sends
one 64-token arithmetic request per saved NVIDIA model, serially, with no retry.
"""
import argparse
import asyncio
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from computeflow.connections import load_connection
from computeflow.registry import catalog
from computeflow.storage import Store

ROOT = Path(__file__).resolve().parents[1]
DB = "sqlite:///" + str(ROOT / "computeflow.db")
POOL_ID = "0d77f6d8-840f-47ad-8fbb-413c04a83d85"
BASE_URL = "https://integrate.api.nvidia.com/v1"
PROMPT = "Calculate 2 + 2. Return only the single number, without explanation."
OUT_ROOT = ROOT / "experiments/runs"


def safe_request_id(headers) -> str | None:
    for name in ("request-id", "x-request-id", "x-nvidia-request-id", "traceparent"):
        value = headers.get(name)
        if value and re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", value):
            return value
    return None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Configured NVIDIA model alias; defaults to all models")
    parser.add_argument("--max-output-tokens", type=int, default=64)
    args = parser.parse_args()
    if not 32 <= args.max_output_tokens <= 2048:
        raise SystemExit("Choose a diagnostic output cap from 32 to 2048")
    store = Store(DB)
    models = [m for m in catalog(store, "live") if m.provider == POOL_ID and m.enabled]
    if args.model:
        models = [m for m in models if m.id.rsplit(":", 1)[-1] == args.model]
    if not models:
        raise RuntimeError("No enabled models found in the configured NVIDIA pool")
    config, key = load_connection(store, POOL_ID)
    if config["base_url"].rstrip("/") != BASE_URL:
        raise RuntimeError("Configured NVIDIA base URL changed; review before sending requests")

    observations = []
    async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
        for index, model in enumerate(models):
            if index:
                await asyncio.sleep(5)
            payload = {
                "model": model.provider_model_id,
                "messages": [{"role": "user", "content": PROMPT}],
                "stream": False,
                model.token_parameter: args.max_output_tokens,
            }
            started = time.monotonic()
            row = {"model_id": model.id, "provider_model_id": model.provider_model_id}
            try:
                response = await client.post(
                    BASE_URL + "/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                    json=payload,
                )
                row["http_status"] = response.status_code
                row["provider_request_id"] = safe_request_id(response.headers)
                if response.status_code == 200:
                    data = response.json()
                    row["response_model"] = data.get("model") if isinstance(data, dict) else None
                    usage = data.get("usage") if isinstance(data, dict) else None
                    if isinstance(usage, dict):
                        row["usage"] = {
                            key: usage.get(key)
                            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                        }
                    choices = data.get("choices") if isinstance(data, dict) else None
                    if isinstance(choices, list) and len(choices) == 1:
                        choice = choices[0]
                        row["finish_reason"] = choice.get("finish_reason")
                        message = choice.get("message") or {}
                        content = message.get("content")
                        row["final_content_present"] = isinstance(content, str)
                        row["answer_is_expected"] = isinstance(content, str) and content.strip() == "4"
                        if content is None and row["finish_reason"] == "length":
                            row["response_shape"] = "reasoning_exhausted_allowance_before_final_content"
                    else:
                        row["response_shape"] = "unexpected_choices_shape"
                else:
                    row["error_category"] = (
                        "authentication" if response.status_code in (401, 403)
                        else "rate_limited" if response.status_code == 429
                        else "provider_http_error"
                    )
                    # Do not persist response body: it may contain account or request data.
            except httpx.TimeoutException as exc:
                row["error_category"] = "timeout"
                row["exception_type"] = type(exc).__name__
            except httpx.HTTPError as exc:
                row["error_category"] = "transport"
                row["exception_type"] = type(exc).__name__
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                row["error_category"] = "response_parse_or_shape"
                row["exception_type"] = type(exc).__name__
            row["elapsed_ms"] = round((time.monotonic() - started) * 1000, 1)
            observations.append(row)
            print(json.dumps(row, sort_keys=True), flush=True)

    receipt = {
        "created_at": datetime.now(UTC).isoformat(),
        "study_type": "diagnostic_only_not_benchmark",
        "provider": "NVIDIA NIM API Catalog",
        "request_count": len(observations),
        "workers": 1,
        "inter_request_seconds": 5,
        "automatic_retries": 0,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "prompt": PROMPT,
        "max_output_tokens": args.max_output_tokens,
        "observations": observations,
        "notice": "One short request per NVIDIA model. No key, response text, or private task labels are recorded.",
    }
    suffix = args.model or "all-models"
    target = OUT_ROOT / f"nvidia-diagnostic-2026-10-14-{suffix}-{args.max_output_tokens}.json"
    if target.exists():
        raise RuntimeError(f"Preserve existing diagnostic receipt at {target}")
    target.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    store.engine.dispose()
    print(json.dumps({"receipt": str(target), "request_count": len(observations)}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())

# API integration

ComputeFlow exposes a local research API and an early OpenAI-compatible chat
completions subset. The API is intended for a trusted, single-user local
workspace; it is not a hosted multi-tenant service.

## OpenAI-compatible chat completions

`POST /v1/chat/completions` accepts text `system`, `user`, and `assistant`
messages and returns a buffered `chat.completion` response. Its
`routing_priority` option accepts `balanced`, `cost`, `speed`, or `quality`;
`balanced` is the default. Speed uses local historical successful-call latency
after three observations per model and otherwise falls back to estimated cost.
`quality` currently uses the configured tier only as an explicitly unverified
proxy; independent quality estimates are not available yet. Each call enters
the existing request controller, reservation ledger, and trace store. For
example, with the local API running on `127.0.0.1:8000`:

```sh
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "computeflow/auto",
    "messages": [{"role": "user", "content": "Explain model routing briefly."}],
    "max_tokens": 128
  }'
```

Requests default to **mock mode** and responses include a `computeflow`
extension identifying whether the result is synthetic, the saved request ID,
the accounting basis, and usage status. The selected local model alias appears
in `model`. Prompt/completion token counts are returned only when known; an
unknown count is omitted rather than represented as zero.

To opt into a configured live provider model, explicitly set `computeflow.mode`
to `live` and provide a finite cost cap. Live requests use user-entered model
aliases, price snapshots, and the local token heuristic; these are not verified
prices or guaranteed invoice limits. Live usage remains best effort. No paid
request has been run by the project tests.

```json
{
  "model": "computeflow/auto",
  "messages": [{"role": "user", "content": "Explain model routing briefly."}],
  "max_tokens": 128,
  "computeflow": {"routing_priority": "cost"}
}
```

For an explicitly capped live request, the same options object can include:

```json
{
  "model": "computeflow/auto",
  "messages": [{"role": "user", "content": "Explain model routing briefly."}],
  "max_tokens": 128,
  "computeflow": {
    "mode": "live",
    "routing_priority": "speed",
    "max_cost_usd": "0.01",
    "max_model_calls": 1
  }
}
```

The supported subset is intentionally narrow: one buffered text answer,
`stream: false`, and the default `temperature: 1.0`. `max_tokens` caps the
planned output allowance; total-token admission adds the local input-token
estimate. Tools, multimodal messages, non-default sampling, response-format
controls, and streaming token chunks are not supported and are rejected rather
than silently ignored. Unknown usage is not fabricated.

This endpoint does not yet provide idempotency keys, conversation persistence,
or streaming responses. Retrying the HTTP request creates a new execution and
may create another billable provider call. Do not expose the local API publicly.

## Research API

The typed internal endpoints include `/v1/execute`, asynchronous
`/v1/requests`, cancellation, persisted trace events/SSE, plans, profiles,
models, policies, and synthetic experiment endpoints. Their schemas are
published through FastAPI's `/docs` and `/openapi.json`. Estimate-only plan
responses are not quotes.

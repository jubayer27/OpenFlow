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

This endpoint supports durable `Idempotency-Key` replay and payload-conflict protection. Native system/user/assistant roles are preserved. Without a key, each POST creates a new execution and may create another billable provider call. Token streaming is unsupported. The local API is scoped to one owner.

## Research API

The typed internal endpoints include `/v1/execute`, asynchronous
`/v1/requests`, cancellation, persisted trace events/SSE, plans, profiles,
models, policies, and synthetic experiment endpoints. Their schemas are
published through FastAPI's `/docs` and `/openapi.json`. Estimate-only plan
responses are not quotes.


## Buffered chat retry contract — 2026-10-18

Send a unique `Idempotency-Key` header (1–128 visible ASCII characters) for each logical turn. Reuse it with the same complete request body when retrying. Completed responses, including usage and ID, are replayed. A different body returns HTTP 409 `idempotency_conflict`; an active/interrupted claim returns HTTP 409 `request_in_progress_or_interrupted`, with a request ID when linked. Inspect `/v1/requests/{id}` and retry with the same key. Do not automatically generate a fresh key for an uncertain request: this can cause new spend. Without the header, each POST is a new execution.

Claims survive restart and are unique in the database. A crash between claim and request linking can leave a blocked key with no ID; it is deliberately not automatically released. Keys are local-installation scoped and retained indefinitely; use one API worker as documented. This is not a multi-tenant idempotency contract.

`max_tokens` is passed to the initial planner and may be reduced by model and budget constraints. The total token budget includes the existing live input envelope; it remains best-effort for arbitrary hosted tokenizers. The receipt includes `routing_priority`, `selection_basis`, `elapsed_ms`, `trace_url`, and `routing_evidence`. The `quality` preference uses configured tiers, not measured general-chat quality.

Example request (synthetic, no provider traffic):

```sh
curl http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: example-turn-001' \
  -d '{"messages":[{"role":"user","content":"Explain photosynthesis briefly"}],"max_tokens":256,"computeflow":{"mode":"mock","routing_priority":"cost"}}'
```

For connected models use `mode: "live"` and an explicit `max_cost_usd` within your authorized cap. The `/v1/conversations` routes store bounded native-role context locally and submit retry-safe turns; the API still does not stream tokens. Deleting a conversation redacts active content while retaining accounting and retry evidence, and backups or SQLite free pages may retain prior copies.


## Synthetic rescue/harm dashboard replay (CF-056)

`POST /v1/research/paired-gain/demo` runs fixed synthetic fixtures only. Body:

```json
{"scenario":"rescue","max_model_calls":2,"max_total_tokens":256}
```

Scenarios: `rescue`, `harm`, `low_support`, `unknown_usage`. Calls must be integer 1–2; total tokens integer 0–512. Extra fields, live/provider modes, model IDs, file paths and labels are rejected. Returns aggregate four-policy replay results, gain estimates/support, hashes, null unknown totals and retained uncertain reservations. Existing auth/origin/host guards apply. No provider calls, credentials, real benchmark labels, production request rows or persistent result files. Use **Research → Rescue & Harm** to run/export; production Live Router remains separate. See `CF056_DASHBOARD_PAIRED_GAIN.md`.


## Local conversation endpoints (CF-054)

- `POST /v1/conversations`: create an empty conversation.
- `GET /v1/conversations`: list the latest 100 local conversations.
- `GET /v1/conversations/{id}`: read saved turns, exact context, status and linked result.
- `POST /v1/conversations/{id}/turns`: send `{ "turn_id": "unique-turn-001", "revision": 0, "content": "Hello", "max_tokens": 512, "computeflow": { "mode": "mock" } }`. Preserve the same complete body and turn ID after a lost response. Conflicting or stale revisions return 409; pending turns block new turns. Live mode requires an explicit USD cap.
- `POST /v1/conversations/{id}/delete`: remove terminal conversation content and cached answers while preserving requests, traces, reservations and retry protection. Pending/interrupted turns without a saved result must be resolved first. Backups/free pages are outside active-record redaction.

Conversation context includes up to 12 whole successful user/assistant pairs plus the new user message, at most 25 messages and 24,000 UTF-8 bytes. Omitted-turn counts are visible; failed/uncertain answers stay in history but are not reused. Exact role-labelled context is estimated and hashed before reservation; provider tokenization can differ. The standalone completions endpoint accepts up to 100 messages and rejects complete serialized contexts over 100,000 characters. Raw context stays out of ordinary request config/trace records; conversation history intentionally stores it locally. These controls provide local single-owner isolation, not tenant accounts.

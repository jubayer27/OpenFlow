# OpenFlow routed chat — next product phase

Recorded 2026-10-15; direction updated 2026-10-18. The owner now prioritizes connected-model routing implementation, with further dataset training later. CF-045 durable retry protection is implemented; buffered context/history/UI and active-content deletion are implemented; streaming and broader privacy/live acceptance remain. The existing buffered chat-completions API is a starting point, not proof of a complete chat product.

## User experience

A user opens a conversation, enters a message, and receives an answer from an eligible provider/model selected under the chosen budget and routing policy. A compact receipt shows the model, why it was selected, provider-reported tokens, elapsed time, failure/unknown-usage status, and a trace link. Advanced routing details stay out of the main writing flow.

Offer balanced, cost, speed, and measured-quality preferences only when the underlying evidence supports their labels. “Best model” means the eligible route estimated to suit that request within its constraints. A math-only calibration study does not establish the best model for general conversation, coding, or another language; use a clearly identified fallback until those domains have been evaluated.

## Implementation sequence

1. Implemented 2026-10-18: durable request idempotency under CF-045. A repeated send, network retry, or reconnect must not redispatch an uncertain provider action. Retain the original request ID and show its status.
2. Add conversation and message records, with per-conversation access boundaries, local deletion, and the existing encrypted provider vault. Provider keys stay on the server. Record the exact context/messages used for a turn without exposing credentials or evaluator labels.
3. Define bounded multi-turn context. Estimate the complete role-labelled context before reservation; include every provider call and retry in the budget. Make context trimming visible and deterministic. Never claim an exact universal tokenizer bound for the current byte heuristic.
4. Build the chat view: conversation list, message composer, Markdown answer, send/cancel controls, budget selection, and model/usage receipt. Save terminal states before treating a message as complete. A cancellation is not proof the provider stopped billing.
5. Connect routing to an explicitly versioned model catalog and policy. Use a calibrated artifact only for its validated models, settings, task families, and action space. Display a fallback reason when evidence is unavailable.
6. Add token streaming only after the buffered path preserves accounting and durable recovery. Streamed text must not imply known final usage; show usage as pending until a terminal usage record arrives.

## Acceptance evidence

- One user message yields one durable routed request; double-click/retry/restart cannot create duplicate paid dispatches.
- Model choice and all observed tokens/latency agree with the saved trace. Unknown usage remains unknown.
- Multi-turn prompts preserve role order, context limits, and budget reservations; failure recovery cannot bypass the cap.
- Conversation isolation, prompt injection, secret redaction, local deletion, cancellation, and network reconnect are tested.
- Mobile/desktop usability and accessibility are checked using an isolated local test server.
- General-chat quality and routing benefit are evaluated separately from the GSM8K study. No production-quality or “optimal route” claim follows from synthetic UI tests.

Current implementation: `/chat` provides buffered native-role context, persistent conversations, retry-safe sends, receipts, cancellation and content deletion; 12 managed browser checks pass. Answers are rendered as escaped text. Markdown rendering and streaming remain later product work. Next CF-054 acceptance task: approved real-provider chat verification and wider privacy/platform coverage. See `OPENFLOW_UPDATE_2026-10-18.md` for the later dataset-training contract and research limitations.

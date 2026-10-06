# Feature status

Updated 2026-10-06. The first product target is a downloadable, locally hosted single-user application that can connect to multiple online providers. “Working” describes local workflows and offline adapter checks. It is not a research validation or production-readiness claim.

| Area | Working now | Still required by the spec |
| --- | --- | --- |
| Controller | Rules-based profiling, cost/speed/assigned-tier/balanced priorities, measured local latency history, token increases, bounded escalation, explicit stop reasons | Task-specific calibrated quality estimates, latency prediction, uncertainty-aware utility and validated marginal-value policy |
| Budget accounting | Durable reservations; offline compatible usage/reasoning normalization, reported OpenRouter costs vs user-price estimates; uncertain usage retention | Live verification, exact cache/fee/BYOK contracts, PostgreSQL proof, infrastructure overhead |
| Reliability | Four active requests, bounded queue, local deadline, cancel, restart marks uncertainty; no automatic resubmission | Multiworker ownership, late-usage reconciliation, provider retry/backoff and real fault tests |
| Providers/models | Mock tiers plus multiple encrypted local OpenRouter/Groq/compatible connections; create, metadata check, disable, key rotation, model/price snapshots; explicit live mode | Capped live smoke, verified real pool/prices, native noncompatible protocols |
| API | Execute, async requests/status/cancel, cursor-based SSE, profile, preview, models/providers/policies, overview, experiments/export; initial buffered OpenAI-compatible chat completions | Streaming tokens, idempotency, conversation API/SDKs/examples, production auth/rate limits, retention/deletion APIs |
| Console | Responsive dark/light shell, overview, router, request history/inspector, provider/model pages, policy revisions, Budget Lab | Experiment-wide filters, generated API types, richer trace graph and subgroup/frontier views |
| Verification | Charged local JSON parse checks; format validity separated from correctness | Calibrated verifier and securely isolated public-test/code execution |
| Experiments | Seven baseline policy paths; three synthetic extraction fixtures; cap validation; seeded order; stored items; stop/resume; manifest/trace JSON bundle checksum | Licensed disjoint research datasets, independent real evaluators, pilot and locked held-out protocol |
| Results/evidence | Synthetic field-match outcomes, cost/latency/calls, failures retained; proposed claim page | Parquet/CSV, uncertainty intervals, stratified analysis, saved-output reproduction, supported claim links |
| Local distribution | Git download, locked Python/Node dependencies, loopback API/dashboard, local SQLite and encrypted provider vault; multiple provider connections per installation | Fresh-clone install smoke test, backup/restore verification, and simpler packaged startup |
| Hosted deployment | Not in first target | Accounts, tenant isolation, remote hardening, audit and production deployment |

The system can demonstrate and inspect adaptive orchestration. It cannot yet establish that adaptation helps real AI tasks. Accept research conclusions only after the G3/G4/G6 gates and independent evaluation in the master spec.

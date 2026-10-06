# Task ledger

The full task list and dependencies are in Section 17 of the master spec. This file records implementation evidence; only checked tasks are complete.

| ID | Status | Evidence |
| --- | --- | --- |
| CF-001 | DONE | Git initialized; canonical spec, AGENTS, state and README installed; local API and console booted |
| CF-002 | DONE | Locks/private publication verified; 39 backend and seven production browser checks pass locally; hosted runtime/dashboard/browser jobs passed in run 37305924626 on 2d8dfb4 |
| CF-003 | TODO | Full-paper closest-method review and literature matrix |
| CF-004 | TODO | Licensed real model pool and official capability/price snapshots |
| CF-005 | IN_PROGRESS | Pydantic budgets, profiles, policies, plans, results, signals and experiment config implemented; full provider/action/manifest contracts remain |
| CF-006 | IN_PROGRESS | SQLAlchemy tables and Alembic 0001; empty SQLite migration test passes; live PostgreSQL gate pending |
| CF-007 | DONE | Success, format/failure recovery, delay, truncation, unknown usage fixtures; runtime/API/UI tests |
| CF-008 | IN_PROGRESS | Integer estimates and offline compatible prompt/completion/reasoning normalization; OpenRouter reported costs vs user-price estimates labeled; live cache/fees/BYOK contracts pending |
| CF-009 | IN_PROGRESS | Database-atomic ledger concurrency and duplicate settlement tests pass on SQLite; PostgreSQL and complete release/reconciliation gate pending |
| CF-010 | IN_PROGRESS | Zero/unbounded deadlines, immediate/queued/in-flight cancellation, shutdown and restart uncertainty tested; real remote cancellation/billing tests pending |
| CF-011 | IN_PROGRESS | Mock/live adapter dispatches follow durable reservation; offline tests inspect reservation before HTTP, unknown/error retention; live billing verification pending |
| CF-012 | IN_PROGRESS | Ordered durable events, cursor replay, redacted input, stored plan diffs; multiworker sequence/transaction hardening pending |
| CF-013 | DONE | Execute, health, requests and trace endpoints pass API integration checks with mocks |
| CF-014 | IN_PROGRESS | Bounded difficulty/family/input/output features; full profile dimensions pending |
| CF-015 | IN_PROGRESS | Mock/live catalogs separate; per-request cost, historical-speed, balanced and unverified assigned-tier priorities; disabled/infeasible models filtered; 43 backend tests and eight browser checks pass; task-specific quality and capability calibration pending |
| CF-016 | DONE | Format/finish signals explicitly separate validity from correctness; tests inspect correctness=not_evaluated |
| CF-017 | IN_PROGRESS | Local JSON verifier counts actions; code execution disabled and boundary documented in security.md |
| CF-018 | IN_PROGRESS | Bounded calls/steps, escalation/cancellation/stops tested; full provider/verifier state matrix pending |
| CF-019 | IN_PROGRESS | Same-tier token increases and format escalation store previous/next plan deltas; calibrated selective policy pending |
| CF-020 | IN_PROGRESS | OpenRouter nonstreaming compatible adapter, encrypted connection UI and offline success/usage/error/overspend checks; capped live smoke pending |
| CF-021 | IN_PROGRESS | Groq preset uses max_completion_tokens and same offline adapter contract; live verification and native/local model protocols pending |
| CF-022 | IN_PROGRESS | Three CC0 synthetic fixtures with manifest hash; research split/license/checksum manifests pending |
| CF-023 | IN_PROGRESS | External synthetic field-match scorer runs after controller; independent research evaluators pending |
| CF-024 | IN_PROGRESS | Seven deterministic baseline policy paths through same runtime; closest-method/research adaptations pending |
| CF-025 | IN_PROGRESS | Global cap preview, durable seeded synthetic items, cancel/resume, trace JSON export; separate worker/artifact formats pending |
| CF-026 | TODO | Real engineering pilot EXP-001 |
| CF-027 | TODO | Pilot-informed evaluation margin/sample size and baseline lock |
| CF-028 | DONE | Responsive console, dark/light modes, labeled empty/disconnected/synthetic states; mobile UI check |
| CF-029 | IN_PROGRESS | Local provider create/metadata-check/disable/key-rotation, encrypted vault, manual model/price snapshots and live router UI checked; hosted user isolation and live proof pending |
| CF-030 | IN_PROGRESS | Async submit, SSE cursor replay, cancel and trace navigation checked in local and hosted isolated production browser suite; full reconnection fault matrix pending |
| CF-031 | DONE | Inspector shows saved budget/profile/plans/usage/signals and ordered expandable trace; UI check |
| CF-032 | IN_PROGRESS | Stored overview metrics and immutable policy revisions; complete experiment filters/metric scopes pending |
| CF-033 | DONE | Low/medium/high synthetic runs have separate IDs, actual costs and trace links; UI check |
| CF-034 | IN_PROGRESS | Synthetic config validation, progress persistence and resume; full research config UI pending |
| CF-035 | IN_PROGRESS | JSON raw items/manifest/traces/checksum; Parquet/CSV/CIs/subgroups pending |
| CF-036 | IN_PROGRESS | Ordered trace timeline with plan diffs; richer graph/timing view pending |
| CF-037 | IN_PROGRESS | Proposed claim page; evidence-backed artifact registry and claim transitions pending |
| CF-038 | IN_PROGRESS | Mock faults plus queued cancellation/shutdown and unhandled worker errors with retained reservations tested; complete drift/substitution/real robustness matrix pending |
| CF-039 | TODO | Research freeze after real pilot and closest-method review |
| CF-040 | TODO | Held-out main/ablation/robustness studies |
| CF-041 | TODO | Research frontiers/tables/confidence intervals |
| CF-042 | TODO | Clean saved-output analysis reproduction |
| CF-043 | TODO | Paper draft and artifact publication bundle |
| CF-044 | IN_PROGRESS | Local host/origin guards, authenticated API boundary checks, Node production audit and release gates documented; multiuser security and final research/security audit pending |
| CF-045 | IN_PROGRESS | `/v1/chat/completions` supports budgeted buffered text responses, explicit mock/live mode, model aliases, and documented unsupported fields; token streaming, idempotency, chat history and SDK/examples remain |
| CF-046–048 | DEFERRED | As specified in Section 17 |
| CF-049 | TODO | Verify clean Git download → local install → dashboard/API startup → multiple provider connections, plus paired database/vault backup and restore; hosted multiuser deployment is out of scope |
| CF-050 | TODO | Build task-specific routing performance estimates from independently evaluated outcomes; calibrate quality/latency uncertainty on held-out workloads before labeling a route quality-optimized |

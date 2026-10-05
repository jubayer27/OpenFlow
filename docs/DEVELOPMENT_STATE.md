# Development state

- Updated: 2026-10-05.
- Phase: P1/P2/P4 offline engineering prototype; research preparation remains incomplete.
- Runtime: local API/dashboard were not reachable during the latest review. Isolated test servers on ports 18000/13000 passed and were stopped by Playwright; use README commands to start the local console.
- Implemented: deterministic profiling/routing, bounded adaptation/escalation, local JSON verification, durable reservations/settlement, asynchronous requests/cancel/SSE, inspectors, policies, Budget Lab, synthetic experiments, and local encrypted provider create/check/disable/rotation with OpenRouter/Groq/allowlisted-compatible live mode. Cheaper feasible candidates are preferred within the desired tier.
- Verification: 39 backend tests, Ruff, TypeScript and production build pass. Seven isolated production browser checks pass, including provider save/live preview/disable. All provider traffic in tests is offline MockTransport; capped live smoke remains pending.
- Data: existing prototype SQLite data preserved. Mock models/prices/baseline outcomes are synthetic; live model/price settings are user supplied and unverified. EXP-001–009 research studies have NOT run.
- Database: Alembic migrations through `0002` (encrypted provider connections) verify an empty SQLite schema. PostgreSQL driver is installed, but live PostgreSQL verification is pending; configured Docker daemon socket remains unavailable.
- Git: published to private `jubayer27/OpenFlow`; `main` tracks `origin/main`. Expanded hosted CI run `37301667088` passed runtime, dashboard and isolated production browser jobs on source commit `ce8ae85`.
- Latest hardening: pre-start/queued cancellation and shutdown persist zero-dispatch terminal results; unexpected worker errors preserve unknown reservations; queued experiments recover as interrupted. Host/origin guards protect local API/proxy browser requests. Release gates and an unrun user-study protocol are documented.
- Remaining engineering gates: capped live adapter verification, complete fee/cache/usage contracts, PostgreSQL proof, recovery/trace transactions, generated dashboard API types, isolated verification, benchmark analysis and hosted user isolation/security.
- Exact next engineering task: CF-004/020 select a licensed real model pool, official price/limit snapshots and explicit development spend cap; then run and save a tiny live smoke. Before that, transport checks use only offline responses. Hosted user accounts/data isolation remain unimplemented.
- Next research task: CF-003 closest-method full-paper review and `docs/literature_matrix.md`; freeze independent evaluation and user-study protocols before collecting paper evidence.
- Next database task: CF-006 run migration/invariant tests on an available PostgreSQL instance; do not claim G1 fully complete before that evidence.
- No paid provider calls have run. No novelty, cost savings, or real quality advantage has been established.

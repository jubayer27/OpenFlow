# Development state

- Updated: 2026-10-05.
- Phase: P1/P2/P4 offline engineering prototype; research preparation remains incomplete.
- Runtime: local API/dashboard were not reachable during the latest review. Isolated test servers on ports 18000/13000 passed and were stopped by Playwright; use README commands to start the local console.
- Implemented: deterministic profiling/routing, bounded token adaptation and escalation, local JSON verification, database-atomic reservations and settlement, unknown usage retention, restart uncertainty, asynchronous requests, cancellation, persisted SSE with event cursors, inspectors, model toggles, immutable policies, Budget Lab, and synthetic experiments/results/export.
- Verification: 22 backend tests pass; Ruff passes; Next.js production build and TypeScript check pass. Six isolated production UI checks pass, including browser-origin rejection. Production npm dependency audit reports zero known vulnerabilities (not an exhaustive security audit).
- Data: existing prototype SQLite data preserved. Models, prices, and baseline outcomes are synthetic. EXP-001–009 research studies have NOT run.
- Database: Alembic `0001` verifies an empty SQLite schema. PostgreSQL driver is installed, but PostgreSQL runtime/migration verification is pending. Docker CLI exists; the configured daemon socket is unavailable.
- Git: published to private `jubayer27/OpenFlow`; `main` tracks `origin/main`. Both initial hosted CI runs passed. CI now includes isolated production browser checks; this expanded workflow's hosted result is pending.
- Latest hardening: pre-start/queued cancellation and shutdown persist zero-dispatch terminal results; unexpected worker errors preserve unknown reservations; queued experiments recover as interrupted. Host/origin guards protect local API/proxy browser requests. Release gates and an unrun user-study protocol are documented.
- Remaining engineering gates: complete domain/usage contracts, PostgreSQL verification, stronger recovery/trace transactions, generated dashboard API types, isolated verification, real adapters, benchmark artifact/statistical analysis, and security hardening.
- Exact next engineering task: verify expanded CF-002/030 hosted browser CI; then select release audience, provider/model pool and explicit spend cap for CF-004/020. No provider calls before that cap. Hosted user accounts/data isolation remain unimplemented.
- Next research task: CF-003 closest-method full-paper review and `docs/literature_matrix.md`; freeze independent evaluation and user-study protocols before collecting paper evidence.
- Next database task: CF-006 run migration/invariant tests on an available PostgreSQL instance; do not claim G1 fully complete before that evidence.
- No paid provider calls have run. No novelty, cost savings, or real quality advantage has been established.

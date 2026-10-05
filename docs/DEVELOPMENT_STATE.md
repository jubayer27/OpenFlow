# Development state

- Updated: 2026-10-05.
- Phase: P1/P2/P4 offline engineering prototype; research preparation remains incomplete.
- Running: local API `http://127.0.0.1:8000`, Next.js console `http://127.0.0.1:3000`.
- Implemented: deterministic profiling/routing, bounded token adaptation and escalation, local JSON verification, database-atomic reservations and settlement, unknown usage retention, restart uncertainty, asynchronous requests, cancellation, persisted SSE with event cursors, inspectors, model toggles, immutable policies, Budget Lab, and synthetic experiments/results/export.
- Verification: 15 backend tests pass; Ruff passes; Next.js build and TypeScript check pass. All five UI tests pass: escalation→inspection, cancellation, Budget Lab, experiment/export, and mobile navigation.
- Data: existing prototype SQLite data preserved. Models, prices, and baseline outcomes are synthetic. EXP-001–009 research studies have NOT run.
- Database: Alembic `0001` verifies an empty SQLite schema. PostgreSQL driver is installed, but PostgreSQL runtime/migration verification is pending. Docker CLI exists; the configured daemon socket is unavailable.
- Git: initialized; initial source snapshot prepared for GitHub under account `jubayer27`. Repository destination/upload pending. Python and Node locks exist. CI configuration is installed; hosted CI has not run.
- Remaining engineering gates: complete domain/usage contracts, PostgreSQL verification, stronger recovery/trace transactions, generated dashboard API types, isolated verification, real adapters, benchmark artifact/statistical analysis, and security hardening.
- Next research task: CF-003 closest-method full-paper review and `docs/literature_matrix.md`, followed by CF-004 licensed real model pool, capability/price snapshots, and a recorded spend cap.
- Next database task: CF-006 run migration/invariant tests on an available PostgreSQL instance; do not claim G1 fully complete before that evidence.
- No paid provider calls have run. No novelty, cost savings, or real quality advantage has been established.

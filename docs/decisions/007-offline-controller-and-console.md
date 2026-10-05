# ADR-007: Complete the offline controller and console before real research runs

Date: 2026-10-05

The initial starter only issued one mock call. The next implementation installs the dashboard and a bounded deterministic adaptive controller together, so research inspection can be developed against persisted requests, reservations, usage, and ordered events.

SQLite is the local development store. SQLAlchemy schemas and Alembic migration 0001 prepare the PostgreSQL path; PostgreSQL runtime/migration verification is pending because the configured Docker daemon is unavailable. A database-atomic per-request ledger replaces process-only admission in the controller. The scheduler remains a single process with four active requests and a bounded queue. Multiple API workers are not supported until trace sequencing, recovery ownership, and queue coordination are hardened.

Real provider prices, capabilities, verification calibration, and held-out performance stay unresolved. Mock responses are deterministic fixtures. The synthetic experiment harness accepts only seven pinned baseline policies and three authored extraction tasks. Labels are read by the external fixture evaluator after runtime execution, never by the controller. The fixture success rate is an engineering check, not a scientific result.

The Next.js console uses same-origin server API forwarding. Secrets are server-side. No external hosting or paid calls are authorized by this implementation.

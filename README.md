# ComputeFlow

ComputeFlow is a research prototype for budget-aware LLM inference. It now has an OmniRoute-inspired research console, a bounded adaptive controller, database-atomic resource reservations, live traces, and a resumable synthetic baseline harness. Mock responses and prices are engineering fixtures; no real research results have been established.

## Start locally

Requires Python 3.12+ and `uv`.

```sh
uv sync --all-groups
uv run python main.py
```

In a second terminal:

```sh
npm ci
npm run dev:dashboard
```

Open `http://127.0.0.1:3000` for the dashboard or `http://127.0.0.1:8000/docs` for the API. In Live Router, choose **Format & escalation** to observe a small-to-medium replan after a failed JSON check. **Token adaptation** demonstrates output allowance increases on the same tier. **Budget Lab** saves three separate executions, and **Experiments** validates a global cap before comparing synthetic baseline policies.

For a quick API smoke test:

```sh
curl -s http://127.0.0.1:8000/health/ready
curl -s -X POST http://127.0.0.1:8000/v1/execute -H 'Content-Type: application/json' -d '{"prompt":"Summarize this text","constraints":{"max_model_calls":1,"max_total_tokens":1000,"max_cost_usd":"0.01"}}'
```

The default local store is SQLite for offline development. Set `COMPUTEFLOW_DATABASE_URL` to a `postgresql+psycopg://...` URL for PostgreSQL. Migration `0001` is verified on an empty SQLite database; live PostgreSQL verification is pending. For a new empty research database, run `uv run python -m alembic upgrade head` before starting. Existing prototype databases use automatic table creation; back up and inspect their schema before migration or stamping.

Run one API process. The queue, cancellation ownership, and restart recovery are local to that process. Prompts are not retained as raw inputs, but answers can contain prompt fragments. Both servers bind to loopback; remote deployment needs the work in [security.md](docs/security.md).

```sh
uv run python -m pytest -q
uv run python -m ruff check .
npm run check:dashboard
npm run build:dashboard
# Requires both local servers and the isolated Playwright test browser:
npm exec --workspace=apps/dashboard -- playwright install chromium
npm run test:e2e --workspace=apps/dashboard
```

See the [feature status](docs/FEATURES.md), [master spec](COMPUTEFLOW_DEVELOPMENT_SPEC.md), and [current state](docs/DEVELOPMENT_STATE.md). Real adapters, calibrated utility, isolated code verification, research datasets, statistical analysis, and held-out experiments remain pending.

For isolated production-dashboard browser checks after building:

```sh
COMPUTEFLOW_E2E_MANAGED=1 npm run test:e2e --workspace=apps/dashboard
```

This starts temporary API/dashboard processes on ports 18000/13000 with a fresh temporary database and shuts down those processes after testing. It refuses to reuse existing servers. It does not exercise real providers or demonstrate user satisfaction. See [release readiness](docs/RELEASE_READINESS.md) for the remaining product and research acceptance gates.

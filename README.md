# ComputeFlow

The [research workflow](docs/RESEARCH_WORKFLOW.md) explains collection, calibration,
budget-matched evaluation and paper comparison exports. Synthetic demonstrations
are blocked from supporting real-model research claims.

The [local product handoff](docs/FINAL_PRODUCT.md) describes the delivered source
bundle, verified workflows, and remaining research/product gates.

ComputeFlow is a research prototype for budget-aware LLM inference. The first product target is a repository users can download and host locally for one user, with multiple online LLM provider connections. It has an OmniRoute-inspired console, an adaptive controller, durable resource reservations, live traces, encrypted local API provider connections, and a resumable synthetic baseline harness. Provider adapters are tested offline; no live smoke or real research results have been established.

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

For the rescue/harm prototype, open **Research → Rescue & Harm** (`/paired-gain`). Run fixed synthetic scenarios, adjust call/token caps and export the replay. This lab makes no provider calls; live routing is separate. See [dashboard lab](docs/CF056_DASHBOARD_PAIRED_GAIN.md).

For a quick API smoke test:

```sh
curl -s http://127.0.0.1:8000/health/ready
curl -s -X POST http://127.0.0.1:8000/v1/execute -H 'Content-Type: application/json' -d '{"prompt":"Summarize this text","constraints":{"max_model_calls":1,"max_total_tokens":1000,"max_cost_usd":"0.01"}}'
```

An early OpenAI-compatible, buffered chat-completions subset is also available
at `/v1/chat/completions`; it defaults to synthetic mock execution. See the
[API integration guide](docs/api.md) for supported fields, explicit live-mode
caps, and unsupported behavior.

The default local store is SQLite for offline development. Set `COMPUTEFLOW_DATABASE_URL` to a `postgresql+psycopg://...` URL for PostgreSQL. Migrations through `0003` are verified on an empty SQLite database; live PostgreSQL verification is pending. For a new empty research database, run `uv run python -m alembic upgrade head` before starting. Existing prototype databases use automatic table creation; back up and inspect their schema before migration or stamping.

Run one API process. The queue, cancellation ownership, and restart recovery are local to that process. Prompts are not retained as raw inputs, but answers can contain prompt fragments. Both servers bind to loopback; remote deployment needs the work in [security.md](docs/security.md).

```sh
uv run python -m pytest -q
uv run python -m ruff check .
npm run check:dashboard
npm run build:dashboard
# Install the isolated Playwright test browser:
npm exec --workspace=apps/dashboard -- playwright install chromium
COMPUTEFLOW_E2E_MANAGED=1 npm run test:e2e --workspace=apps/dashboard
```

To connect a provider, open **Providers → Add API provider**, enter your key and model/price snapshots, then select **Live API** in Live Router. Saving and previewing make no provider call. Live execution requires a recorded per-request estimated cost cap and explicit authorization in the form. See [provider setup and boundaries](docs/PROVIDER_CONNECTIONS.md) and [how the local brain works](docs/LOCAL_BRAIN.md). This is a trusted local single-user feature; keep the dashboard on loopback.

See the [feature status](docs/FEATURES.md), [master spec](COMPUTEFLOW_DEVELOPMENT_SPEC.md), and [current state](docs/DEVELOPMENT_STATE.md). Capped live adapter verification, calibrated utility, isolated code verification, research datasets, statistical analysis, and held-out experiments remain pending.

For the intended download-and-run workflow, multi-provider setup, local credential storage, backups, and network boundaries, see [Self-host ComputeFlow locally](docs/LOCAL_HOSTING.md). Multiple encrypted provider connections are supported in the local UI; hosted accounts and shared workspaces are not part of the first target.

For isolated production-dashboard browser checks after building:

```sh
COMPUTEFLOW_E2E_MANAGED=1 npm run test:e2e --workspace=apps/dashboard
```

This starts temporary API/dashboard processes on ports 18000/13000 with a fresh temporary database and shuts down those processes after testing. It refuses to reuse existing servers. It does not exercise real providers or demonstrate user satisfaction. See [release readiness](docs/RELEASE_READINESS.md) for the remaining product and research acceptance gates.

Latest update: [18 October routing/research status](docs/OPENFLOW_UPDATE_2026-10-18.md). Buffered chat now supports durable `Idempotency-Key` retry protection and routing receipts; additional dataset training is a later phase.

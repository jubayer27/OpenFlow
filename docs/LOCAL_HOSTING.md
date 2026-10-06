# Self-host ComputeFlow locally

## First-release target

ComputeFlow's first product target is a repository users can download, run on
their own computer or private server, and connect to multiple online LLM
provider accounts. It is a **single-user, self-hosted application**: each
installation has its own database, provider credentials, traces, and settings.
Hosted accounts, shared workspaces, tenant roles, and a public hosted service
are not required for this target.

## Requirements and startup

Install Python 3.12+, `uv`, Node.js/npm, and Git. Clone the repository and
install its locked dependencies:

```sh
git clone https://github.com/jubayer27/OpenFlow.git
cd OpenFlow
uv sync --all-groups
npm ci
```

Start the API in one terminal:

```sh
uv run python main.py
```

Start the dashboard in a second terminal:

```sh
npm run dev:dashboard
```

Open `http://127.0.0.1:3000`. The default local database is
`computeflow.db`; the local API is at `http://127.0.0.1:8000`. Both services
bind to loopback by default. See the root README for tests and migration
guidance.

## Connect more than one provider

In **Providers**, add a separate connection for each provider account/key.
You can add multiple models to a connection and multiple connections to the
same installation. The initial built-in presets are OpenRouter and Groq; custom
OpenAI-compatible HTTPS endpoints require the host administrator to add their
host to `COMPUTEFLOW_PROVIDER_HOSTS` before they can be saved.

For each connection:

1. Enter its provider API key in the password field and define exact model IDs.
2. Enter the model limits and price source/date used for local estimates.
   These are user-supplied values, not verified capabilities or guaranteed
   invoice prices.
3. Save without making an inference request. Optionally use **Check metadata
   access**; this checks model-list access only.
4. Select enabled models in **Live Router**, preview the plan, set a finite
   cost cap, and explicitly authorize a live request.

Provider keys are encrypted by the local API and never returned to the
dashboard. The app does not need provider keys in the Git repository, a
dashboard `.env` file, or a browser bundle. Never commit keys, `.env` files, or
the vault key.

## Local data and backups

Requests, traces, model snapshots, and encrypted credentials are stored by the
local installation. The encryption master key defaults to
`.computeflow/provider.key`; losing it makes saved provider credentials
unreadable. Back up the database and vault key together, keep both private, and
test restoring them before relying on a backup. If `COMPUTEFLOW_VAULT_KEY` is
injected from a secret manager, back up that secret under the operator's normal
secret-management policy instead. Do not put the master key in the same public
repository or share it with users of other installations.

Prompts are not retained as raw request inputs by default, but saved answers
and traces can contain prompt fragments. A live request sends its prompt to
the selected external provider. Review provider retention terms and local
backups accordingly.

## Network boundary

Use the app on the same machine with its loopback defaults. It is not currently
hardened for exposure to a LAN or the public internet and has no user accounts,
tenant isolation, or production deployment controls. Do not change bind hosts
or proxy the services to remote users until authentication, network controls,
retention, and deployment security have been separately implemented and
reviewed. Provider credentials are used for outbound HTTPS calls only after a
live request or an explicitly requested metadata check.

## Current limitations

Live provider model IDs, capability limits, and prices must be entered by the
operator and are not independently verified. Each live call requires a finite
best-effort cost cap; this is not a guaranteed provider billing ceiling.
OpenRouter/Groq and compatible APIs currently use a buffered text-completion
subset. Native provider protocols, token streaming, chat history, hosted
accounts, and multi-user workspaces remain future work.

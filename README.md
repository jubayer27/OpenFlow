# OpenFlow

OpenFlow is an AI workspace that runs on your own computer. Use local models for everyday work, add cloud providers when you need them, and set a spending limit before any paid call is made.

## Start

You need macOS or Linux (or WSL), [uv](https://docs.astral.sh/uv/) and Node.js 24 LTS or newer.

```bash
git clone https://github.com/jubayer27/OpenFlow.git
cd OpenFlow
./openflow --install
```

OpenFlow opens at `http://127.0.0.1:3000`. Next time, run `./openflow`. After an update, run `./openflow --build`.

## Quick setup

The first visit opens a short setup that you can skip and reopen from Settings:

1. **Local models.** OpenFlow finds Ollama or LM Studio and connects the models you pick.
2. **Cloud.** Optional. Paste a key, choose a model, and confirm its limits and prices.
3. **Spending limit.** Set a monthly limit for paid calls. It covers Chat, Tasks, the file companion, direct API requests and the workflow proxy. Each paid message or task also has its own limit. Changing the monthly limit takes effect at once.
4. **Ready.** Send a first message, or try the demo without a model.

## What you can do

| Page | Use it to |
| --- | --- |
| Chat | Ask questions and keep conversations |
| Tasks | Work with chosen files and review each edit before it is applied |
| Videos | Turn a topic, a script and your files into a finished video ([guide](docs/VIDEO_STUDIO.md)) |
| Agent | Explore a local project |
| Results | See the answer, model, tokens and cost of each request |
| Connections | Manage local models and cloud providers |
| Advanced | Compound workflows, the model list and research tools |

Conversations, results and encrypted API keys stay on your computer. When you choose a cloud option, that provider receives your message and the context sent with it. Limits use the prices you enter, so a provider's bill can differ.

See [running OpenFlow on your computer](docs/LOCAL_HOSTING.md) for data folders, backups and other options.

## How it works

Every model call reserves its worst-case tokens and cost before it is sent. When usage is known, the reservation is settled. When a provider does not report usage, the amount stays held instead of being counted as zero.

| Part | Code |
| --- | --- |
| Budget ledger and monthly limit | `computeflow/durable_ledger.py`, `computeflow/allowance.py` |
| Planning and routing | `computeflow/planner.py`, `computeflow/task_router.py` |
| Providers and local models | `computeflow/live_provider.py`, `computeflow/connections.py` |
| Workflows and budget proxy | `computeflow/dag.py`, `computeflow/workflow_proxy.py` |
| Videos | `computeflow/video/` |
| Dashboard | `apps/dashboard/` |

OpenFlow is also a research project. This repository does not include the unpublished study records or trained routing weights. Without those weights, the **Verify & adapt** option uses built-in defaults, and tests that check study records are skipped. Routing choices are estimates, and the quality of general chat answers has not been validated.

## Develop

```bash
uv sync --locked --all-groups
uv run pytest -q
uv run ruff check .
npm ci
npm run check:dashboard
npm run build:dashboard
COMPUTEFLOW_E2E_MANAGED=1 npm run test:e2e --workspace=apps/dashboard
```

# ComputeFlow local product handoff

Delivery date: 2026-10-06. Classification: runnable, single-user local research
prototype, verified offline. The source release includes API, dashboard,
dependency locks, migrations, tests and documentation; it includes no local
database, vault key, provider credentials or installed dependencies.

## The intended final outcome

An application submits a prompt with cost, token, call and deadline constraints.
ComputeFlow selects a feasible model/action, reserves resources before dispatch,
observes allowed signals, then stops or replans. A local dashboard explains the
decision and recorded usage. Independent experiments must establish whether
this improves task quality at matched cost and latency; no such improvement
has yet been established.

## Run the delivered application

Extract `releases/computeflow-local-2026-10-06.tar.gz` into a new directory.
Install Python 3.12+, uv and Node.js 24/npm, then from that directory:

```sh
uv sync --locked --all-groups
npm ci
npm run build:dashboard
uv run python main.py
```

In another terminal in the same directory:

```sh
npm run start --workspace=apps/dashboard
```

Open http://127.0.0.1:3000. Start with Live Router's **Format & escalation**
synthetic fixture. Inspect its persisted plans, reservations and trace, then use
Budget Lab and synthetic Experiments. The API is at http://127.0.0.1:8000/docs.
Only one API process is supported.

For real inference, add provider connections in Providers, enter exact model
IDs and sourced limits/prices, select Live API, preview, and authorize a finite
per-request cost cap. See [local hosting](LOCAL_HOSTING.md),
[provider setup](PROVIDER_CONNECTIONS.md), [routing behavior](LOCAL_BRAIN.md)
and the [buffered chat API](api.md). Preview and saving credentials make no
provider call. Real billing is best-effort accounting, not a guaranteed ceiling.

## Verified delivery behavior

- Backend: 50 offline tests, covering reservation admission, unknown usage,
  bounded adaptation, cancellation/recovery, provider encryption, compatible
  adapters, chat requests, migration, and paired backup/restore.
- Dashboard: TypeScript check, production build and eight managed browser
  checks pass. A clean source copy also installs locked Python/Node dependencies
  and builds the production dashboard; its API/dashboard acceptance runs use
  the configured project Python interpreter and a temporary SQLite store.
- Backups: two offline provider connections, saved request and ordered trace
  restore successfully. Corrupt snapshots, wrong keys, public key permissions,
  symlinks and existing destinations are rejected. Backups include the vault
  key and need private storage. No real credentials were used for testing.

These checks are bounded engineering evidence. They do not establish real
provider compatibility, research novelty, quality gains or user satisfaction.
The archive is a source snapshot of the current working tree, not a newly
published GitHub release or a claim that hosted CI ran on these changes.

## What remains before the research/product is final

| Required outcome | Task IDs and missing evidence |
| --- | --- |
| Verified real-provider operation | CF-004/008/020/021: licensed exact pool, official dated snapshots, approved spend cap, two provider smokes and usage/billing fault evidence |
| Quality-informed replanning | CF-017/019/050: independently scored outcomes, held-out quality/uncertainty calibration and isolated verification; assigned tiers remain proxies |
| Complete persistence/accounting proof | CF-006/009/012/038: PostgreSQL invariants, transactional traces, reconciliation and broader recovery/provider fault matrix |
| Reproducible research claim | CF-003/022–027/039–043: closest-method freeze, licensed disjoint datasets, pilot, power/margin decision, shared baselines, held-out runs, ablations, uncertainty and saved-output reproduction |
| Everyday API experience | CF-045: retry-safe idempotency, actual token streaming, disconnect semantics, examples and conversation decisions |
| Local privacy lifecycle | CF-052: documented retention/deletion behavior for answers, traces, experiments, credentials and backups, with outstanding reservations preserved |
| Distributable release | CF-049/051: remaining remote-clone acceptance, selected supported platforms, license/distribution decision and versioned checksummed release/CI provenance |

All remaining work is recorded in [TASKS.md](TASKS.md). Hosted multiuser SaaS
and deferred learned/workload policies remain outside this local delivery.
The next ready offline task is CF-045 idempotency with concurrent/restart retry
tests; live tests wait for a recorded cap and provider credentials. Complete the
remaining CF-003 method/revision/license checks before research freeze.

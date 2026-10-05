# Release readiness and research evidence

Current release classification: local, single-process research prototype with mock workflows and configurable live API connections. Compatible adapters are tested offline only; capped live verification remains open. Mock outcomes are synthetic, live model limits/prices are user supplied and unverified. Hosted multiuser use is unsupported. No user study has run.

## Acceptance gates

| Gate | Acceptance evidence required | Current status / task |
| --- | --- | --- |
| Offline reliability | Backend invariants, production build, isolated browser checks and hosted CI | 39 backend/seven browser checks and hosted three-job run 37305924626 pass on 2d8dfb4; broader fault coverage pending CF-030/038 |
| Real inference | At least two adapter paths with current capability/price snapshots, usage normalization, capped smoke and provider fault cases | OpenRouter/Groq compatible adapters and offline fault checks implemented; official pool and capped live smoke pending CF-004/008/020/021 |
| Persistent recovery | Verified PostgreSQL migrations, transactional traces, single-owner recovery and no accidental redispatch | Partial SQLite only, CF-006/009/012 |
| Local user experience | Clear onboarding, provider setup, meaningful real answers, actionable errors, accessible keyboard/mobile workflows | Mock console only, CF-028/029/030 |
| Public deployment | Separate authenticated users and data, rate limiting, retention/deletion, encrypted secrets, audit logs, backup/restore and deployment security review | Pending CF-044; do not expose current dashboard |
| Research validity | Licensed disjoint data, locked baselines/protocol, independent scoring, raw artifacts and uncertainty/statistical analysis | Pending CF-003/022–027/039–042 |
| User acceptance | Consented study of representative users, prespecified tasks and outcomes, participant counts, failures and measured satisfaction | Not run; no adoption or satisfaction claim supported |

## What the paper can claim

Use bounded statements tied to artifacts: “The offline prototype passed N specified checks on the recorded revision and environment.” Report which faults and workflows those checks cover. Synthetic fixture scores do not measure real-model accuracy or establish budget savings.

After real evaluations, report measured quality, cost, latency, failure rates, uncertainty and the tested workload. After a user study, report observed task completion and satisfaction with the sample size and recruitment method. Retain negative outcomes and limitations. Do not translate these observations into universal correctness, “100% valid,” or “people love using it.”

## Next work

Select the first-release audience (private local app or hosted separate accounts), provider/model pool and explicit maximum development spend. Then implement CF-004/020 with official snapshots and offline adapter contract tests before any paid call. Complete CF-003 before freezing the paper comparison protocol. A user study plan must precede gathering user satisfaction evidence.

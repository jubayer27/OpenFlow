# Release readiness and research evidence

Current release classification: local, single-process, mock-only research prototype. Everyday real AI use and hosted multiuser use are not yet supported. All prices and provider outputs are synthetic. No user study has run.

## Acceptance gates

| Gate | Acceptance evidence required | Current status / task |
| --- | --- | --- |
| Offline reliability | Backend invariants, production build, isolated browser checks and hosted CI | Local checks recorded in SESSION_LOG; CI browser job newly added, CF-002/030/038 |
| Real inference | At least two adapter paths with current capability/price snapshots, usage normalization, capped smoke and provider fault cases | Pending CF-004/008/020/021; provider selection and spend cap needed |
| Persistent recovery | Verified PostgreSQL migrations, transactional traces, single-owner recovery and no accidental redispatch | Partial SQLite only, CF-006/009/012 |
| Local user experience | Clear onboarding, provider setup, meaningful real answers, actionable errors, accessible keyboard/mobile workflows | Mock console only, CF-028/029/030 |
| Public deployment | Separate authenticated users and data, rate limiting, retention/deletion, encrypted secrets, audit logs, backup/restore and deployment security review | Pending CF-044; do not expose current dashboard |
| Research validity | Licensed disjoint data, locked baselines/protocol, independent scoring, raw artifacts and uncertainty/statistical analysis | Pending CF-003/022–027/039–042 |
| User acceptance | Consented study of representative users, prespecified tasks and outcomes, participant counts, failures and measured satisfaction | Not run; no adoption or satisfaction claim supported |

## What the paper can claim

Use bounded statements tied to artifacts: “The offline prototype passed N specified checks on the recorded revision and environment.” Report which faults and workflows those checks cover. Synthetic fixture scores do not measure real-model accuracy or establish budget savings.

After real evaluations, report measured quality, cost, latency, failure rates, uncertainty and the tested workload. After a user study, report observed task completion and satisfaction with the sample size and recruitment method. Retain negative outcomes and limitations. Do not translate these observations into universal correctness, “100% valid,” or “people love using it.”

## Next work

Finish CF-002/030 hosted browser CI verification. Select the first-release audience (private local app or hosted separate accounts), provider/model pool and explicit maximum development spend. Then implement CF-004/020 with official snapshots and offline adapter contract tests before any paid call. Complete CF-003 before freezing the paper comparison protocol. A user study plan must precede gathering user satisfaction evidence.

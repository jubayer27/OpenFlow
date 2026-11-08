# Release readiness and research evidence

Current release classification: local, single-process research prototype targeting repository download and self-hosting by one user with multiple provider connections. Compatible adapters are tested offline only; capped live verification remains open. Mock outcomes are synthetic, live model limits/prices are user supplied and unverified. Hosted multiuser use is explicitly outside the first target. No user study has run.

## Acceptance gates

| Gate | Acceptance evidence required | Current status / task |
| --- | --- | --- |
| Offline reliability | Backend invariants, production build, isolated browser checks and hosted CI | Fresh remote clone at 1a29d50: 255 backend and 12 production browser checks, locked installs, typecheck and build pass on macOS. Next 16.4.5 update also passes build/12 browser checks; npm audit reports zero known vulnerabilities. Last verified hosted three-job run 37305924626 was on 2d8dfb4; latest changes have no new hosted-CI claim |
| Real inference | At least two adapter paths with current capability/price snapshots, usage normalization, capped smoke and provider fault cases | OpenRouter/Groq compatible adapters and offline fault checks implemented; official pool and capped live smoke pending CF-004/008/020/021 |
| Persistent recovery | Verified PostgreSQL migrations, transactional traces, single-owner recovery and no accidental redispatch | Partial SQLite only, CF-006/009/012 |
| Local user experience | Clear onboarding, provider setup, meaningful real answers, actionable errors, accessible keyboard/mobile workflows | Mock workflows and provider configuration/preview pass; real answers and broader accessibility acceptance pending CF-028/029/030 |
| Local self-hosting | Fresh-clone install, multi-provider setup, local key/database backup and restore, safe loopback defaults | Clean source dependency install/build/browser startup and two-provider SQLite/vault restore pass; remote clean-clone acceptance passes on macOS; wider platform matrix pending CF-049; follow `docs/LOCAL_HOSTING.md` |
| Local privacy lifecycle | Defined retention/deletion with credential/backups handling and outstanding accounting preserved | Explicit gap added as CF-052; backup controls and tested conversation active-content deletion exist; broader request/experiment/credential/backup retention controls remain |
| Release distribution | License/access decision, supported platforms, versioned bundle and final-revision CI provenance | Local source archive/checksum supplied; private repository and distribution/provenance decisions remain CF-051 |
| Public deployment | Separate authenticated users and data, rate limiting, retention/deletion, audit logs and deployment security review | Outside first target; do not expose current dashboard |
| Research validity | Licensed disjoint data, locked baselines/protocol, independent scoring, raw artifacts and uncertainty/statistical analysis | Pending CF-003/022–027/039–042 |
| User acceptance | Consented study of representative users, prespecified tasks and outcomes, participant counts, failures and measured satisfaction | Not run; no adoption or satisfaction claim supported |

## What the paper can claim

Use bounded statements tied to artifacts: “The offline prototype passed N specified checks on the recorded revision and environment.” Report which faults and workflows those checks cover. Synthetic fixture scores do not measure real-model accuracy or establish budget savings.

After real evaluations, report measured quality, cost, latency, failure rates, uncertainty and the tested workload. After a user study, report observed task completion and satisfaction with the sample size and recruitment method. Retain negative outcomes and limitations. Do not translate these observations into universal correctness, “100% valid,” or “people love using it.”

## Next work

Continue CF-045 durable retry-safe idempotency and CF-006/009/012 recovery/database gates. Finish CF-049 remote clone/platform acceptance, CF-051 distribution/provenance and CF-052 local retention/deletion. Before live inference, select a model pool and record an explicit spend cap under CF-004/020. Finish the method/license/adaptation checks in CF-003 before freezing the paper comparison protocol. See `docs/FINAL_PRODUCT.md` for the delivered product and complete remaining-gate map.

Current detailed testing/paper handoff: [PRETEST_HANDOFF_2026-11-04.md](research-review/PRETEST_HANDOFF_2026-11-04.md). Account/review inputs and actual benchmark computation remain necessary.

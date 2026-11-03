Prepared <mention-date start="2026-10-07"/> for <mention-page url="https://app.notion.com/p/3f0d183535148116b12bfa6f10516f86"/>. Use this as the research exit checklist; software completion alone does not satisfy experimental completion.
## Work completed in this revision
- [x] Inspect the actual OpenFlow/ComputeFlow implementation and saved research checkpoint.
- [x] Replace the paper’s broad architecture claims with the implemented one-step policy, format-only verification, and supported scorer scope.
- [x] Add 37 source-checked references with IEEE numbered citations and a thematic literature review.
- [x] Add source-reported numerical comparisons with explicit original-condition limits.
- [x] Reproduce all five saved synthetic paper outputs byte for byte and independently check exported mean success and mean recorded cost.
- [x] Run 12 existing research tests and 19 new isolated claim-analysis branch/gate checks: 31 passed; new test file lint passed.
- [x] Record candidate source commits and Apache-2.0 licences for RouteLLM, AutoMix, and Cascade Routing.
**Still pending:** actual licensed benchmark preparation, independent scorers, integrated published baselines, model/price freeze, spending approval, pilot, study freeze, held-out experiments, and final scientific claims. All unchecked tasks require evidence before closure.
## 1. Audit the analysis — CF-053
**Status: IN PROGRESS.** Local offline audit completed on <mention-date start="2026-10-07"/> by Codex; independent scientific review remains pending. No paid model calls were made.
- [x] Exercise supported, unsupported and inconclusive branches; exact −δ boundary, zero cost difference, crossed intervals, one-task/constant differences, missing repeats and synthetic indicators. Fixtures are tests, not real-provider evidence.
- [x] Validate binary scores, finite nonnegative latency, integer micro-USD costs and call counts, terminal statuses, zero scoring for failures, consistent task identities and probability bounds before calculation.
- [x] Block support for uncalibrated plans, mismatched calibration revisions, missing controller measurements, unresolved admissions and unrecognized real cost bases.
- [x] Use complete scheduled-grid denominators. Incomplete success/coverage/mean cost are unavailable; observed-only success is explicitly diagnostic. Unknown costs and missing overhead remain unavailable.
- [x] Check USD conversion, paired differences, savings, uncertainty, clustered repeats, Brier/ECE and interpolated P95 using hand-computed cases. Independently check all 26 aggregate rows from the saved 78-observation synthetic demonstration.
- [x] Cross-check source manifest digests against bundle identity; detect synthetic flags in rows/results/models/execution mode/prices. Label live inputs as declarations requiring provenance review.
- [x] Run 67 focused research/audit tests and 117 full backend tests; targeted Ruff and diff checks pass. Five v2 saved-output exports reproduce byte for byte. One existing Starlette/httpx deprecation warning remains.
- [ ] Independently authenticate protocol, dataset, private labels, model pool, fitted-quality artifact, scorer and source against retained artifacts. Checksums and operator flags cannot establish authenticity.
- [ ] Obtain an independent statistical/code review: task independence, percentile-bootstrap coverage, constant/small samples, tail draw resolution, sensitivity intervals and one-sided non-inferiority interpretation. Reports now expose draw counts, expected draws per tail and constant-difference diagnostics.
- [ ] Freeze the complete primary comparison family before test access. Current correction is across two metrics and budget arms; additional confirmatory comparators require a revised freeze.
- [ ] Back price/baseline/source assertions and pilot-informed power/margin decisions with reviewed artifacts. Free text and Boolean flags alone do not satisfy this requirement.
**Audit receipt:** local `docs/CF053_AUDIT.md`, `tests/test_claim_audit.py` and Session 14 in `docs/SESSION_LOG.md`. No actual benchmark conclusions were produced.
**Retained-artifact follow-up:** a read-only replay/refit check passed 16 consistency checks and reproduced all 78 synthetic scores. Source authentication remains blocked: the recorded `runner.py` hash differs from the saved archive and current file. Preserve this discrepancy; do not replace the original hashes.
**Review preparation:** saved 18 synthetic bootstrap sensitivity checks (three seeds × three draw counts × two arms), including exhaustive 27-resample empirical intervals. Three synthetic test tasks cannot establish real-task independence, population coverage or pilot power.
**Handoff packet:** local `docs/research-review/REVIEW_PACKET.md`, retained receipt, sensitivity receipt, `PRIMARY_FAMILY_DRAFT.json` and `EVIDENCE_REGISTER.json`. The comparison family is explicitly DRAFT/NOT FROZEN; independent reviewer/date, real data/scorers, published adapters, official snapshots and pilot decisions remain missing. Keep the four exit items unchecked. No paid calls.
**Follow-up verification:** 122 backend tests passed, including five new retained-artifact/exact-resampling tests; targeted Ruff and diff checks passed. Both review receipts reproduce. One existing Starlette/httpx deprecation warning remains.
**Close only with:** independent reviewer/date, artifact authentication, statistical sensitivity receipts and resolution of the unchecked items. CF-053 remains open.
## 2. Prepare benchmark data and scorers — CF-022/023
**Status: IN PROGRESS.** Numeric-maths preparation completed locally on <mention-date start="2026-10-07"/>; independent review and final workload/sample decisions remain open. No model calls or spending.
- [x] Verify latest official GSM8K HEAD: `3101c7d5072418e28b9008a6636bde82a006892c`. Retain pinned original train/test files, README, MIT license/copyright, source revision, date, hashes and paper attribution. The official repository is archived; latest available does not mean newly published data. [Official GSM8K source](https://github.com/openai/grade-school-math).
- [x] Prepare real public numeric-maths tasks and separate private labels in Git-ignored `experiments/datasets/gsm8k-v2`. Public prompts contain questions and decimal-only instructions; no solutions. No generated test results were inspected.
- [x] Build deterministic seed-42 groups and separate pools: train 5,224; calibration 1,493; pilot 756; reserved official test 1,319. Preserve official test allocation; digit-masked normalized template groups stay together. Zero overlap under that rule. These pool sizes are not approved pilot/main sample sizes.
- [x] Record transformation/scorer/source hashes, split mapping and no-overwrite checks. Read-only verification reproduces all five prepared artifacts and validates retained source hashes.
- [x] Compare the Decimal runtime scorer with a separate manual Fraction reference parser on 34 synthetic golden cases and all 8,792 source labels: zero disagreements. Fixed malformed thousands-separator acceptance. Decimal-only convention deliberately rejects fractions, units, scientific notation and ambiguous prose; this is not the official GSM8K scorer.
- [x] Run 41 new preparation/scorer tests and 163 full backend tests; targeted Ruff and diff checks passed. One existing Starlette/httpx deprecation warning remains.
- [ ] Obtain independent source/license/redistribution and scorer sign-off. Separate implementation by the same assistant is not independent human validation.
- [ ] Audit semantic near duplicates, problem variants, group independence and pretraining contamination. Exact/template checks cannot establish semantic independence; the official public test is not a hidden/unseen test.
- [ ] Select pilot and main-study subsets using reviewed development decisions; preserve test responses for the frozen main study. Current pools are draft inputs, not a frozen study.
- [ ] Decide the extraction-family scope. If using SQuAD, preserve CC BY-SA 4.0 attribution/derived-data obligations and independently validate content/aliases and EM/F1 adaptations. Current strict JSON equality is not official SQuAD EM/F1. [Official SQuAD site](https://rajpurkar.github.io/SQuAD-explorer/).
- [ ] If adding code/IFEval/summary tasks, implement and independently validate their scorers first; code requires sandbox isolation and strong hidden tests.
**Receipts:** `docs/benchmarks/README.md`, `GSM8K_PREPARATION_RECEIPT.json`, `NUMERIC_SCORER_VALIDATION.json`; source/private files stay local. Earlier `gsm8k-v1` draft is preserved and superseded before execution.
**Close only with:** reviewed licenses/source provenance, semantic/group split audit, independent scorer receipt, resolved workload/sample decisions and frozen manifests. Paid pilot requires separate official model snapshots and owner spending authorization.
## 3. Finalize fair baselines — CF-003/024
**Source preparation follow-up on <mention-date start="2026-10-07"/> — IN PROGRESS:**
- [x] Recheck latest official HEADs for RouteLLM, AutoMix and Cascade Routing; the earlier candidate commits remain current. Retain 24 selected source/license/dependency files with SHA-256, dated acquisition and Apache-2.0 code notices. This is a review snapshot, not complete installed repositories.
- [x] Verify latest paper versions: RouteLLM v4, AutoMix v5, Cascade Routing v3. Paper/code alignment remains to be reviewed; latest versions alone do not establish reproduction.
- [x] Prepare `docs/baselines/SOURCE_RECEIPT.json`, `ADAPTATIONS_DRAFT.json` and interface/fairness notes. No model mappings, fitted policies or thresholds invented.
**Execution status:** SOURCES_PINNED_ADAPTERS_PENDING; zero published reproductions and zero provider calls. RouteLLM MF uses remote embeddings, so invoking the router itself may incur spending. Keep all integration, fit, environment/checkpoint/license and freeze tasks below open.
**Verification receipt:** eight new source tests and 171 full backend tests passed; source checker reports three methods verified, zero reproductions and zero provider calls. Targeted Ruff and diff checks passed; existing Starlette/httpx deprecation warning only.
**Recorded candidate source snapshots; not integrated or reproduced:**
<table fit-page-width="true" header-row="true">
<tr><td>Method</td><td>Candidate commit read from official repository</td><td>Code licence</td></tr>
<tr><td>RouteLLM</td><td>0b64fdafe049e596a3f5657c219329f24af24198</td><td>Apache-2.0</td></tr>
<tr><td>AutoMix</td><td>531af3ee3c4e4f4a53da1ffbc91dec4d6bb73781</td><td>Apache-2.0</td></tr>
<tr><td>Cascade Routing</td><td>1788b904a42aa586d555784be240b344868480d2</td><td>Apache-2.0</td></tr>
</table>
Sources: [RouteLLM](https://github.com/lm-sys/RouteLLM), [AutoMix](https://github.com/automix-llm/automix), [Cascade Routing](https://github.com/eth-sri/cascade-routing). These are retrieved candidates; establish that each commit implements the cited paper version before freezing it. Separately inspect checkpoint, training-data, embedding-model and provider terms.
- [ ] Choose a strong learned-routing comparator and a post-answer or resource-aware comparator. Include BEST-Route/R2-Router where feasible, or justify exclusions before test access.
- [ ] Pin paper versions, code commits, licence files/hashes, environments, checkpoints and dependencies. Resolve differences between paper and repository revision.
- [ ] Write an adaptation manifest for each: preserved algorithm, model pair/pool changes, unavailable features, prompt/scorer changes, tuning budgets and known limitations.
- [ ] Integrate published comparators into the runner. Its current system allowlist contains local policies and research ablations; a manifest label alone cannot execute an external method.
- [ ] Use identical public tasks, permitted model pools, per-request caps, provider conditions and external scorers; distinguish a two-model pair comparison from a three-tier comparison.
- [ ] Charge embeddings, verifiers, meta-verifiers, repeated input, retries, failures and controller calls. Report training/collection expense separately.
- [ ] Tune thresholds on development data only; freeze before test. Document any action truncation or infeasible-budget behavior.
- [ ] Run baseline smoke/consistency tests and inspect sample traces against the original algorithm.
**Close only with:** executable adapters, version/licence/adaptation manifests, development-only tuning record and smoke receipts. Never rename static-router-v0 or cascade-v0 as a published reproduction.
## 4. Select real models, authorize spending and pilot — CF-004/026
**Provider selected:** OpenAI, on <mention-date start="2026-10-07"/>. Draft pair: `gpt-6-luna` (lower-cost candidate) and `gpt-6.1-sol` (stronger candidate). Relative task quality is unmeasured; final pair and settings are not frozen.
- [x] Retain five current official public model/pricing documentation snapshots with URLs/date/hashes. Record standard short-context USD per million tokens: Luna input 0.10/output 0.50; Sol input 2.00/output 10.00, plus documented cache/context/region conditions in the draft. [Official pricing](https://developers.openai.com/api/docs/pricing).
**Receipt:** `docs/models/OPENAI_SELECTION_DRAFT.json`; raw public docs in ignored `experiments/model-snapshots/openai-2026-10-07`. No dated model snapshot IDs were listed on the fetched pages. Account access, terms/complete accounting, settings, adaptation and review remain pending.
**Spending status:** no authorization and zero model/provider calls. Choosing OpenAI does not authorize a pilot. Credentials remain local and must not be pasted into chat or Notion.
- [ ] Select concrete models with differing measured capability/cost; do not infer quality from price or assigned tier.
- [ ] Save official model IDs/version dates, context/output limits, supported features, availability, regional conditions and provider terms.
- [ ] Save dated official input/output/cache/reasoning/tool price evidence, currency and billing units. Hash the snapshot and retain its source URL.
- [ ] Supply provider credentials locally without copying secrets into protocol exports or Notion.
- [ ] **Owner approval required before paid calls:** record authorizer, date, allowed purpose and a finite total USD cap. Define collection, pilot, main, judging, robustness and contingency shares.
- [ ] Preview worst-case admissions and exact token/action feasibility; reject or explicitly redesign infeasible conditions before dispatch.
- [ ] Run a small disjoint pilot within the approved cap. It is development evidence, not the held-out main result.
- [ ] Inspect usage, unknown charges, retries, calibration support, failure/abstention rate, provider latencies, overhead and stopping behavior. Reconcile usage with available provider records.
**Close only with:** official snapshots, owner authorization record, pilot manifest/raw outputs, accounting reconciliation and pilot report. No approval or expenditure was recorded by this manuscript update.
## 5. Freeze the study — CF-027/039
- [ ] Define the primary claim and comparator, independent task unit, family weighting, operating budgets and external quality metric.
- [ ] Justify δ using an application-relevant tolerance and pilot evidence; do not choose it after looking at test scores.
- [ ] Use paired pilot variance/disagreement and cost distributions to justify N and power, including overhead, failure rates and multiplicity. Document the calculation or simulation.
- [ ] Freeze prompts, models, provider/price snapshots, action set, policies, baseline adaptations, scorer, task IDs, repeats/seeds, exclusions and missing-cost rule.
- [ ] Freeze secondary/ablation/robustness contrasts and identify exploratory analyses. Prespecify a latency-specific gate if latency superiority is claimed.
- [ ] Record hashes and a dated independent copy or appropriate preregistration. Confirm no held-out results have been accessed for tuning.
- [ ] Review whether the total authorized budget covers all planned runs and contingency; obtain a revised approval if necessary.
**Close only with:** pilot-based design justification and complete immutable protocol package. frozen=true and a sentence in power_decision are insufficient on their own.
## 6. Run main studies — CF-040
- [ ] Execute full system, fixed policies, integrated published comparators and internal model-only control on the same held-out tasks and budget conditions.
- [ ] Run prespecified ablations: no replanning, fixed tokens, no verification, always verification and no uncertainty; include no escalation/tools where actually supported.
- [ ] Run prespecified model-unavailability/latency-shift robustness and any disjoint-family test.
- [ ] Randomize/interleave order and record load/time blocks; retain all failures, timeouts, abstentions and unknown usage.
- [ ] Inspect durable admissions before resuming interrupted studies; do not redispatch uncertain billable work blindly.
- [ ] Audit task/system/repeat/budget completeness, hashes, violations, hidden-label boundaries and spend reconciliation.
**Close only with:** frozen-protocol-linked raw bundles, complete grids, accounted failures/unknowns and run receipts. Do not tune after seeing test results.
## 7. Produce paper evidence and finish IEEE submission — CF-041/042/043
- [ ] Analyze saved real observations; reproduce table.csv, comparisons.csv, report.json, PAPER_TABLES.md and CLAIM_REPORT.md without provider calls.
- [ ] Reproduce independently in a clean environment; match file hashes where deterministic and independently check arithmetic.
- [ ] Generate quality–cost and quality–latency plots with operating points, uncertainty, family/budget labels and source artifacts. Distinguish point-estimate frontiers from statistical dominance.
- [ ] Report quality/cost differences and intervals, δ, independent N, coverage, failure rate, controller overhead, model/token/verification counts, unknown costs and violations.
- [ ] Build a claim ledger: claim text, comparator, budget, experiment/source hash, interval, barrier, status and limitation. Include negative and inconclusive results.
- [ ] Replace every RESULTS REQUIRED marker using verified artifacts. Do not use Table I’s published maxima as ComputeFlow results.
- [ ] Revise Abstract, Contributions and Conclusion to the actual findings, including a negative/inconclusive outcome if that is what the study shows.
- [ ] Recheck all 37 references, author names, exact cited versions, venue/DOI metadata and first-citation ordering; extend the literature search before submission.
- [ ] Add factual authors/affiliations, contribution/funding/tool disclosures, data/code availability, licence notices and limitations.
- [ ] Choose the venue; use its official IEEE-compatible template, page limits and citation rules. A Notion manuscript is not a final two-column submission PDF.
- [ ] Render and proofread the submission PDF, figures, equations and reference wrapping; check artifact links and anonymization where required.
- [ ] Run a fresh-source reproduction and package permitted source/configuration/data manifests; exclude keys, private labels and unlicensed assets.
**Close only with:** reproducible tables/figures, reviewed claim ledger, complete manuscript and venue-formatted PDF. Publication/submission is a separate user action.
## Saved-output commands
From the OpenFlow repository root, saved synthetic reproduction is:
```sh
.venv/bin/python -m pytest -q tests/test_research.py tests/test_claim_audit.py
.venv/bin/ruff check tests/test_claim_audit.py
.venv/bin/python -m computeflow.research analyze experiments/runs/paper-demo-v1/evaluation experiments/runs/paper-demo-v1/paper-audit-new
```
Use a new destination for each audit. For real evidence, replace the input with the frozen real evaluation bundle; analysis itself does not make provider calls. Synthetic output remains prohibited as scientific performance evidence.
## Exact next action
Complete the independent CF-053 gate/input/statistics review and CF-022/023 licensed task/scorer package while developing CF-003/024 baseline adapters. Obtain official model snapshots and owner-approved spending before any live pilot. Freeze the design before held-out main results.

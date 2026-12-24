# Task ledger

The full task list and dependencies are in Section 17 of the master spec. This file records implementation evidence; only checked tasks are complete.

| ID | Status | Evidence |
| --- | --- | --- |
| CF-001 | DONE | Git initialized; canonical spec, AGENTS, state and README installed; local API and console booted |
| CF-002 | DONE | Locks/private publication verified; 39 backend and seven production browser checks pass locally; hosted runtime/dashboard/browser jobs passed in run 37305924626 on 2d8dfb4 |
| CF-003 | IN_PROGRESS | Latest official RouteLLM/AutoMix/Cascade Routing HEADs and Apache-2.0 source notices reverified 2026-10-07; 24 selected files pinned locally. Latest paper versions v4/v5/v3 recorded with source receipt and interface/adaptation notes in docs/baselines/. Full paper/code alignment, checkpoint/data licenses, environment locking and independent freeze remain |
| CF-004 | IN_PROGRESS | Current study is NVIDIA-only, zero paid USD; owner confirmed free quota/no paid charges on 2026-10-15. Five official model/configuration pages refreshed and hashed; typed generation settings pin requested non-thinking mode. No OpenAI/Groq in this recovery. Hosted weight revision and independent terms/settings review remain limitations |
| CF-005 | IN_PROGRESS | Pydantic budgets, profiles, policies, plans, results, signals and experiment config implemented; full provider/action/manifest contracts remain |
| CF-006 | IN_PROGRESS | SQLAlchemy tables and Alembic 0001; empty SQLite migration test passes; live PostgreSQL gate pending |
| CF-007 | DONE | Success, format/failure recovery, delay, truncation, unknown usage fixtures; runtime/API/UI tests |
| CF-008 | IN_PROGRESS | Integer estimates and offline compatible prompt/completion/reasoning normalization; OpenRouter reported costs vs user-price estimates labeled; live cache/fees/BYOK contracts pending |
| CF-009 | IN_PROGRESS | Database-atomic ledger concurrency and duplicate settlement tests pass on SQLite; PostgreSQL and complete release/reconciliation gate pending |
| CF-010 | IN_PROGRESS | Zero/unbounded deadlines, immediate/queued/in-flight cancellation, shutdown and restart uncertainty tested; real remote cancellation/billing tests pending |
| CF-011 | IN_PROGRESS | Mock/live adapter dispatches follow durable reservation; offline tests inspect reservation before HTTP, unknown/error retention; live billing verification pending |
| CF-012 | IN_PROGRESS | Ordered durable events, cursor replay, redacted input, stored plan diffs; multiworker sequence/transaction hardening pending |
| CF-013 | DONE | Execute, health, requests and trace endpoints pass API integration checks with mocks |
| CF-014 | IN_PROGRESS | Bounded difficulty/family/input/output features; full profile dimensions pending |
| CF-015 | IN_PROGRESS | Mock/live catalogs separate; per-request cost, historical-speed, balanced and unverified assigned-tier priorities; disabled/infeasible models filtered; 43 backend tests and eight browser checks pass; task-specific quality and capability calibration pending |
| CF-016 | DONE | Format/finish signals explicitly separate validity from correctness; tests inspect correctness=not_evaluated |
| CF-017 | IN_PROGRESS | Local JSON verifier counts actions; code execution disabled and boundary documented in security.md |
| CF-018 | IN_PROGRESS | Bounded calls/steps, escalation/cancellation/stops tested; full provider/verifier state matrix pending |
| CF-019 | IN_PROGRESS | Same-tier token increases and format escalation store previous/next plan deltas; calibrated selective policy pending |
| CF-020 | IN_PROGRESS | OpenRouter nonstreaming compatible adapter, encrypted connection UI and offline success/usage/error/overspend checks; capped live smoke pending |
| CF-021 | IN_PROGRESS | Groq preset uses max_completion_tokens and same offline adapter contract; live verification and native/local model protocols pending |
| CF-022 | IN_PROGRESS | Latest official GSM8K HEAD 3101c7d verified 2026-10-07; pinned MIT notice/source hashes and real draft dataset at ignored experiments/datasets/gsm8k-v2. Deterministic groups: 5224 train/1493 calibration/756 pilot/1319 official reserved test; exact/template overlap zero and five artifacts reproduce. Independent license/semantic-contamination review and final workload/sample freeze remain; docs/benchmarks/ |
| CF-023 | IN_PROGRESS | Strict decimal numeric scorer hardened against malformed separators. Separate manual Fraction reference agrees on 34 synthetic golden cases and all 8792 source labels; 41 preparation/scorer tests and 163 backend tests passed. This is a declared decimal-only adaptation, not official GSM8K scoring; independent sign-off and extraction/other-family evaluator decisions remain |
| CF-024 | IN_PROGRESS | Local heuristic baselines remain distinct from published methods. Added tested provider-free source acquisition/check-only CLI and pending adaptation records for RouteLLM MF, AutoMix POMDP and CascadeRouter. Eight source-check tests and 171 backend tests pass. Published reservation-backed adapters/model-specific fits not integrated; no reproductions or model calls |
| CF-025 | IN_PROGRESS | Global cap preview, durable seeded synthetic items, cancel/resume, trace JSON export; separate worker/artifact formats pending |
| CF-026 | IN_PROGRESS | Retained v6 fitting/calibration grid: 320 dispatched records, 310 completed and 10 abstained; 68,219 known provider tokens. Fresh policy comparison halted at 25/200 rows: 22 completed, two abstained, one unknown-usage provider failure retaining 1,227 tokens. Read-only audit and source/artifact hashes verified 2026-11-04; no official-test calls; docs/research-review/READINESS_2026-11-04_v2.json |
| CF-027 | IN_PROGRESS | v0.2 candidate fixes training-feature static threshold, exact caps/settings, fresh paired development variance/power calculation and second-benchmark branch. Quantitative power and independent margin/statistical approval pending |
| CF-028 | DONE | Responsive console, dark/light modes, labeled empty/disconnected/synthetic states; mobile UI check |
| CF-029 | IN_PROGRESS | Local provider create/metadata-check/disable/key-rotation, encrypted vault, manual model/price snapshots and live router UI checked; hosted user isolation and live proof pending |
| CF-030 | IN_PROGRESS | Async submit, SSE cursor replay, cancel and trace navigation checked in local and hosted isolated production browser suite; full reconnection fault matrix pending |
| CF-031 | DONE | Inspector shows saved budget/profile/plans/usage/signals and ordered expandable trace; UI check |
| CF-032 | IN_PROGRESS | Stored overview metrics and immutable policy revisions; complete experiment filters/metric scopes pending |
| CF-033 | DONE | Low/medium/high synthetic runs have separate IDs, actual costs and trace links; UI check |
| CF-034 | IN_PROGRESS | Synthetic config validation, progress persistence and resume; full research config UI pending |
| CF-035 | IN_PROGRESS | JSON raw items/manifest/traces/checksum; Parquet/CSV/CIs/subgroups pending |
| CF-036 | IN_PROGRESS | Ordered trace timeline with plan diffs; richer graph/timing view pending |
| CF-037 | IN_PROGRESS | Proposed claim page; evidence-backed artifact registry and claim transitions pending |
| CF-038 | IN_PROGRESS | Mock faults plus queued cancellation/shutdown and unhandled worker errors with retained reservations tested; complete drift/substitution/real robustness matrix pending |
| CF-039 | IN_PROGRESS | Executable five-system draft and artifact readiness checks prepared; not frozen or executable. Completed development/power and named independent scorer/method/statistical review remain mandatory |
| CF-040 | TODO | Held-out main/ablation/robustness studies |
| CF-041 | TODO | Research frontiers/tables/confidence intervals |
| CF-042 | TODO | Clean saved-output analysis reproduction |
| CF-043 | IN_PROGRESS | Historical venue-neutral paper v0.74 remains preserved. Current retained evidence includes a matching fitted artifact, but no complete independent comparison, power closure, official-test results or independent review. Corrected evidence and exact remaining review/computation steps in docs/research-review/PRETEST_HANDOFF_2026-11-04.md; no submission-ready claim |
| CF-044 | IN_PROGRESS | Local host/origin guards, authenticated API boundary checks, Node production audit and release gates documented; multiuser security and final research/security audit pending |
| CF-045 | IN_PROGRESS | Buffered budgeted completions support durable idempotency, native system/user/assistant roles and complete-context reservation estimates. Conversation history/UI is implemented under CF-054. Offline wire test verifies reservation before dispatch and exact roles; token streaming remains open |
| CF-046–048 | DEFERRED | As specified in Section 17 |
| CF-049 | IN_PROGRESS | Fresh private-GitHub clone at 1a29d50 installed locked Python/Node dependencies, passed 255 backend tests, typecheck/build and 12 managed production browser tests on macOS on 2026-11-04. Existing paired SQLite/vault restore tests pass. Updated Next 16.4.5 workspace also passes build/12 browser checks. Other supported platforms and final published revision CI remain |
| CF-050 | IN_PROGRESS | 2026-11-03: reviewed SRR v1/SCRouter v2 methods and recorded development protocol; isolated paired rescue/harm estimator and four-arm reservation-backed replay implemented. Synthetic-only acceptance: 22 new tests, full suite 224 passed; source/protocol hashes and Ruff/diff checks pass. No production activation or quality/novelty gain. Next: independent protocol review and provenance/split/group/score/usage mapping of a complete development panel before real replay; docs/CF050_METHOD_REVIEW_2026-11-03.md |
| CF-051 | TODO | Decide source distribution/license and supported platforms; produce versioned checksummed releases with final-revision CI provenance. A local source archive alone is not a published release |
| CF-052 | IN_PROGRESS | Conversation active-content/cached-answer deletion implemented and tested with unknown-usage reservations retained. Request/trace/accounting and retry evidence persist; pending conversations cannot be erased. Broader standalone-request/experiment/credential/backup retention controls remain; no secure physical-erasure claim |
| CF-053 | IN_PROGRESS | Local analysis audit plus retained-artifact/review packet in docs/research-review/. 78 synthetic scores and fitted artifact reproduce; 16 consistency checks pass but recorded runner.py hash differs from retained archive/current source. 18 synthetic seed/draw sensitivity checks match exact empirical enumeration; no population coverage claim. Read-only review tools and regression tests added; independent reviewer/authentication and real pilot-informed freeze remain pending. Notion updated; no paid calls |
| CF-054 | IN_PROGRESS | Native role-preserving bounded context, persistent conversations, retry-safe turns, cancellation/recovery, active-content deletion, migration 0004 and /chat implemented. 255-test full suite and fresh-clone 12-browser suite pass; desktop/mobile screenshots checked. Approved live-provider acceptance, streaming/Markdown and wider privacy/platform coverage remain |

| CF-055 | DONE | 2026-11-03: feasible-action cost ranking, cold-start speed cost fallback and single winning-artifact hash; five new regressions, 202 full offline tests, targeted Ruff/diff checks pass. Current source/release receipts and narrowed research direction in docs/CF055_ROUTING_IMPROVEMENTS.md; no model-quality/novelty claim, dependency upgrade or live dispatch |

| CF-056 | DONE | Rescue & Harm dashboard lab at /paired-gain with bounded synthetic replay API, four scenarios, call/token controls, comparative metrics and JSON export. 17 API tests, 241 full backend tests, typecheck/build, eight existing browser checks and two new desktop/mobile browser checks pass. No live-policy activation or provider calls; docs/CF056_DASHBOARD_PAIRED_GAIN.md |

## 2026-10-13 paper follow-up

CF-043 remains IN_PROGRESS: local/Notion v0.71 has corrected implementation semantics, 41 references, four evidence-labelled figures and fresh 171-test verification. See docs/paper/PUBLICATION_READINESS_2026-10-13.md and VERIFICATION_2026-10-13.json. CF-004/026 now have explicit USD 2 aggregate owner paid-testing authorization, saved in docs/models/SPEND_AUTHORIZATION_2026-10-13.json; no live calls/spending. Groq/NVIDIA credentials remain unconfigured. Next is local credential setup, exact model/account/price snapshots, adapter/baseline accounting and bounded cost preview before pilot. Held-out studies and publication remain incomplete; historical runner.py source discrepancy unresolved.

## NVIDIA preparation — 2026-10-13

CF-004/020/021 remain IN_PROGRESS. Groq is saved locally but metadata unverified. NVIDIA Lightning/Super custom-compatible form prepared; credentials/save/metadata/smoke pending. NVIDIA official host admitted without broadening URL rules; 19 offline connection tests and targeted Ruff pass. Selection/source receipt: docs/models/NVIDIA_SELECTION_DRAFT_2026-10-13.json. No NVIDIA inference calls or spend. Owner must enter key and save locally, then verify metadata and actual usage/model/content behavior before research.

## First live pilot — 2026-10-13

CF-026 is IN_PROGRESS: metadata access and three arithmetic smokes pass; 60 real calls on ten disjoint pilot tasks completed at two output allowances. No held-out test execution or estimator fitting. Three reservation underestimates and reasoning-only response misclassification block larger collection; exact next work is CF-008/020/021 provider accounting/truncation regression fixes and a new receipt. Fresh pilot source archive, bundle/grid and CSV arithmetic verified. Shared admissions USD 0.15 of USD 2; recorded estimates are not cash-billing proof. See docs/models/PILOT_RECEIPT_2026-10-13.json. Published baseline integration, train/calibration, paid model, protocol/power/freeze and independent reviews remain open. Preserve immutable pilot and historical synthetic mismatch.

## NVIDIA diagnostics and independent review — 2026-10-14

Four NVIDIA-only service diagnostics used zero OpenAI/Groq calls. GPT-OSS timed out once (usage unknown); Lightning answered the arithmetic request at cap512 after cap64 reasoning truncation; Super answered at cap64. Preserve receipts and the harness correction; do not infer that these checks explain all prior panel errors. CF-026/043 remain IN_PROGRESS. Review plan is explicitly a proposal, not a freeze. No additional panel or official-test collection has run.

## 2026-10-18 current scope

See `OPENFLOW_UPDATE_2026-10-18.md` for corrected research evidence, delivered CF-045 behavior and the later CF-050 dataset contract. Older ledger descriptions of absent fitting or active collection are historical; retained v6 fitting is complete, the 25/200-row comparison is halted. Next engineering task: CF-054 native role-preserving bounded context and conversation storage/UI. No learned general-chat routing or publication-readiness claim.

## 2026-11-04 offline completion and review handoff

| ID | Status | Evidence |
| --- | --- | --- |
| CF-057 | DONE | Latest official stable Next 16.4.5 selected to fix registry-reported advisories in 16.3.8. MIT origin/publication/peer ranges/tarball SHA-256 and integrity pinned in docs/security/NEXT_16_4_5_SOURCE_2026-11-04.json. npm audit zero reported vulnerabilities; typecheck, production build and 12 browser tests pass. Frozen studies unchanged |
| CF-058 | DONE | Read-only resource/source/artifact audit rerun; corrected 320-record completion semantics and terminal unknown usage. Reviewer handoff, blank formative-study/consent/facilitator materials and exact remaining computational/human gates prepared. No inference, spending, independent sign-off, human observations or submission asserted |

Exact next gated research task: obtain provider evidence for the 1,227-token uncertain action and an independent method/statistical decision tied to the current handoff; then prepare a new capped, versioned complete development comparison before any official-test freeze. Published-baseline scope may require further implementation. Human testing uses the draft study pack only after its design/consent/ethics decisions are completed.

## 2026-11-04 owner direction: task-aware multi-model chat

| ID | Status | Evidence / next acceptance |
| --- | --- | --- |
| CF-059 | DONE | Owner product requirements and architecture/delivery/research plan recorded in docs/TASK_AWARE_PRODUCT_PLAN_v0.1.md. This completes planning only; visual redesign deferred by owner. Existing studies and spending constraints retained |
| CF-060 | TODO | Versioned model capability/provenance registry and task/capability request contract; explicit unknown/free/quota status and adapter compatibility; offline fixtures first |
| CF-061 | TODO | Versioned local task profiler with difficulty/context estimates, uncertainty and strict prompt/context/policy boundary; no general-quality claim |
| CF-062 | TODO | Task-conditioned feasible routing with validated quality support or explicit heuristic fallback, per-chat pool/override/free-only settings and governed continuation |
| CF-063 | TODO | Atomic workspace/provider cost/resource/quota reservations and bounded queues across simultaneous chats; concurrency/restart/unknown-usage acceptance before parallel live use |
| CF-064 | TODO | Explicit local text-provider adapter plus supported remote/free/paid adapter verification under current sourced configuration and recorded caps; no implicit paid failover |
| CF-065 | TODO | Image-generation capability/adapter/artifact lifecycle, modality-specific accounting and separate evaluation; synthetic contracts before any provider selection/calls |
| CF-066 | DEFERRED | Owner-requested later visual redesign after routing contracts stabilize: conversation tabs/panes, composer, budget/override, receipts and accessibility/mobile acceptance |
| CF-067 | TODO | Reviewed task-stratified evaluation plan, baselines/ablations and complete evidence for general text/coding/image claims. Existing math study cannot certify these capabilities |
| CF-068 | DONE | Opt-in task-aware heuristic profiler/capability registry/router (`task_aware`, policy task-aware-v1); synthetic tests only, uncalibrated, not default. See docs/CF068_TASK_AWARE_ROUTING.md |
| CF-069 | DONE | Opt-in Local Brain SLM decomposer & BARD-SR (`bard_sr`, policy `bard-sr-v1`) in `computeflow/local_brain.py`: multi-subtask DAG splitter (`local_slm_fn` hook + rule fallback), shadow-priced free/local/paid knapsack allocator, criticality-scaled accuracy floor (`quality_floor`), recovery buffer reservations, and per-node surgical repair + $\Phi_{\mathrm{synth}}$ in `controller.py`. 5 new tests in `tests/test_local_brain.py` pass; uncalibrated, not default |
| CF-070 | DONE | `LocalRoutingBrainModel` + calibrated `LocalBrainArtifact` (Wilson 95% bounds) in `computeflow/local_brain.py`, open-source dataset importer/normalizer (`RouterBench`, `LLMRouterBench`, `TaskBench`, `GSM8K`) in `computeflow/research/brain_dataset.py`, and LoRA SFT + Signed-Gain DPO training CLI in `scripts/train_local_brain.py` (no synthetic dataset generated on disk). 34 focused tests pass; Ruff clean. See `docs/LOCAL_BRAIN_BARD_SR.md` |
| CF-176 | DONE | Fixed the 12 errors of the 2026-12-23 system audit: monthly limit changes apply at once; refused messages no longer lock a chat; free local models ignore a leftover USD cap; proxy streams settle after a client disconnects; cut-off or failed Anthropic, Gemini and OpenAI-compatible streams keep unknown usage; Compound workflow can settle an unknown run; streamed turns can be recovered; dated model versions are accepted; held charges show their reason and can be settled at the real cost; local model tiers use the whole parameter count; limit wording covers Tasks; the proxy applies or rejects request settings. Tests: `tests/test_cf176_system_audit_fixes.py`, `apps/dashboard/tests/system-audit.spec.ts`. Mocked providers only, no paid call |
| CF-177 | DONE | Local production readiness, version 0.3.0: embedding models are never offered or chosen; a provider and its key can be deleted; new local models are offered; Ollama's reported context length and abilities are used and over-long prompts are refused instead of cut; Compound workflow gives local models up to five minutes a step without hidden thinking; one attached file gets a larger reading allowance and partial reading is shown; a second call keeps the tool and image requirement; all saved content can be deleted; automatic backup before a data change; newer data is refused; protective page headers; truthful readiness check; install check on macOS and Linux in CI. Tests: `tests/test_cf177_production.py`, `apps/dashboard/tests/production.spec.ts`. Tried with a real Ollama on Linux. No paid call |
| CF-178 | DONE | Spending limits hold on every paid route, version 0.3.1: two callers can no longer settle one hold twice; the monthly limit also covers `/v1/execute`, `/v1/requests`, the companion and the workflow proxy; a zero cloud price must be confirmed; paid images need a token maximum; prompts above 200,000 tokens are not sent at a one-price rate; OpenAI's service tier is fixed and checked; the token bound covers tokenizers that normalize text; the proxy honours `Idempotency-Key` and stops clients from repeating a paid failure; a call that never left costs nothing; holds from a second crash can be closed; slow or buffered answers may take longer than 30 seconds; long paid streams are read to the end; streamed tool calls carry their index; tool schemas count toward a chat turn's own token limit; one process per database. Tests: `tests/test_cf178_limits.py`. Mocked providers only, no paid call |

Exact next offline product task: import chosen open-source dataset (`withmartian/routerbench` / `microsoft/TaskBench`) via `scripts/train_local_brain.py` to train the local SLM adapter, or proceed to CF-060 capability/provenance contract. Existing account/reviewer gates for the historical paper study remain in force.

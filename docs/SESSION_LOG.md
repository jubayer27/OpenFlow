# Session log

## 2026-10-05 — Session 1

- Goal: bootstrap from a blank PyCharm starter and start the offline mock runtime.
- Starting state: no Git repository; `main.py` only printed a greeting; no implementation checks existed.
- Implemented: typed budgets, synthetic model registry, deterministic profiling/planning, per-request ledger, mock execution, SQLAlchemy request/trace storage, and FastAPI endpoints.
- Validation: configured Python `-m pytest -q`: 4 passed. Ruff check found 7 fixable import/style issues; lint cleanup remains pending.
- Runtime: started Uvicorn on `127.0.0.1:8000`; localhost mock request completed using `mock-small`, with 37 tokens, one model call, and synthetic cost of 7 micro-USD. Request ID: `10afd0cc-a757-4a80-9bc6-7121d23afb36`.
- Service remains running for local inspection. Full dashboard, real adapters, PostgreSQL migrations, cancellation, and replanning remain pending.
- Experiments/provider spend: none.

## 2026-10-05 — Session 2: adaptive controller and research console

- Goal: continue the full research system from the initial single-call mock API, with an OmniRoute-inspired dashboard using actual saved outcomes.
- Implemented: Next.js responsive dark/light console; overview, Live Router, request history/inspector, providers/models, immutable policy versions, Budget Lab, synthetic experiments/results/export, trace timeline, proposed claim page and settings. Bounded adaptive runtime increases tokens after truncation and escalates after format/transient failures. JSON verification counts actions and remains separate from correctness.
- Persistence: SQLAlchemy request/config/policy/model/experiment tables, durable atomic budget ledger/reservations, unique action admission, duplicate settlement rejection, uncertain restart handling, Alembic 0001 and PostgreSQL driver. Existing prototype data preserved.
- APIs: bounded async queue, persisted SSE IDs and replay, cancellation, model enabled-state updates, policy creation, overview, experiment validate/run/status/cancel/resume and checksummed JSON bundle.
- Validation commands/results: configured Python `-m pytest -q`: **15 passed in 5.73s**, with one upstream TestClient deprecation warning. Configured Python `-m ruff check . --fix`: final import issue fixed and zero remaining errors. `npm run check:dashboard`: passed. `npm run build:dashboard`: optimized build passed. `npm run test:e2e --workspace=apps/dashboard`: **5 passed in 11.7s** against the final durable-ledger API. Tests cover escalation→inspection, in-flight cancellation, Budget Lab's three IDs, synthetic experiment/export, and mobile overflow/navigation.
- UI evidence: `artifacts/request-inspector.png`, `artifacts/experiment-results.png`, `artifacts/mobile-models.png` (ignored generated artifacts). The Browser plugin could not load its stale bundled service path; isolated Playwright app tests were used after reading the Browser skill. Initial duplicate test selectors were corrected; final suite passes.
- Environment: API remains running on `127.0.0.1:8000`; dashboard on `127.0.0.1:3000`. Git initialized; all project files remain uncommitted. uv.lock and package-lock.json installed; offline CI configuration added but hosted CI not run.
- Research evidence: synthetic engineering comparisons only. EXP-001–009 have NOT run. No paid calls, externally measured real-model advantage, calibrated utility, or proven novelty.
- Decisions: ADR-007 records the offline controller/console scope, single-process queue, development SQLite, and pending PostgreSQL/research gates.
- Blockers/limits: configured Docker daemon socket unavailable, so live PostgreSQL migration/invariant tests were not run. Real model pool, official prices, credentials/spend cap, closest-method review, disjoint research data, isolated verifier, statistical analysis/Parquet export, and remote security are pending. Complete feature map in `docs/FEATURES.md`.
- Next tasks: CF-003 closest-method review; CF-004 licensed real pool/price snapshots and recorded cap; finish CF-006 PostgreSQL verification when an instance is available. Do not infer research success from synthetic fixture field-match percentages.
- Next commands for local continuation: `uv run python main.py` and, in another terminal, `npm run dev:dashboard`; open `http://127.0.0.1:3000/playground` and choose Format & escalation. Avoid starting duplicates while the existing processes are running.

## 2026-10-05 — Session 3: GitHub preparation

- Owner requested publishing the current project to GitHub, authorizing the initial commit and upload.
- Connected account: jubayer27. No repository remote configured; connector lists no accessible repositories; GitHub CLI is not installed.
- Prepared source, tests, dependency locks, CI, requirements and continuity docs for the initial commit. Local secrets, SQLite databases, dependency directories, generated experiment artifacts, and UI screenshots are excluded.
- Existing validation: Session 2's 15 backend tests, five UI tests, TypeScript check and production build passed. Upload review fixed the standalone typecheck to run `next typegen` before TypeScript; Next-managed next-env.d.ts is excluded per the installed Next.js guide. Runtime behavior is unchanged.
- GitHub upload is pending the repository destination and an authenticated write path. Next task: set the selected remote, push the initial commit, verify its files and CI status.

## 2026-10-05 — Session 4: private GitHub publication (CF-002)

- Owner selected `jubayer27/OpenFlow` and changed the initially public empty repository to private before any upload.
- Verified GitHub API `private=true` and `visibility=private` using Git's existing credential helper. The connected GitHub app cannot currently access this private repository; authenticated Git access works.
- Added HTTPS origin and pushed `main`; GitHub API confirms source commit `b947b6cc7f7aa9602f1f786854618e802aef3025`. Local secrets, databases and generated artifacts remain excluded.
- Hosted CI started: https://github.com/jubayer27/OpenFlow/actions/runs/37284476612 ; status was in progress at verification. No new runtime changes or paid calls.
- Exact next task: CF-002 inspect hosted CI completion and fix any reported failures; then CF-003 closest-method review. Research gates remain incomplete.

## 2026-10-05 — Session 5: product hardening and honest readiness

- Task IDs: CF-002/010/030/038/044. Owner requested everyday-user readiness and paper validity/user-satisfaction claims. No universal validity or satisfaction claims are established; target release audience and real-provider spend cap were requested and remain unanswered.
- Hosted evidence: initial workflow runs 37284476612 and 37284571846 both completed successfully. The expanded browser CI job added this session has not yet been verified remotely.
- Changes: request service handles cancellation before coroutine start, semaphore waiting and immediate shutdown without leaving queued rows; terminal fallback retains uncertain outstanding reservations, excludes exception contents and consumes failed background task exceptions. Empty pre-dispatch outcomes report known zero costs/tokens. Queued experiments recover as interrupted.
- Security: API trusted-host and explicit browser-origin/Fetch Metadata guards; dashboard proxy checks validated incoming Host and same-origin before injecting its server credential. This does not implement user accounts or data isolation. Updated environment examples/security boundaries.
- Reproduction: Playwright can manage production dashboard/API on ports 13000/18000 with a fresh temporary SQLite database; it refuses existing servers and stops its own servers afterward. CI adds this suite and failure traces. Current ordinary local servers were not reachable; no claim that they remain running.
- Validation: configured Python `-m pytest -q`: 22 passed (one upstream TestClient deprecation warning); configured Python `-m ruff check .`: all checks passed. `npm run build:dashboard` and `npm run check:dashboard` pass. Managed production Playwright suite: six passed in 11.5s. `npm audit --omit=dev --audit-level=high`: zero known vulnerabilities; Python/transitive runtime security is not thereby certified.
- Debugging evidence: initial new test had a TypeScript header-union error; fixed with explicit string-header records. First production browser run exposed Next's internal URL normalization rejecting local origins; corrected to validate incoming Host before origin comparison, then all six checks passed.
- Docs: release acceptance matrix and proposed, unrun user-study protocol added. No real model calls, paid spend, real benchmark runs or participant data collected.
- Exact next task: CF-002/030 verify expanded hosted CI; then CF-004/020 select real provider/model pool and official snapshots with an explicit development cap. CF-003 full-paper closest-method review remains the research prerequisite. Hosted user accounts, retention/deletion, PostgreSQL proof, isolated verification and statistical research evidence remain open gates.
- Final hosted evidence: source commit `ce8ae85`, run https://github.com/jubayer27/OpenFlow/actions/runs/37301667088 completed successfully with runtime, dashboard and browser jobs all passing. CF-002 marked DONE; broader product/research tasks remain incomplete. Next task is CF-004/020 provider selection and capped adapter development after the requested audience/provider/cap answers.

## 2026-10-05 — Session 6: local provider APIs and routing brain

- Tasks: CF-008/011/015/020/021/029/044. Owner requested user-configurable provider APIs and an explanation of local routing/cost calculations.
- Implemented: provider configuration/metadata-check/disable/key rotation; write-only SecretStr contracts, redacted validation inputs, Fernet encrypted keys and owner-only local master key outside Git. Migration 0002 adds provider_connections; empty SQLite migration reaches head. Cryptography dependency pinned through uv.lock.
- Adapter: OpenRouter/Groq presets and administrator-allowlisted HTTPS compatible endpoints; one nonstreaming text completion attempt, no redirects/environment proxies, no tools/plugins, gateway fallback disabled. Implicit auto-router variants/compound tools rejected. Model substitutions, unsupported/malformed responses, missing usage, rate/auth errors and timeout retain uncertain reservations. No hidden retries.
- Accounting/routing: every completion reserved before outbound HTTP; mock/live pools separate. Live mode requires a recorded finite cost cap and best-effort accounting. Reasoning tokens are an output subset. OpenRouter reported credit cost vs Groq/custom user-price estimates labeled; overspend stops dispatch. Cheapest feasible model within the preferred tier wins. Prices, limits and tiers are user supplied, not official verified values.
- UI: Providers form supports multiple model snapshots and transient password inputs; Live Router has mock/live choice, model pool, authorization checkbox and preview. Public provider responses contain no keys. Inspector/overview cost labels distinguish recorded data from guaranteed invoices; synthetic experiments remain mock-only.
- Evidence: seven managed production browser checks passed in 12.2s, including provider save, cleared key field, live preview without dispatch and disablement. Production build/TypeScript passed. Backend suite/lint final results recorded below after the last credential/overspend guards. All tests use fake keys, temporary stores and HTTP MockTransport; no real provider metadata or completion requests, paid spend or research evaluation ran.
- Debugging: corrected duplicate result synthetic field and lint issues; new exact label selector included option text, so replaced it with the observed accessible combobox role. No runtime compromise or paid retries.
- Docs: PROVIDER_CONNECTIONS.md, LOCAL_BRAIN.md and ADR-008 explain setup, units/formula, deterministic policy, encryption/endpoint boundaries and uncertainties. README/security/features/spec/readiness updated.
- Exact next task: CF-004/020 choose a real licensed model and official price/limit snapshots, establish explicit development spend cap, then record one capped live smoke and account usage. CF-003 full-paper closest-method review remains prerequisite to paper comparison freeze. Native provider protocols, local insecure endpoints, streaming/chat history, hosted accounts, retention/deletion and full fee/cache contracts remain open.
- Final local validation: configured Python `-m pytest -q`: **39 passed in 6.93s**, one upstream TestClient deprecation warning; configured Python Ruff check passed (final automatic change was import ordering). `npm run check:dashboard` and optimized build passed; seven managed production browser checks passed in 12.2s. Additional regression verifies concurrent first connections share one valid vault. `git diff --check` passes and `.computeflow/provider.key` is confirmed ignored. Hosted provider-feature CI pending upload.
- Final hosted evidence: provider feature source `2d8dfb4` pushed to private OpenFlow; https://github.com/jubayer27/OpenFlow/actions/runs/37305924626 completed successfully, with runtime/dashboard/browser jobs all passing. Paid calls remain zero. Next task remains CF-004/020 official model/price selection and a separately capped live smoke.

## 2026-10-06 — Session 7: compatible chat API foundation

- Task: CF-045, started an OpenAI-compatible developer integration without changing the trusted local, single-user deployment boundary.
- Implemented: `POST /v1/chat/completions` accepts bounded text messages, `computeflow/auto` or an explicit configured model alias, output-token limit, and the default sampling setting. It returns a buffered completion with the actual selected model, persisted request ID, synthetic/live label, labeled cost basis, and usage only when known. Calls run through the existing request service and durable reservation/trace path.
- Safety and scope: execution defaults to deterministic synthetic mock mode. Live mode requires `max_cost_usd`; the existing request admission checks still validate providers and accounting mode. Streaming, tools, multimodal inputs, non-default temperature, idempotency, and conversation persistence are not supported. Unsupported fields are rejected. No live provider call or paid spend occurred.
- Documentation: added `docs/api.md`; README and feature/task/state records link the subset and explicitly describe its limits and retry cost risk.
- Validation: `.venv/bin/python -m pytest -q` — **41 passed** (one upstream Starlette/httpx deprecation warning); `.venv/bin/ruff check .` passed; `git diff --check` passed. Dashboard files were unchanged.
- Exact next engineering task: continue CF-045 with idempotency and resumable token streaming while preserving reservation semantics; then test disconnect/retry behavior. Do not treat trace-event SSE as token streaming. Before live-provider verification, CF-004/020 still needs an explicitly approved spend cap and sourced provider snapshots. CF-003 closest-method review and CF-006 PostgreSQL verification remain open.

## 2026-10-06 — Session 8: self-hosted first-release target

- Product decision from owner: first target is a downloadable Git repository that users host locally and configure with multiple online LLM provider credentials. This is not a hosted multi-tenant service.
- Existing capability confirmed by source inspection: local provider records support multiple encrypted connections and multiple model snapshots per connection; the Providers page supports adding connections; OpenRouter, Groq, and administrator-allowlisted compatible HTTPS endpoints are wired to live mode. Each live inference still needs an operator-entered finite best-effort cost cap.
- Documentation: added `docs/LOCAL_HOSTING.md` for clone/start, multiple provider setup, credential vault/database backups, prompt/provider disclosure, and loopback security boundaries. README, provider/setup, feature, release-readiness, master-spec, task, and state docs now reflect the local single-user target. Hosted accounts/tenant isolation are later scope.
- No runtime code or dependencies changed; no provider metadata or inference requests were made. Existing offline verification remains 41 backend tests and Ruff; these documentation/roadmap changes were not separately tested.
- Exact next engineering task: CF-049 run and document a clean Git-clone setup and multiple-connection UI/API acceptance, then verify paired database/vault backup and restore without exposing credentials. Follow with CF-045 API idempotency and streaming, while retaining reservation rules. No paid smoke without an explicitly approved cap.

## 2026-10-06 — Session 9: request-level routing priorities

- Tasks: CF-015 and CF-045 integration for the local router. Added user-selectable balanced, estimated-cost, historical-speed, and assigned-tier priorities to execute, plan preview, chat-completions options, and Live Router UI.
- Routing behavior: all priorities operate only on feasible enabled models and preserve reservation admission. Cost selects the lowest local price estimate. Speed ranks historical successful settled-call medians for a model after at least three observations within the latest 500 settled events; at cold start it labels and uses estimated-cost fallback. The call round-trip measurement is persisted in the existing trace; failed calls do not train speed ranking.
- Quality limitation: quality priority chooses the user's highest assigned tier and is explicitly labeled an unverified proxy, not measured quality. No quality estimate, performance claim, or price verification was invented. Plan preview and inspector expose each plan's priority and selection basis.
- Tests added: objective candidate selection and fallback, median data extraction with failures excluded, settled latency persistence, API preview behavior, and browser preview acceptance. Validation: full backend suite **43 passed**, Ruff passed, dashboard type-check and optimized production build passed, managed production browser suite **8 passed**. First browser attempt exposed the label locator mismatch; changed the test to use the accessible combobox role and reran successfully.
- No dependency changes or live provider calls.
- Exact next engineering task: CF-049 verify clean clone/install/start, multiple provider connections, and paired database/vault backup-restore; then CF-050 develop task-specific quality estimates using independent evaluation and held-out calibration, retaining uncertainty and no-label-leak boundaries.

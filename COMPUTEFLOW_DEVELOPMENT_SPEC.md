# ComputeFlow — Master Research, Product and Development Specification

> **Canonical project reference for Jubayer and Codex.** Keep this file in the repository root as `COMPUTEFLOW_DEVELOPMENT_SPEC.md`. Read it at the start of every development session. Update the tracking sections at the end of every session.

| Field | Value |
| --- | --- |
| Project | ComputeFlow |
| Working research title | ComputeFlow: Budget-Constrained Runtime Replanning for Multi-Model LLM Inference |
| Owner | Md Jubayer Islam |
| Engineering assistant | Codex |
| First product target | Downloadable Git repository, locally hosted by one user, supporting multiple online provider connections |
| Specification version | 1.0 |
| Updated | 2026-10-06, Asia/Kuala_Lumpur |
| Literature review cutoff | 2026-10-06; selected primary method/evaluation sections in docs/literature_matrix.md, not an exhaustive review |
| Source | Expanded from the supplied `COMPUTEFLOW_DEVELOPMENT_SPEC(1).md`, version 0.2-draft |
| Current phase | P1/P2/P4 — offline controller and research console; research preparation incomplete |
| Implementation status | Local mock workflows and compatible provider adapters checked offline; capped live verification pending; see docs/DEVELOPMENT_STATE.md and docs/TASKS.md |
| Immediate next task | CF-053 finish and validate the offline research package; see docs/RESEARCH_CHECKPOINT.md. CF-045 idempotency, CF-049 clone/platform acceptance, CF-003 baseline freeze and CF-006 PostgreSQL remain gates |
| Research status | Proposed hypotheses; no benchmark results or proven novelty yet |

## Contents

1. [Project identity and scope](#1-project-identity-and-scope)
2. [Current problems and proposed solutions](#2-current-problems-and-proposed-solutions)
3. [Literature and novelty positioning](#3-literature-and-novelty-positioning)
4. [Research questions and hypotheses](#4-research-questions-and-hypotheses)
5. [Formal problem and budget contract](#5-formal-problem-and-budget-contract)
6. [System architecture](#6-system-architecture)
7. [Repository and technology decisions](#7-repository-and-technology-decisions)
8. [Domain and persistence contracts](#8-domain-and-persistence-contracts)
9. [Controller and provider execution](#9-controller-and-provider-execution)
10. [API and client compatibility](#10-api-and-client-compatibility)
11. [OmniRoute-inspired dashboard](#11-omniroute-inspired-dashboard)
12. [Security, privacy and reliability](#12-security-privacy-and-reliability)
13. [Research and evaluation protocol](#13-research-and-evaluation-protocol)
14. [Experiment configuration and evidence](#14-experiment-configuration-and-evidence)
15. [Testing and delivery gates](#15-testing-and-delivery-gates)
16. [Phases and twenty-day implementation sequence](#16-phases-and-twenty-day-implementation-sequence)
17. [Task tracker](#17-task-tracker)
18. [Resources and cost planning](#18-resources-and-cost-planning)
19. [Risks and future research](#19-risks-and-future-research)
20. [Codex continuity contract](#20-codex-continuity-contract)
21. [Live project state and handoff](#21-live-project-state-and-handoff)
22. [Decision, change and session logs](#22-decision-change-and-session-logs)
23. [Definition of done](#23-definition-of-done)
24. [References](#24-references)

---

## 1. Project identity and scope

### 1.1 What we are building

ComputeFlow is a self-hostable inference orchestration system between applications and LLM providers. It chooses an execution plan for each request, observes intermediate outcomes, and revises the plan within an explicit resource budget.

A plan can change **model/provider, output allowance, supported reasoning effort, verification, permitted tools, retries, escalation, and stopping**. The goal is to improve externally measured task quality for a given cost and latency envelope. A Next.js dashboard lets a researcher inspect decisions, run comparisons, and export evidence.

Example: an easy extraction request finishes with a low-cost model and schema validation. A difficult coding request starts with a candidate answer, receives an isolated public-test verification result, and escalates only when the expected benefit justifies the remaining budget. The final hidden evaluator remains outside the controller.

### 1.2 Who uses it

- Researchers studying efficient LLM inference and adaptive computation.
- Developers needing one API across a small, controlled provider pool.
- Teams examining why an answer consumed extra compute or missed a deadline.
- Jubayer and Codex developing, testing and documenting the system.

### 1.3 Scope tiers

| Tier | Included | Exit evidence |
| --- | --- | --- |
| MVP | Mock provider, registry, budget ledger, deterministic planner, execution API, stored traces, minimal live router | Offline end-to-end demo and invariant tests |
| Research core | Adaptive token allocation, calibrated utility estimate, selective verification, replanning, two provider paths, baselines, benchmark runner | Versioned pilot and reproducible comparison artifacts |
| Research dashboard | Overview, providers/models, policies, live router, inspector, budget lab, experiments/results, traces, paper evidence | Every metric links to actual saved data |
| First product delivery | Reliable local install, encrypted multiple-provider connections, everyday chat/API, local privacy and backup controls | Fresh-clone and restore acceptance; capped real-provider verification |
| Later hosted product | Shared workspaces, user accounts, tenant isolation, production deployment and workload budgets | Separate approved scope and security/privacy protocol |

Out of scope for the initial sprint: foundation-model training, a general multi-agent personality platform, blockchain/GPU marketplaces, production billing, enterprise multi-tenancy, Kubernetes fleets, unrestricted autonomous tools, and consumer chatbot features. ComputeFlow remains the compute-orchestration project described by the uploaded source.

### 1.4 Feature admission rule

A feature belongs in the initial build if it improves allocation quality, budget compliance, runtime adaptation, observability/reproducibility, or experimental validity. Dashboard polish supports inspection; it is not the scientific contribution.

---

## 2. Current problems and proposed solutions

These are current engineering challenges and candidate research gaps inferred from the sources in Section 24. They are not claims that every existing system has these limitations.

| Problem | ComputeFlow response | Required measurement / limitation |
| --- | --- | --- |
| Always using a strong model wastes money on easy tasks | Profile task and select a measured capability tier | Cost at matched externally measured quality |
| Routing once cannot react to a weak intermediate answer | Replan after format checks, permitted tests or a calibrated verifier | Gain relative to fixed/model-only routing |
| More tokens or verification can cost more than they help | Estimate marginal utility and compare feasible actions | Ablate token adaptation and verification separately |
| Average budget compliance hides individual overspend | Per-request reservation ledger and optional later workload allocator | Reservation violations and actual-provider overspend reported separately |
| Provider latency and availability change | Deadline-aware admission, health state and bounded fallback | P95 latency, deadline miss and failure recovery rate |
| A judge can be confidently wrong | Calibration, uncertainty-aware stopping and independent final evaluation | Calibration error, false accepts and false rejects |
| Retries, hidden reasoning and cached input distort accounting | Provider-specific normalized usage with frozen price snapshots | Known, estimated and unavailable usage remain distinct |
| A cheaper model may fail on a new domain/language | Stratified validation, held-out family and drift checks | Per-family quality and abstention rate |
| Controller inference itself adds cost | Start with rules; count all profiler/judge/planner calls | Controller dollars and latency included in totals |
| Provider version or prompt changes break reproduction | Store revisions, hashes, exact requests and environment metadata | Replay decision traces; do not promise identical cloud generations |
| Attractive dashboards can display unsupported claims | Claim-to-experiment registry and exportable artifacts | No invented savings, quality or energy cards |
| Prompt injection or tools can change routing policy | Policy separated from prompt content; tools explicitly allowlisted | Adversarial prompts cannot modify caps or credentials |

**Main proposed solution:** a conservative controller that only admits feasible actions, keeps a durable decision/usage trail, and stops or abstains when more compute cannot be justified. Improvement must be tested, not assumed.

---

## 3. Literature and novelty positioning

### 3.1 Selected related work

| Work | Verified relevance | Design consequence |
| --- | --- | --- |
| FrugalGPT, 2023 [R1] | Studies economical LLM cascades | Include a cascade baseline; cascading alone is established |
| RouteLLM, 2024, revised 2025 [R2] | Learns strong/weak model routing from preference data | Include learned/model-only routing where reproducible |
| Optimal test-time compute scaling, 2024 [R3] | Studies how inference computation should vary by problem | Token/reasoning allocation needs its own baseline |
| BEST-Route, 2025 [R4] | Jointly considers model selection and test-time compute | Do not claim joint model-plus-compute allocation as a first |
| Constrained policy optimization for test-time allocation, April 2026 [R5] | Describes budget-constrained allocation using a solve-then-learn pipeline | Compare the controller with a constrained allocation approach |
| WISERouter, July 2026 [R6] | Describes workload-budget routing with offline/online bandit learning | Distinguish our per-request contract from average workload optimization |
| AgentRouter, September 2026 [R7] | Describes heterogeneous routing inside multi-step trajectories | Keep agent workflow routing as a later, explicitly related direction |
| OmniRoute project [R8] | Self-hosted gateway with provider management, compatibility, routing/fallback and observability | Borrow dashboard interaction patterns; build a separate research controller |

The 2026 paper summaries are based on retrieved primary abstracts; treat their results as author-reported and inspect full methods/code before implementing or making comparative claims. Do not infer an absence of replanning or verification from an abstract. Archive versions and complete the overlap review in CF-003.

### 3.2 Candidate contribution

The candidate contribution is **uncertainty-aware, per-request budget-constrained runtime replanning across model choice, token allocation and selective verification, evaluated under provider drift/failure with complete accounting**.

This is a proposed combination and empirical question. It may need narrowing after a full comparison with BEST-Route and newer work. A polished gateway, API compatibility, dashboard, or generic routing is not evidence of research novelty.

### 3.3 Novelty gate

Before claiming novelty:

1. Read the closest papers in full and record assumptions, action spaces, constraints, replanning signals, evaluation and limitations.
2. Identify one precise difference supported by paper sections/code, not marketing summaries.
3. Implement a closest-method comparison or document why reproduction is unavailable.
4. Run a model-only and a joint-compute baseline with equivalent model pools and budgets.
5. Register the hypothesis and evaluation protocol before inspecting the held-out results.
6. If there is no unique method, publish a rigorous systems/evaluation contribution without a “first” claim.

Maintain `docs/literature_matrix.md`: source/version, read status, exact relevant section, reproduced status, overlap, remaining gap, last review date. Refresh monthly while research is active and immediately before submission. Do not automatically change the locked experimental method when a new paper appears.

---

## 4. Research questions and hypotheses

| ID | Question | Proposed hypothesis | Test |
| --- | --- | --- | --- |
| RQ1 | Does multi-dimensional runtime replanning improve quality-cost trade-offs beyond model-only routing? | H1: at comparable external quality, full ComputeFlow lowers total inference cost | Main comparison and model-only ablation |
| RQ2 | When do token adaptation and selective verification justify their overhead? | H2: calibrated selective allocation offers better trade-offs than always-on verification or fixed tokens | Component ablations, family-level results and calibration |
| RQ3 | How robust are the controller's decisions under tighter budgets, domain shift and provider failures? | H3: conservative admission reduces avoidable violations while preserving useful completion | Budget sweep, shift and injected failures |

Success criteria must be preregistered after the pilot and before the held-out run. Suggested starting engineering target: zero internally admitted reservation/call-count violations with mock providers. Scientific improvement has no promised percentage. Define a quality equivalence margin, e.g. an illustrative 1 percentage point on task success, based on pilot variability and domain relevance. Report uncertainty if the sample cannot resolve it.

Primary scope: short reasoning, structured extraction, and isolated coding tasks. Long-context/tool-heavy workflows are extensions. Negative results are valid: if controller overhead exceeds savings or verification harms accuracy, record and explain that result.

---

## 5. Formal problem and budget contract

### 5.1 Sequential decision formulation

For input `x`, the initial budget is:

\[
B=(b_c,b_l,b_t,b_m,b_v,b_u).
\]

These dimensions bound cost, end-to-end deadline, total charged tokens, provider model calls, verification actions and tool actions. State `s_k` contains task features, previous outputs, uncertainty, provider health, and the remaining/reserved budget. An action `a_k` chooses a model, token/effort allowance, verification/tool action or stop.

\[
\max_\pi\; \mathbb{E}[Q(x,y_\pi)]-\lambda_c\mathbb{E}[C_\pi]-\lambda_l\mathbb{E}[L_\pi]-\lambda_o\mathbb{E}[O_\pi]
\]

subject to feasible admission at each step and the declared budget semantics. `O` may be computation time or a separate complexity penalty; if controller cost/time is already inside `C/L`, do not accidentally penalize it twice. Use a consistent objective across comparisons. `Q` is the external task score; the online controller uses a distinct estimate `Q_hat`.

The formulation describes a goal, not proof that PlannerV0 finds the global optimum.

### 5.2 Honest enforcement

| Dimension | Enforceable contract |
| --- | --- |
| Model/tool/verification actions | Atomic counter/reservation limits before dispatch |
| Output allowance | Provider-supported maximum and conservative input estimate; validate provider behavior |
| Total charged tokens | Reserve known input plus maximum chargeable output/reasoning; strict mode rejects unsupported accounting |
| USD cost | Reserve conservative upper bound using a frozen price snapshot; unbounded/unknown charges make strict admission infeasible |
| Latency | Absolute local deadline, admission estimates, transport timeout and cancellation; remote providers may finish/bill after cancellation |
| Actual provider bill | Reconcile reported usage; unknown or late charges are flagged rather than declared zero |

“Hard” means the controller never knowingly dispatches an action exceeding its conservative reservation. It does **not** guarantee remote cancellation, provider billing accuracy, or a network response before the deadline. Return violations and uncertainty explicitly. Never advertise universal zero overspend.

Use integer micro-USD/Decimal for money. `None` means unbounded, `0` means no allowance. Reject negative budgets and non-finite values. Budget changes during execution require a new authorized request/config revision.

### 5.3 Accounting rules

- Count input, output and billable reasoning according to each provider's semantics; avoid double-counting reasoning already included in output.
- A judge/profiler LLM call consumes both model-call and relevant verification/profiling accounting, plus tokens/cost/time.
- Record cache reads/writes and retry/failure charges separately.
- All previous draft answers forwarded to another model are paid input again.
- Local inference has no API charge but consumes time and resources. Report marginal API dollars separately from local estimated infrastructure cost.
- Energy/carbon claims require actual instrumentation and defined hardware/system boundaries; tokens are not measured energy.
- A budget stop can return an explicitly labeled best available answer, partial answer or abstention. Do not label an unverified answer “correct.”

---

## 6. System architecture

```mermaid
flowchart TD
    A["Application / Dashboard"] --> B["API and Admission"]
    B --> C["Profiler and Planner"]
    C --> D["Budget Ledger"]
    D --> E["Executor and Provider Adapters"]
    E --> F["Utility Signals / Verification"]
    F --> G{"Stop or Replan?"}
    G -->|Replan| C
    G -->|Stop| H["Answer / Partial / Abstention"]
    E --> I["Trace Store"]
    C --> I
    F --> I
    I --> J["Experiment Analysis and Evidence"]
```

### 6.1 Component responsibilities

| Component | Input → output | Boundary |
| --- | --- | --- |
| API/admission | Validated request → durable request ID/deadline | Auth, input size, idempotency; no provider logic |
| Registry | Model/config snapshots → eligible models | Real capabilities, prices and adapter revisions |
| Profiler | Prompt/features → bounded task profile | V0 cheap deterministic signals; no access to hidden labels |
| Ledger | Reservation → admitted/rejected action | Single source of spend and counters |
| Planner | Profile/state/budget → next feasible plan | Versioned policy, reason codes, conservative estimates |
| Executor | Admitted action → normalized observation | Bounded calls, timeout, cancellation, usage reconciliation |
| Utility estimator | Permitted observations → calibrated estimate/uncertainty | Never receives held-out hidden tests/answers |
| Verifier | Candidate plus public/allowed checks → result | All latency and resource use accounted |
| Controller | State and observation → stop/replan | Bounded loops and explicit terminal status |
| Telemetry | Structured events → append-only trace | Redaction, monotonic ordering and completeness |
| Benchmark worker | Locked config → raw observations/results | Same provider paths and ledger across systems |
| Dashboard | API data → inspectable views | Never recalculates canonical spend in the browser |

Use a modular monolith for MVP: one API process plus a separate benchmark worker, PostgreSQL, and the dashboard. Redis and distributed queues are optional later additions. The request controller executes one admitted action at a time initially; model racing/parallel sampling requires additional atomic reservation tests.

### 6.2 State and recovery

`queued → profiling → planning → executing → estimating → replanning / completed`

Additional terminal states: `budget_exhausted`, `deadline_exceeded`, `cancelled`, `provider_failed`, `abstained`, `failed`. Persist transitions and unique action IDs. A worker restart marks in-flight remote actions as uncertain until reconciled; do not blindly resubmit billable calls. Exactly-once provider execution is not assumed.

---

## 7. Repository and technology decisions

### 7.1 Chosen stack

| Area | Initial decision | Reason |
| --- | --- | --- |
| Runtime | Python 3.12+, uv, FastAPI, Pydantic v2, httpx | Typed async orchestration and existing Python skills |
| Storage | PostgreSQL, SQLAlchemy 2, Alembic | Transactions, migrations and reliable reservation state |
| Experiment data | Parquet + DuckDB, numpy, pandas/scipy | Portable raw data and reproducible analysis |
| Policy learning | scikit-learn first | Small interpretable utility/cost estimators |
| Dashboard | Next.js App Router, TypeScript, Tailwind, shadcn/ui | Provider-console interaction patterns |
| Frontend data | TanStack Query/Table, Recharts | Live state, filtering and charts |
| Live events | Server-Sent Events with persisted event IDs | Reconnection and request timelines |
| Tests | pytest, Ruff, mypy; Vitest/Playwright for critical UI paths | Ledger/controller correctness and interface verification |
| Telemetry | Structured JSON logs, trace IDs; optional OpenTelemetry | Correlation and overhead measurement |
| Development | Docker Compose for API, worker, database, dashboard | One reproducible development setup |

Resolve supported package versions at bootstrap and commit `uv.lock` and the Node lockfile. The uploaded spec's “Next.js 15+” is a minimum-era recommendation, not a claim of the current latest release. Do not use floating dependency/image tags in research runs.

### 7.2 Intended repository

```text
computeflow/
  AGENTS.md
  COMPUTEFLOW_DEVELOPMENT_SPEC.md
  README.md
  pyproject.toml
  uv.lock
  package.json
  pnpm-lock.yaml
  compose.yaml
  .env.example
  apps/
    api/                    # routes, dependencies, lifespan
    dashboard/              # Next.js UI, generated API types
    worker/                 # benchmark job entrypoints
  computeflow/
    core/                   # typed contracts, errors, state machine
    providers/              # mock, cloud and local adapters
    registry/
    profiler/
    budget/                 # reserve, settle, release, reconcile
    planner/
    policies/               # immutable policy versions
    executor/
    evaluator/              # online signals
    verifier/
    telemetry/
    storage/                # ORM and repositories
  migrations/
  benchmarks/
    datasets/               # manifests, not restricted raw datasets
    evaluators/             # external/hidden evaluators
    baselines/
  experiments/
    configs/
    runs/                   # ignored generated artifacts
    analysis/
    figures/
  docs/
    DEVELOPMENT_STATE.md
    TASKS.md
    SESSION_LOG.md
    literature_matrix.md
    experiment_protocol.md
    api.md
    security.md
    decisions/              # numbered ADRs
  paper/
    claims.yaml
    references.bib
    manuscript/
  tests/
    unit/
    integration/
    research/
    fixtures/
  scripts/
    dev.py
    smoke.py
    run_experiment.py
    reproduce_main_table.py
    export_evidence.py
  CITATION.cff
  LICENSE
```

These paths are proposed, not already created. The initial engineering task materializes the repository and instructions. Do not confuse embedded example files in this document with installed files. The first product delivery is a downloadable, locally hosted single-user app with multiple provider connections; hosted multi-user accounts are later scope.

---

## 8. Domain and persistence contracts

### 8.1 Typed contracts

| Object | Required fields / rules |
| --- | --- |
| `ModelDescriptor` | ID, provider/model/revision, tier, context/output limits, tools/schema/effort support, enabled flag, price snapshot ID, usage semantics, adapter version |
| `ComputeBudget` | USD/token/deadline caps; model/tool/verification limits; `strict` or `best_effort` accounting mode |
| `TaskProfile` | Family, difficulty, reasoning/factuality/context/verification/tool needs in [0,1], output-token estimate, profiler version and uncertainty |
| `ExecutionAction` | Unique ID, model/tool/verify/stop type, model ID if needed, token allowance, effort, reservation ID, reason and metadata |
| `ExecutionPlan` | ID/revision, request ID, feasible actions, profile/budget/policy snapshot, estimated cost/latency/quality, assumptions |
| `ProviderResponse` | Text/structured answer, finish reason, normalized and raw usage, provider request ID, error/retry status, actual model |
| `BudgetLedger` | Consumed/reserved/remaining amounts, price revision, known/estimated flags, action counters and reconciliation state |
| `UtilityEstimate` | Quality estimate, uncertainty/calibration revision, observable signals, failure categories, recommended action |
| `TraceEvent` | Trace/request/action IDs, sequence, UTC timestamp, elapsed monotonic time, event type, redacted payload, plan revision |
| `ExperimentManifest` | Config/dataset/evaluator hashes, Git SHA/dirty flag, models/revisions, price snapshots, seeds, environment, artifact checksums |

Implementation rules: use `Field(default_factory=dict)` for mutable schema defaults, timezone-aware UTC timestamps, integer/Decimal accounting, explicit enums and versioned serialization. Example scores are illustrative, not measured quality.

### 8.2 Core tables

| Table | Key data |
| --- | --- |
| `requests` | Request/trace IDs, prompt hash, optional encrypted prompt reference, family, policy, experiment, deadline, status |
| `plans` | Request ID, sequence, plan/profile JSON, previous plan, reason, estimates |
| `actions` | Unique action ID, plan, type, state, reservation, start/end and provider request ID |
| `budget_reservations` | Request/action, reserved dimensions, price snapshot, settle/release state |
| `model_calls` | Action/provider/model, raw and normalized usage, cost status, timing, error/finish reason |
| `evaluations` | Online versus external role, evaluator revision, score/uncertainty, details |
| `trace_events` | Request ID, sequence, event type and redacted payload; unique `(request_id, sequence)` |
| `models` / `provider_configs` | Capabilities, encrypted credential reference, enabled state and health |
| `price_snapshots` | Immutable price units, valid/retrieved time, source and exclusions |
| `experiments` / `experiment_items` | Manifest, task/repeat/system IDs, resumable statuses, retry history |
| `experiment_metrics` | Metric/subgroup, denominator, aggregate and confidence interval |
| `policy_versions` / `claim_links` | Policy checksum and claim-to-experiment/artifact links |

Use transactional admission, unique action/job identities and database constraints. Run artifact writes through atomic temporary-file rename and checksums. Keep large response payloads in controlled artifact storage when appropriate; store database references.

---

## 9. Controller and provider execution

### 9.1 PlannerV0: complete deterministic baseline first

1. Profile family and difficulty using cheap features: length, requested output structure, code/math indicators and available context.
2. Filter models by context, schema/tools support, health and constraints.
3. Choose an initial tier with configurable example thresholds: `<0.30 small`, `<0.70 medium`, otherwise large. These are starting heuristics, not calibrated research facts.
4. Allocate output allowance from a family estimate and reserve input/output cost.
5. Execute and observe finish reason, parse result and permitted task checks.
6. Decide whether to stop, verify, retry, increase tokens, escalate or abstain.
7. Record why alternatives were rejected and every plan change.

### 9.2 Next-action selection

Enumerate a small finite action set. For each feasible candidate estimate quality gain, incremental cost and latency. Rank with a normalized score such as:

\[
V(a)=\Delta\hat Q(a)-\lambda_c\Delta\hat C(a)-\lambda_l\Delta\hat L(a)-\lambda_r U(a).
\]

`U(a)` penalizes uncertainty. Units/normalization and lambda values are tuned on validation only. Secondary descriptive marginal value is `delta_Q / (delta_cost + epsilon)`; it does not enforce the deadline and must not be the sole decision rule.

```python
# Architectural pseudocode, not a ready-to-run implementation.
while not state.terminal:
    if state.deadline_expired():
        return finalize(state, reason="deadline_exceeded")
    candidates = planner.enumerate_actions(state)
    feasible = ledger.filter_admissible(candidates, state)
    action = planner.select(feasible, state)
    if action is None or action.kind == "stop":
        return finalize(state, reason=state.stop_reason())
    reservation = ledger.reserve_atomic(action)
    try:
        observation = await executor.execute(action, state.remaining_time())
    except ProviderError as error:
        observation = normalize_error_with_known_usage(error)
    ledger.settle_or_mark_uncertain(reservation, observation)
    trace.persist(action, observation, ledger.snapshot())
    state = controller.transition(state, observation)
```

### 9.3 Replanning triggers and stop rules

Triggers: format failure, truncation, permitted test failure, tool contradiction, low calibrated utility, provider failure or insufficient deadline slack. A format check alone does not prove factual correctness. Model-reported confidence alone is insufficient.

Stop when utility meets the calibrated target, no positive-value feasible action remains, the call/step/deadline cap is reached, or state repeats. Limit all loops with both model-call and total-controller-step caps. Return a reason code and uncertainty.

Required plan diff:

```json
{
  "reason": "public_test_failure",
  "previous": {"tier": "small", "max_output_tokens": 800, "verification": "none"},
  "next": {"tier": "medium", "max_output_tokens": 1600, "verification": "public_tests"},
  "expected_delta_quality": 0.12,
  "expected_delta_cost_usd": 0.004,
  "estimate_status": "illustrative",
  "reservation_admitted": true
}
```

### 9.4 Utility estimator evolution

- **V0:** schema validity, finish reason, allowed deterministic checks and conservative family rules.
- **V1:** a small, versioned verifier plus calibration on held-out validation observations; count its spend.
- **V2:** a learned predictor of incremental improvement for candidate actions, trained on independent train/calibration data.

Output: `quality_hat`, uncertainty, signal provenance, calibration version, likely failure mode and suggested action. Never expose final ground-truth/hidden tests to runtime features. Do not optimize and evaluate with the same judge without explicitly reporting circularity.

### 9.5 Provider adapter contract

Implement `generate`, `stream` where supported, `capabilities`, `estimate_reservation`, `normalize_usage`, and `health`. Start with a mock plus one official API or local OpenAI-compatible endpoint; then add a genuinely different provider path. Pin actual model IDs in config; do not hard-code a changing “latest best model.”

Handle 429/5xx with bounded jittered backoff inside the deadline; honor `Retry-After`. Authentication/context/unsupported-parameter errors usually should not retry. Account for attempted calls even when no text arrives. Missing usage is unknown, not free. Provider adapters map effort/token settings only when supported.

For the controlled research path, use direct adapters first. An optional OmniRoute adapter may be added, but hidden gateway fallback changes the actual selected model; enable passthrough routing or capture the final model, retries and cost so attribution remains valid.

---

## 10. API and client compatibility

### 10.1 Internal research API

| Method / path | Purpose |
| --- | --- |
| `POST /v1/execute` | Execute with explicit constraints; bounded synchronous mode |
| `POST /v1/requests` | Create an asynchronous execution, return request ID |
| `GET /v1/requests/{id}` | Final/partial result and durable status |
| `POST /v1/requests/{id}/cancel` | Request cancellation and expose pending reconciliation |
| `GET /v1/requests/{id}/events` | SSE trace events with reconnect support |
| `GET /v1/traces/{trace_id}` | Complete ordered trace |
| `POST /v1/profile` | Profile only |
| `POST /v1/plan` | Estimate plan; no reservation/provider dispatch |
| `GET /v1/models` | Enabled model catalog |
| `GET/POST /v1/policies` | Versioned policy configuration |
| `POST /v1/benchmarks/run` | Validate manifest, then queue benchmark |
| `GET /v1/experiments/{id}` | Progress, metrics and artifact references |
| `POST /v1/experiments/{id}/cancel` | Stop future item admission |
| `POST /v1/experiments/{id}/resume` | Resume unfinished items without overwriting completed results |
| `GET /health/live`, `GET /health/ready` | Liveness and storage/config readiness |

Create OpenAPI from typed contracts and generate dashboard types. `/plan` estimates are not guaranteed quotes. Credential administration belongs to protected routes and never returns stored plaintext secrets.

```json
{
  "prompt": "Find the race condition in this program...",
  "constraints": {
    "max_cost_usd": 0.05,
    "max_latency_ms": 5000,
    "max_total_tokens": 8000,
    "max_model_calls": 3,
    "max_tool_calls": 0,
    "max_verification_calls": 1,
    "accounting_mode": "strict"
  },
  "policy": "computeflow-v0",
  "metadata": {"experiment_id": null}
}
```

Response includes request/trace IDs, status, answer, uncertainty, stop reason, initial/final plan, profile, normalized usage, known/estimated cost, call counters, budget snapshot and violations. A verification model call is included in model-call totals.

### 10.2 Gateway compatibility

Later MVP increment: `POST /v1/chat/completions` with a declared supported subset (`messages`, `model`, supported output cap, temperature and SSE). `model="computeflow/auto"` selects a pinned policy; explicit model selection uses the same ledger. Document unsupported fields and return a clear error rather than silently dropping tools, vision or response formats.

Initial adaptive mode buffers the chosen final answer. Streaming a draft and then replacing it is misleading; expose intermediate events through the research SSE endpoint instead. Direct-model streaming can be separate. Do not claim compatibility with all Codex/IDE clients until the required protocol and tool-call behavior are tested. “Codex” in this specification primarily means the development assistant.

---

## 11. OmniRoute-inspired dashboard

### 11.1 Interpretation of the requested theme

Use OmniRoute as a reference for a provider-management console: persistent sidebar, overview metrics, connected providers, model catalog, routing policies, request logs and API setup. Build ComputeFlow's own interface and research views. The colors below are our proposed design, not a verified description of OmniRoute's exact theme.

Do not fork the gateway by default. Reusing code/assets requires checking the specific revision/license and preserving attribution. The inspected repository describes MIT licensing [R8]; confirm the actual license file before copying components. No association with OmniRoute is implied.

### 11.2 Proposed design tokens and behavior

| Token | Proposal |
| --- | --- |
| Background | `#0B1020` dark navy; light mode also available |
| Surface / border | `#121A2B` / `#253149` |
| Primary / secondary | `#6366F1` indigo / `#14B8A6` teal |
| Success / warning / failure | `#22C55E` / `#F59E0B` / `#EF4444` with text/icons |
| Text | `#E5E7EB`; muted `#94A3B8` |
| Typography | Clear sans-serif, mono for IDs/configs, tabular numbers |
| Layout | Approx. 240 px desktop sidebar; drawer on smaller screens; 8 px spacing scale |
| Charts | Fixed model/system colors; units, uncertainty and denominator visible |
| Accessibility | Keyboard navigation, focus states, labeled controls, contrast checks, reduced motion |

Use compact cards and readable tables rather than decoration. Include loading, empty, disconnected, stale-price, partial-run and error states. First launch shows “No experiments yet,” never fabricated metrics. Demo fixtures carry a persistent **Synthetic demo** label.

### 11.3 Pages and acceptance criteria

| Page / route | Main content | Acceptance |
| --- | --- | --- |
| Overview `/` | Requests, quality, cost, median/P95 latency, escalation, large-tier usage, violations, controller overhead | Filters and experiment scope affect every metric consistently |
| Providers `/providers` | Connect, enable/disable, health, capabilities, credential status | Secrets masked; disabled providers excluded from new plans |
| Models `/models` | Provider/model/tier, version, prices, context, tool/schema support, measured quality/latency | Capability labels distinguished from benchmark evidence |
| Policies `/policies` | Tier thresholds, budgets, verification and fallback settings | Saves create immutable policy revisions |
| Live Router `/playground` | Prompt, policy, model pool, caps, verification/tools toggles, actual response | Live timeline, cancel and trace link; no paid dispatch from preview |
| Requests `/requests` | Filterable statuses, cost/latency, family, model and experiment | Unknown usage visibly distinct from zero |
| Inspector `/requests/[id]` | Prompt access, budget, profile, initial plan, plan diffs, raw usage, estimator and final evaluator | Can reconstruct decisions and trace costs |
| Budget Lab `/budget-lab` | Same prompt under low/medium/high envelopes | Actual separate run IDs; estimates labeled; spend preview before execution |
| Experiments `/experiments` | Dataset/system/config, seed/repeats, global spend cap, run/resume/stop | Config validation before queue; progress survives refresh |
| Results `/experiments/[id]` | Baseline table, confidence intervals, per-family/Pareto/failure views | Raw exports, commit/config hash and manifest attached |
| Trace Viewer `/traces/[id]` | Ordered events/graph, action timing, reasons, plan diff | Persisted sequence is authoritative; timestamps alone do not order |
| Paper Evidence `/evidence` | Claim→experiment→artifact registry | Unsupported claims stay proposed, no “validated” badge |
| Settings `/settings` | API endpoints, auth, retention, price freshness, export | Research metadata separate from provider credentials |

Budget Lab compares completion quality, dollars, wall time, models, charged tokens and reasoning/verifier decisions. When a non-objective prompt has no external score, display the online estimate with its label, not “accuracy.” Every graph offers a CSV/Parquet data export and experiment/config/commit references.

### 11.4 Build order

Shell → Live Router → Request Inspector → Overview → Providers/Models → Policies → Experiments/Results → Budget Lab → Trace graph → Paper Evidence. All research work remains usable through CLI/API before the full dashboard is complete.

---

## 12. Security, privacy and reliability

- Bind local development to loopback; require authentication before any remote dashboard/API exposure.
- Store provider keys server-side with encrypted-at-rest references; mask logs, traces and error responses. No keys in browser bundles, repository or exported experiment manifests.
- Allowlist provider base URLs and restrict outbound access so user-supplied URLs cannot become an SSRF route.
- Treat prompt content as untrusted data. A prompt cannot alter system budget, enabled tools, credentials or policy version.
- Optional code verification runs in a hardened isolated worker with no host secrets/network, strict CPU/memory/process/time limits and read-only inputs. Do not execute generated code directly in the API process. A plain container alone is not a complete hostile-code boundary.
- Redact sensitive prompts by default; full research-prompt retention is opt-in with access control and retention policy. Hashing is not anonymization.
- Distinguish user cancellation from confirmed remote cancellation. Retain uncertainty for potentially billed in-flight calls.
- Add rate limits and bounded worker concurrency. Benchmark runs have a global cap independent of per-request caps.
- Freeze adapter, policy, prompts, pricing and evaluator revisions for each experiment. Health/fallback state changes must be recorded.
- Keep synthetic/mock traces separate from measured cloud/local experiments.

Document threat model, deployment limits, data deletion and artifact sharing in `docs/security.md` before remote deployment. Do not expose the initial research system publicly by default.

---

## 13. Research and evaluation protocol

### 13.1 Datasets and splitting

| Family | Initial source | Final external score |
| --- | --- | --- |
| Short math/reasoning | GSM8K official repository [R10] | Defined numeric answer normalization/exact match |
| Coding | EvalPlus official harness [R11] | Hidden test success/pass@1 in isolated evaluation |
| Structured extraction | Versioned synthetic records with ground-truth schema | Schema validity plus field-level exact match/F1 |

Begin with a 50-task stratified pilot for engineering discovery only. Create disjoint train, calibration/validation and frozen test sets. If using an official test split for the pilot, permanently exclude those items from the final test. Freeze task IDs, checksums, licenses, revision, selection method and evaluator version.

A proposed first main run is 300–600 distinct held-out tasks across three families, subject to a pilot-based cost/power assessment. Use at least three independent generation repeats for stochastic paths when affordable. Repeats are not substitutes for distinct tasks. If the workload is too small, mark results exploratory. Do not fetch restricted datasets automatically or redistribute data without permission/license review.

### 13.2 Baselines

Required simple baselines:

1. Always small.
2. Always medium.
3. Always large.
4. Static difficulty router.
5. Greedy small→medium→large cascade with the same checks.
6. ComputeFlow model-only controller.
7. ComputeFlow full joint controller.

Closest-method baselines: RouteLLM, BEST-Route or an appropriate constrained-allocation method after full review. Match the original protocol when claiming reproduction. If code/data is unavailable or requires retraining for a new pool, label the adaptation and deviations; a heuristic approximation is not a reproduction.

Each baseline passes through the same provider adapter, budget accounting, input/context handling and external evaluators. Publish both budget-constrained results and, where useful, uncapped reference performance. A large-only system that cannot fit a cap is infeasible/abstains; do not grant it hidden extra budget. Include abstentions/failures in denominators and expose coverage.

### 13.3 Ablations

- No task profiler.
- No escalation.
- No runtime replanning: initial plan executes unchanged.
- Fixed output-token allocation.
- No selective verification.
- Always-on verification.
- Model-only action space.
- No uncertainty penalty/calibration.

Escalation and replanning are separate: escalation changes tier; replanning can revise tokens, verification, tools or stopping on the same tier. Keep all other conditions fixed and log precisely what is disabled.

### 13.4 Metrics

| Metric | Definition / reporting rule |
| --- | --- |
| Quality | Task-specific external score; per-family and explicitly weighted aggregate |
| Cost | Total known/estimated inference cost including profiler, controller, verifier, retries and repeated input |
| Latency | End-to-end from admission; median/P95, time to first final token if streaming, timeout treatment |
| Frontier | Quality-cost and quality-latency nondominated configurations |
| Coverage | Completed non-abstained fraction; report conditional quality separately |
| Budget compliance | Controller-admission violations, actual usage violations, deadline misses and unknown charges separately |
| Planner overhead | Wall time and dollars; percentage and absolute values |
| Large-model utilization | Requests with at least one large-tier call / all requests |
| Escalation rate | Requests with a tier escalation / all requests |
| Verification efficiency | Incremental externally evaluated quality per verification cost |
| Calibration | Brier score/ECE with bins and held-out samples, where scores represent probability of success |
| Reliability | Recovery/completion rates under injected provider faults |

`Q/(C+epsilon)` may appear as a secondary descriptive metric, never the sole result. Do not average unrelated quality metrics without stating normalization/weights. Record p95 uncertainty and distinguish timed-out censored durations.

Escalation precision/recall need counterfactual outcomes: run matched no-escalation alternatives on a preregistered subset, outside the controller. Observational traces alone cannot establish that escalation caused improvement. Counterfactual evaluation calls add research expense but are not charged to the original runtime request.

### 13.5 Statistical and experimental controls

- Pair systems on task IDs; use task-level clustered bootstrap so repeats of one task stay together.
- Report 95% confidence intervals and effect sizes, alongside raw task counts and failure counts.
- Randomize/interleave system ordering to limit time-of-day/provider-load effects.
- Use the same model pool, prompts, max context, prices and allowed evaluator signals.
- Tune policies only on train/validation; lock thresholds before test.
- Seeds do not guarantee deterministic remote API output. Store returned text and actual usage for exact analysis reproduction.
- Primary benchmarks disable response caching; a separate warm/cold-cache study may evaluate it.
- Include controller training/data-generation and baseline tuning expense in a separate development-cost table.
- Do not silently exclude expensive failures, cap violations, null usage or incomplete runs.

### 13.6 Robustness matrix

Test low/medium/high budgets, 429/5xx failures, timeout/latency spikes, missing usage, unexpected model substitution, schema failures, context overflow, held-out task family and a small documented language shift. Synthetic fault injection and real observations must appear in separate results.

---

## 14. Experiment configuration and evidence

### 14.1 Example config

Values are illustrative; dataset manifest hashes and model pool IDs must be real before a run.

```yaml
schema_version: 1
experiment:
  id: EXP-001
  name: engineering_pilot
  seed: 42
  repeats: 3
  global_max_cost_usd: 10.00
  concurrency: 2
  cache_mode: disabled

dataset:
  manifest: benchmarks/datasets/pilot_v1.json
  split: pilot
  count: 50
  require_checksum: true

models:
  pool_manifest: experiments/configs/model_pool_v1.yaml
  freeze_prices: true

systems:
  - always_small
  - always_medium
  - always_large
  - static_router
  - greedy_cascade
  - computeflow_model_only
  - computeflow_v0

budget_grid:
  max_cost_usd: [0.005, 0.020, 0.050]
  max_latency_ms: [10000]
  max_total_tokens: [10000]
  max_model_calls: [3]
  max_verification_calls: [1]
  max_tool_calls: [0]
  accounting_mode: strict

evaluation:
  external_evaluator_manifest: benchmarks/evaluators/v1.json
  allow_hidden_labels_in_controller: false
  cluster_bootstrap_samples: 2000

output:
  root: experiments/runs/EXP-001
  formats: [jsonl, parquet]
```

Expand the explicit Cartesian grid and print the expected request/call maximum before execution. A validation run cannot call paid providers. Reserve research evaluation costs under the global experiment cap as well.

### 14.2 Artifact bundle

Each run saves `manifest.json`, resolved config, task IDs/checksums, input/prompt hashes, raw normalized responses, trace JSONL, per-task Parquet, aggregate metrics, failed/uncertain actions, evaluator outputs and artifact checksums. Preserve credentials and private prompts outside public bundles.

Resume key: `(experiment_id, system, task_id, repeat, budget_config_hash)`. Resume unfinished items; never rerun completed paid items silently. A fresh generation replication gets a new experiment ID.

### 14.3 Planned experiments

| ID | Purpose | Current status |
| --- | --- | --- |
| EXP-001 | Engineering pilot and cost/variance estimate | NOT RUN |
| EXP-002 | Held-out main comparison | NOT RUN |
| EXP-003 | Component ablations | NOT RUN |
| EXP-004 | Budget sensitivity and matched-quality frontier | NOT RUN |
| EXP-005 | Provider failure/latency robustness | NOT RUN |
| EXP-006 | Held-out domain/language shift | NOT RUN |
| EXP-007 | Utility calibration and error taxonomy | NOT RUN |
| EXP-008 | Controller overhead and cost decomposition | NOT RUN |
| EXP-009 | Escalation counterfactual subset | NOT RUN |

### 14.4 Claim registry

```yaml
claims:
  - id: CL-001
    text: Runtime replanning lowers cost at comparable task quality.
    status: proposed
    research_question: RQ1
    experiment_ids: [EXP-002, EXP-003, EXP-004]
    artifact_paths: []
    analysis_script: experiments/analysis/main_results.py
    limitation: Requires held-out results and a preregistered equivalence margin.
```

Only transition `proposed → supported / unsupported / inconclusive` after the named evidence exists. Generate paper tables/figures from raw artifacts with scripts, not hand edits. A clean environment must reproduce analysis of saved responses; regenerating cloud outputs is a separate replication.

Failure taxonomy: profiler under/overestimate, wrong model, insufficient tokens, unnecessary/missed escalation, verifier false accept/reject, tight budget, latency spike, controller overhead, evaluation uncertainty, tool failure, unknown. Assign primary and optional secondary causes; uncertain attribution remains uncertain.

---

## 15. Testing and delivery gates

### 15.1 Critical tests

- Decimal/integer pricing, cached/reasoning tokens, missing usage and frozen price changes.
- Atomic concurrent reservations; reserve→settle/release; no double-settlement; restart uncertainty.
- `None` versus zero budgets; exact cap edges; infeasible minimum action; input context overflow.
- Verification consumes model and verification counters; no hidden free profiler/judge calls.
- Deadline expires during backoff, generation, verification and cancellation.
- Provider fails before/after billing; bounded fallback; no duplicated paid action on resume.
- Stop/replan bounds, repeated-state detection, deterministic mock routing and plan diffs.
- Schema validity does not become a factual correctness score.
- Hidden evaluators cannot enter controller features.
- Trace ordering, redaction and database→dashboard consistency.
- Experiment manifests, export checksums, aggregate reproduction and failure denominators.

Use unit tests for ledger/state logic, integration tests with controllable mock adapters and one small manual real-provider smoke when configured. UI tests cover submit→inspect, config validation, reconnect and cancellation. Do not run a paid benchmark on every code change; use frozen replay fixtures in CI and reserve live regressions for policy releases or relevant adapter changes.

### 15.2 Gates

| Gate | Required evidence |
| --- | --- |
| G0 preparation | Repository instructions, literature matrix, scope and task state |
| G1 runtime | Offline mock execution, ledger invariants, migration and persisted trace |
| G2 adaptation | Demonstrated budget-dependent plans, bounded replanning, verification accounting |
| G3 pilot | Baselines share harness; pilot artifacts and cost/variance review |
| G4 research freeze | Closest-work review, locked protocol/model/pricing/config/evaluators |
| G5 dashboard | Real stored data, consistent metrics, trace links and exports |
| G6 publication | Raw evidence, scripts, limitations, citations and clean analysis reproduction |

A failed gate blocks claims that depend on it; update blockers rather than marking the phase complete.

---

## 16. Phases and twenty-day implementation sequence

Twenty days is a focused implementation sequence inherited from the original specification, not a guaranteed publication timeline. At two hours per day, spread these work packages across more weeks. Full research review, repeated evaluation and writing usually continue after the sprint.

| Phase | Work | Completion gate |
| --- | --- | --- |
| P0 | Specification, closest-work review, repository bootstrap | G0 |
| P1 | Contracts, provider mock, ledger, database, API, traces | G1 |
| P2 | Profiler, static planner, utility, bounded adaptation | G2 |
| P3 | Datasets, external evaluators, baselines, pilot | G3 |
| P4 | Research dashboard and integration | G5 |
| P5 | Locked main experiments, analysis and publication bundle | G4 then G6 |
| P6 | Optional advanced research/product extensions | New scoped protocol |

| Day package | Deliverable | Tasks |
| --- | --- | --- |
| 1 | Repository, AGENTS.md, state files and locks | CF-001–002 |
| 2 | Literature overlap review and capability/price decisions | CF-003–004 |
| 3 | Typed contracts, database and migrations | CF-005–006 |
| 4 | Mock adapter and normalized usage/cost | CF-007–008 |
| 5 | Ledger reservations and deadline handling | CF-009–010 |
| 6 | Executor, durable traces and `/execute` | CF-011–013 |
| 7 | Cheap profiler and deterministic static policy | CF-014–015 |
| 8 | Utility signals and isolated verifier contract | CF-016–017 |
| 9 | Bounded replanning, token allocation and plan diffs | CF-018–019 |
| 10 | Real provider paths and tiny smoke | CF-020–021 |
| 11 | Dataset manifests and independent evaluation | CF-022–023 |
| 12 | Common baseline harness and resumable runner | CF-024–025 |
| 13 | Fifty-task pilot and protocol decisions | CF-026–027 |
| 14 | Console shell, providers and models | CF-028–029 |
| 15 | Live Router and Request Inspector | CF-030–031 |
| 16 | Overview, policy revisions and Budget Lab | CF-032–033 |
| 17 | Experiment runner/results UI and exports | CF-034–035 |
| 18 | Trace graph, evidence registry and robustness fixtures | CF-036–038 |
| 19 | Research freeze and first main run if ready | CF-039–040 |
| 20 | Analysis, reproduction and final handoff | CF-041–044 |

Execute the next ready task by dependencies, not by calendar pressure. Publication conclusions wait for complete results. Learning a sophisticated RL controller is not required for the first valid experiment.

---

## 17. Task tracker

Status vocabulary: `TODO`, `IN_PROGRESS`, `BLOCKED`, `DONE`, `DEFERRED`. Initially all engineering tasks are TODO; producing this specification does not complete them. Owner defaults to Jubayer/Codex, with one active task unless independent work is explicitly coordinated.

| ID | Priority | Task and acceptance criterion | Depends on | Status |
| --- | --- | --- | --- | --- |
| CF-001 | P0 | Initialize repo; root spec/AGENTS.md and documented boot commands exist | — | TODO |
| CF-002 | P0 | Add locks, CI lint/mock checks and durable task/state/session files | 001 | TODO |
| CF-003 | P0 | Read closest methods; evidence-based literature/novelty matrix saved | 001 | TODO |
| CF-004 | P0 | Select licensed model paths; capability and frozen price manifests | 003 | TODO |
| CF-005 | P0 | Implement validated/versioned domain contracts | 002 | TODO |
| CF-006 | P0 | ORM/migrations work from an empty PostgreSQL database | 005 | TODO |
| CF-007 | P0 | Mock provider supports success/failure/latency/unknown-usage fixtures | 005 | TODO |
| CF-008 | P0 | Cost/usage normalization handles input/output/reasoning/cache rules | 004,007 | TODO |
| CF-009 | P0 | Atomic reservation/settlement/release with concurrency tests | 006,008 | TODO |
| CF-010 | P0 | Deadline, cancellation and uncertain billing states verified | 009 | TODO |
| CF-011 | P0 | Executor admits only reserved actions; errors retain usage state | 010 | TODO |
| CF-012 | P0 | Durable ordered redacted events and replay/plan diff contracts | 006,011 | TODO |
| CF-013 | P0 | `/execute`, health and trace endpoints run with mock provider | 012 | TODO |
| CF-014 | P0 | ProfilerV0 outputs bounded features without hidden labels | 005 | TODO |
| CF-015 | P0 | PlannerV0 produces deterministic feasible initial plans | 009,014 | TODO |
| CF-016 | P0 | Online signal estimator separates validity from correctness | 015 | TODO |
| CF-017 | P0 | Verifier contract charges resources; code isolation defined | 016 | TODO |
| CF-018 | P0 | Replanning/escalation bounded; all stop reasons tested | 013,017 | TODO |
| CF-019 | P0 | Adaptive tokens and selective verification produce stored deltas | 018 | TODO |
| CF-020 | P0 | First real adapter has usage semantics and tiny smoke evidence | 004,013 | TODO |
| CF-021 | P0 | Second cloud/local path passes the same adapter contract | 020 | TODO |
| CF-022 | P0 | Disjoint dataset manifests, licenses and checksums frozen | 003 | TODO |
| CF-023 | P0 | Independent hidden evaluator and controller separation tested | 017,022 | TODO |
| CF-024 | P0 | All simple baselines execute through one accounting harness | 019,023 | TODO |
| CF-025 | P0 | Runner validates, caps spend, resumes and exports raw items | 024 | TODO |
| CF-026 | P0 | EXP-001 pilot artifacts; failures/cost/variance reviewed | 021,025 | TODO |
| CF-027 | P0 | Evaluation margin/sample size and closest baseline finalized | 003,026 | TODO |
| CF-028 | P1 | Responsive accessible console shell with labeled empty states | 002 | TODO |
| CF-029 | P1 | Providers/Models show capabilities, prices and health securely | 021,028 | TODO |
| CF-030 | P1 | Live Router submit, stream events, reconnect and cancel | 019,028 | TODO |
| CF-031 | P1 | Inspector shows ordered trace, budget, usage and plan diffs | 030 | TODO |
| CF-032 | P1 | Overview and policy revisions use canonical stored metrics | 025,031 | TODO |
| CF-033 | P1 | Budget Lab executes labeled runs with real costs and trace links | 032 | TODO |
| CF-034 | P1 | Experiment UI validates config and survives refresh/resume | 025,028 | TODO |
| CF-035 | P1 | Results export raw data, manifest, CIs and subgroup tables | 034 | TODO |
| CF-036 | P1 | Trace graph uses persisted sequence and action timing | 031 | TODO |
| CF-037 | P1 | Paper Evidence maps proposed/supported claims to artifacts | 035 | TODO |
| CF-038 | P0 | Robustness fixtures cover failure, drift and unknown usage | 026 | TODO |
| CF-039 | P0 | G4 research freeze signed in decision log; configs immutable | 027,038 | TODO |
| CF-040 | P0 | Main/ablation/robustness runs complete or explicitly incomplete | 039 | TODO |
| CF-041 | P0 | Analysis scripts generate tables/frontiers/CIs from artifacts | 040 | TODO |
| CF-042 | P0 | Fresh environment reproduces main analysis with checksums | 041 | TODO |
| CF-043 | P1 | Paper draft, citations, limitations and artifact README | 003,042 | TODO |
| CF-044 | P0 | Security/docs audit, live state and final handoff updated | 037,042 | TODO |
| CF-045 | P2 | Tested chat-completions compatibility subset documented | 019,021 | IN_PROGRESS |
| CF-046 | P2 | Learned incremental-utility policy with held-out calibration | 026,027 | DEFERRED |
| CF-047 | P2 | Optional OmniRoute passthrough adapter with actual-model traces | 021,003 | DEFERRED |
| CF-048 | P2 | Workload-budget allocator and separate research protocol | 040 | DEFERRED |
| CF-049 | P0 | Verify clean Git download, local install/start, multiple provider connections, and paired database/vault backup restore for the single-user self-hosted target | 002,020,029 | IN_PROGRESS |
| CF-050 | P1 | Develop task-specific model quality estimates from independent outcomes and calibrate uncertainty on held-out workloads | 023,026,027 | TODO |
| CF-051 | P1 | Decide license/distribution and supported platforms; versioned checksummed source release with final-revision CI provenance | 002,044,049 | TODO |
| CF-052 | P1 | Local retention/deletion behavior for answers, traces, experiments, credentials and backups; preserve outstanding accounting and verify cleanup | 009,029,044 | TODO |

No task becomes DONE without implementation/artifact path, validation evidence and an updated session entry. Promote deferred work only through a recorded scope decision.

---

## 18. Resources and cost planning

### 18.1 Practical starting setup

Use the existing laptop for API/UI and small mock runs. Cloud API inference avoids requiring a dedicated GPU. Local models are optional and chosen against actual RAM/context needs; hardware capacity has not been verified here. Python/Node, Git, Docker where supported, PostgreSQL and the listed open-source libraries are sufficient for initial development.

Credentials are needed only for real-provider tests. Start with a tiny capped smoke; do not invent keys or use account rotation to bypass quotas. Free tiers are changing offers, not a guaranteed research budget or reproducible model pool.

### 18.2 Expense model

\[
C_{research}=C_{pilot}+C_{train/calibration}+C_{main}+C_{ablations}+C_{robustness}+C_{external\ evaluation}+C_{infrastructure}.
\]

Each term includes repeats and relevant failed calls. Obtain current official prices when selecting providers; store units and the retrieval date. This specification deliberately does not promise a total cloud price without a selected pool/pilot.

Illustrative scale calculation: `300 tasks × 7 systems × 3 budgets × 3 repeats = 18,900 request executions`, before ablations. At an assumed USD 0.01 average per execution this would be USD 189, plus evaluation/development costs. USD 0.01 is an arithmetic assumption, not a provider quote. A maximum of three model calls per request implies up to 56,700 model attempts before separately configured work; reserve verifier/profiler calls within that cap.

Reduce cost by mock-first development, saved-response analysis, a small pilot, stratified sampling, and focused ablations. A run displays worst-case admission cost and refuses to start if it exceeds the configured global cap.

---

## 19. Risks and future research

| Risk | Mitigation / decision |
| --- | --- |
| Proposed novelty overlaps current work | Full closest-method matrix; narrow contribution before main run |
| Verifier bias or reward hacking | Independent evaluation, calibration and false-accept analysis |
| Provider bill differs from estimate | Conservative strict admission, raw usage, uncertain reconciliation |
| Controller adds more latency/cost than it saves | Measure all overhead; compare cheap rules and learned policy |
| Scope expands into a full gateway platform | Keep two adapter paths and research workflows first |
| Reproduction fails after model changes | Saved-output analysis, immutable manifests and explicit replication distinction |
| Insufficient sample/budget | Pilot-based protocol; exploratory label when underpowered |
| Code verification creates a security boundary | Isolated worker; defer execution until containment is verified |
| Dashboard gets ahead of backend | Empty/fixture states labeled; metrics only from canonical store |
| Project state is lost between Codex sessions | Root instructions, committed state logs, task IDs and session handoff |

Future research after the first paper: uncertainty-aware contextual bandits, workload-level fairness/budgets, long-context compression with quality checks, privacy-constrained local/cloud routing, agent-step compute allocation, measured energy-aware orchestration and concurrent action scheduling. Each needs a fresh baseline/literature review. Token compression and agent routing already have related work; do not assume novelty.

---

## 20. Codex continuity contract

### 20.1 What “never forget” means

Codex cannot be guaranteed to remember every conversation or see an unattached file in a new session. Continuity comes from version-controlled project files and an explicit startup routine. Keep this document and root `AGENTS.md` in the working repository. A document in chat alone does not install repository instructions.

This master spec defines scope and interfaces. `docs/DEVELOPMENT_STATE.md` describes actual verified progress; `docs/TASKS.md` is the materialized task ledger; `docs/SESSION_LOG.md` preserves session evidence. If these are not yet present, use Sections 17/21/22 until CF-001 creates them. A newer explicit owner instruction takes precedence over this plan; record resulting changes.

### 20.2 Root AGENTS.md content to install during CF-001

```markdown
# ComputeFlow — instructions for Codex and other repository assistants

Read COMPUTEFLOW_DEVELOPMENT_SPEC.md first. Then read
 docs/DEVELOPMENT_STATE.md, docs/TASKS.md and the latest SESSION_LOG entries.
Check applicable nested AGENTS.md files, git status and relevant commits.

This project builds budget-constrained runtime LLM orchestration plus a
research dashboard. Preserve the research/runtime boundary and task IDs.

Before coding, identify the current phase, highest-priority ready task,
dependencies, acceptance criterion and available evidence. Resume existing
work; do not recreate completed modules. Inspect files before assuming status.

Treat TODO, mocks, generated fixtures, estimates and research proposals as
such. Never fabricate implementation status, benchmark results, citations,
provider prices, model capabilities or Codex memory guarantees.

Count every profiler, verifier, retry and model action in accounting.
Never expose secrets or hidden final-evaluation labels to the controller.
Use conservative reservation and record unknown/late provider usage.

Make a coherent task-sized change. Run relevant affordable checks. Paid
provider/benchmark runs require an already established spend cap and scope.
Do not overwrite uncommitted user changes or silently broaden the project.

Before finishing, update TASKS, DEVELOPMENT_STATE and SESSION_LOG with paths,
validation commands/results, blockers, decisions, exact next task and any
uncommitted work. Update the master spec when contracts/scope change.
Record architectural choices in docs/decisions/. Commit when the owner's
workflow authorizes it; leave a clear handoff otherwise.

At completion report what changed, why, what was checked, limitations and
next task. These repository files are the durable project memory.
```

### 20.3 Startup routine

1. Read root/nested instructions and this spec.
2. Read latest state/task/session/decision files; inspect Git status and relevant implementation.
3. Reconcile disagreement: repository code plus reproducible evidence determines actual completion; do not trust stale checkboxes.
4. State current phase, completed evidence, active blocker and next ready task briefly.
5. Resume the next task through acceptance checks; do not restart the plan from scratch.

### 20.4 End-of-session routine

Record changed paths, task IDs, actual test commands/results, run/config IDs, migrations, decisions, unresolved problems and the exact next command/task. Keep secrets out. If interrupted, mark work incomplete with recovery notes. Update status in one canonical task ledger; mirror only summary phase state here to avoid conflicting trackers.

### 20.5 Reusable continuation prompt

```text
Continue ComputeFlow from its current repository state.
Read AGENTS.md and COMPUTEFLOW_DEVELOPMENT_SPEC.md, then
 docs/DEVELOPMENT_STATE.md, docs/TASKS.md and the latest session log.
Inspect actual code and git status before trusting completion labels.
Tell me the current phase, verified progress, blockers and next ready task.
Implement that task, run relevant checks, then update project state and the
session handoff. Preserve budget accounting and independent evaluation.
Do not invent results or restart completed work.
```

First-session build prompt:

```text
Initialize ComputeFlow using this specification. Start with CF-001 and CF-002:
create the repository structure, root AGENTS.md, state/task/session files,
locked Python/Node setup and offline CI checks. Keep all provider calls mocked.
Then implement the next ready runtime contracts task. Mark only verified work
as DONE and leave the exact next task in DEVELOPMENT_STATE.md.
```

---

## 21. Live project state and handoff

The snapshot below preserves the initial planning state. Current verified engineering progress, remaining gates, and next tasks are maintained in `docs/DEVELOPMENT_STATE.md`, `docs/TASKS.md`, and `docs/SESSION_LOG.md`. Isolated test servers are stopped after acceptance; start the app using README commands. Research experiments EXP-001–009 remain NOT RUN.

```yaml
project: ComputeFlow
state_updated: '2026-10-05'
phase: P0
active_task: null
next_task: CF-001
implementation_verified: false
completed_deliverables:
  - Expanded master research/development specification
verified_engineering_tasks: []
experiments_run: []
blocked_tasks: []
open_dependencies:
  - Choose repository location and initialize bootstrap files
  - Verify closest-method overlap through full-paper review
  - Select real model pool and current official prices
  - Establish explicit real-provider experiment spend cap
last_validation:
  kind: document_structure_and_consistency
  implementation_tests: not_run
next_acceptance:
  - Repository root contains spec and installed AGENTS.md
  - State/task/session files exist and match actual progress
  - Offline bootstrap commands are documented and checked
```

These dependencies do not block offline repository/mock development. Model keys and spend decisions matter only when real inference begins.

Open design decisions: selected provider/model IDs, strict-mode capability support, final verification implementation, closest prior-method reproduction, held-out sample size, and eventual publication venue. None should be silently represented as settled.

---

## 22. Decision, change and session logs

### 22.1 Initial decisions

| ID | Date | Decision | Reason / revisit trigger |
| --- | --- | --- | --- |
| ADR-001 | 2026-10-05 | Keep ComputeFlow as inference orchestration research | Original uploaded project boundary |
| ADR-002 | 2026-10-05 | Build own OmniRoute-inspired console, optional gateway adapter later | Research attribution and manageable scope |
| ADR-003 | 2026-10-05 | Deterministic mock-first controller before learned allocation | Testability and lower initial expense |
| ADR-004 | 2026-10-05 | Separate online estimates from hidden final evaluation | Avoid circular evaluation/leakage |
| ADR-005 | 2026-10-05 | Conservative admission plus explicit billing/deadline uncertainty | External provider constraints cannot be universally guaranteed |
| ADR-006 | 2026-10-05 | Repository files provide Codex continuity | Cross-session conversation memory is not guaranteed |

These are specification decisions; install individual ADR files at bootstrap and revisit with evidence when necessary.

### 22.2 Changelog

| Version | Date | Changes |
| --- | --- | --- |
| 0.2-draft | Supplied source; creation date unspecified | Runtime, research dashboard, experiment and evidence blueprint |
| 1.0 | 2026-10-05 | Added current primary-source review, narrower novelty contract, honest budget semantics, dashboard design, task gates and Codex continuity |

### 22.3 Session entry template

```markdown
## YYYY-MM-DD — Session N
- Phase / task IDs:
- Goal:
- Files changed:
- Implemented behavior:
- Checks run and exact results:
- Experiment IDs / config hashes:
- Decisions / ADR IDs:
- Blockers and unknowns:
- Task status changes:
- Uncommitted work / recovery notes:
- Next task and acceptance:
- Next command:
```

Initial session: source specification reviewed; selected primary references checked; expanded master file produced. No runtime, dashboard, repository bootstrap or paid experiment was implemented/executed in this documentation session.

---

## 23. Definition of done

### Engineering MVP

- [x] Repository instructions and current state files exist.
- [x] Offline mock request executes through API→planner→ledger→executor→trace.
- [x] Model/token/call/deadline rules are validated with explicit uncertainty semantics in offline tests.
- [x] Durable request inspection and bounded cancellation/recovery work in the tested single-process SQLite deployment.
- [x] Minimal dashboard displays actual execution and budget data.

### Research-grade system

- [ ] Different budgets produce inspectable, feasible plans for the same task.
- [ ] Model choice, token allocation and verification/tool allocation are jointly controlled.
- [ ] Runtime replanning and no-replanning/model-only ablations are tested.
- [ ] At least two configured provider paths have verified usage contracts.
- [ ] Controller overhead, retries and verifier costs are included.
- [ ] Closest-work matrix and research protocol are locked before the main test.
- [ ] Baselines share model pool, accounting and independent evaluation.
- [ ] Quality, coverage, cost, latency, compliance and uncertainty are reported.
- [ ] Raw outputs/traces/configs support every displayed result.
- [ ] Every paper claim maps to experiment IDs and scripts.
- [ ] A fresh environment reproduces the main table from saved artifacts.
- [ ] Paper/artifact limitations distinguish observations, estimates and proposals.

### Continuing development

- [ ] Task ledger/state/session log are updated after each session.
- [ ] Architectural changes have decision records.
- [ ] No new feature undermines budget accounting, evaluation separation or reproduction.

---

## 24. References

Checked on 2026-10-05. Use primary documents and official repositories; inspect full text/version/license before reproduction. These links are reference pointers, not evidence that their implementations have been run in ComputeFlow.

- **[R1] Chen, L., Zaharia, M. and Zou, J. (2023).** *FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance.* [arXiv:2305.05176](https://arxiv.org/abs/2305.05176).
- **[R2] Ong, I. et al. (2024; revised 2025).** *RouteLLM: Learning to Route LLMs with Preference Data.* [arXiv:2406.18665](https://arxiv.org/abs/2406.18665). [Official repository](https://github.com/lm-sys/RouteLLM).
- **[R3] (2024).** *Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters.* [arXiv:2408.03314](https://arxiv.org/abs/2408.03314). Import author metadata from the paper for the final bibliography.
- **[R4] Ding, D. et al. (2025).** *BEST-Route: Adaptive LLM Routing with Test-Time Optimal Compute.* [arXiv:2506.22716](https://arxiv.org/abs/2506.22716).
- **[R5] Zhai, Z. et al. (2026).** *Adaptive Test-Time Compute Allocation for Reasoning LLMs via Constrained Policy Optimization.* [arXiv:2604.14853](https://arxiv.org/abs/2604.14853). Primary abstract reviewed; full-method review pending.
- **[R6] Li, Y., Gao, Z. and Lakshmanan, L.V.S. (2026).** *WISERouter: LLM Routing with Workload Budget Constraint.* [arXiv:2607.23765](https://arxiv.org/abs/2607.23765). Primary abstract reviewed; full-method review pending.
- **[R7] Paul, R.K. and Nandy, S. (2026).** *AgentRouter: Heterogeneous Model Routing for Cost-Optimal Multi-Step Agentic Workflows.* [arXiv:2609.22951](https://arxiv.org/abs/2609.22951). Primary abstract reviewed; validate methods and publication metadata before formal citation.
- **[R8] OmniRoute contributors (ongoing).** [Official OmniRoute repository](https://github.com/diegosouzapw/OmniRoute). README describes MIT licensing and gateway features; record the exact code revision and verify LICENSE before reuse. Provider counts and quota headlines are mutable and omitted from our requirements.
- **[R9] RouteLLM contributors.** [Serving and evaluation framework](https://github.com/lm-sys/RouteLLM). Pin revision and adaptation protocol for comparisons.
- **[R10] OpenAI.** [Official grade-school-math / GSM8K repository](https://github.com/openai/grade-school-math). Verify dataset revision/license and split provenance.
- **[R11] EvalPlus contributors.** [Official EvalPlus repository](https://github.com/evalplus/evalplus). Verify harness revision, evaluator isolation and dataset/license terms.

**Project principle:** Build the smallest end-to-end system that can produce trustworthy evidence; preserve the evidence and development state as carefully as the code.


### 2026-10-18 owner direction and implementation checkpoint

Prioritize connected-model prompt routing by cost/priority; additional dataset training follows later. CF-045 adds durable buffered-chat idempotency and receipt/budget fixes. The 320-action fitting collection is complete; its later policy comparison halted at 25/200 rows with one unknown-usage failure. No held-out result or journal readiness. Next: CF-054 native roles, bounded context and conversation storage/UI. Current evidence and later training contract: `docs/OPENFLOW_UPDATE_2026-10-18.md`.


### 2026-11-03 CF-055 efficiency checkpoint

Current owner request: research/release-informed model-code improvements. Feasible-reservation ranking, cold-start speed fallback and calibrated-selection artifact hashing improved offline; 202 tests pass. Current source revisions/releases/licenses/hashes and candidate research next task are documented in `docs/CF055_ROUTING_IMPROVEMENTS.md` and its source receipt. No dependency/model/data refresh selected, inference or study rewrite. Novelty and quality improvements remain unestablished; CF-050 full-method review and development replay design precede a new learned-policy revision. CF-054 remains separate product work.


### 2026-11-03 CF-050 approved research continuation

Owner approved the paired rescue/harm next step. Development protocol and source-method review recorded; isolated paired-gain estimation and one-continuation offline replay implemented with complete/disjoint panels, conservative support/bounds and unknown-usage reservation retention. Full suite 224 passed; only synthetic fitting/replay, no real quality/novelty or production-policy claim. Current report and exact next provenance/mapping/review task: `docs/CF050_METHOD_REVIEW_2026-11-03.md`. Existing study inputs, production routing, dependency locks and provider settings preserved; CF-050 remains IN_PROGRESS.


### 2026-11-03 CF-056 dashboard prototype integration

Owner requested dashboard access to the paired rescue/harm prototype. Research → Rescue & Harm (/paired-gain) now runs bounded synthetic reservation-backed replay with call/token controls and export. Protected API rejects arbitrary files/labels/live overrides. 241 offline tests, dashboard typecheck/build, eight existing browser checks and two new desktop/mobile checks pass. This is interactive synthetic testing; production live routing and research-validation gates are unchanged. See `docs/CF056_DASHBOARD_PAIRED_GAIN.md`; CF-050 real development validation/review remains next.


### 2026-11-04 pre-test/resource checkpoint (CF-049/054/057/058)

Fresh remote clone 1a29d50: locked installs, 255 backend tests, typecheck/build and 12 production browser tests pass on macOS. Native-role bounded conversations, retry-safe history/receipts and active-content deletion are implemented. Next updated in the current workspace to official stable 16.4.5 for security advisories; compatible peers, registry/tarball hashes, zero-known-vulnerability audit and 12 browser checks recorded. Frozen studies retain exact prior versions.

Corrected retained v6 resource evidence: 320 fitting records/model calls, 310 completed and 10 abstained, 68,219 known tokens; comparison remains 25/200 records, known subtotal 5,063 and unknown total with a 1,227-token reservation retained. Fitted artifact and saved source maps match; no new hosted calls or label access. Review/test materials and exact next gated task: docs/research-review/PRETEST_HANDOFF_2026-11-04.md. Independent review/account evidence, complete development/power, required baselines, actual matched benchmarks and final paper analysis remain. No paper-launch or human-study completion claimed.

### 2026-11-04 owner product clarification — CF-059

The product target now explicitly includes extensible supported free-tier/paid/optional local inference connections, independent concurrent conversations and task-aware quality/cost/resource/latency routing. Image generation is an explicitly planned new capability branch with its own adapters/accounting/evaluation. Visual rebuilding is deferred until routing contracts stabilize. See docs/TASK_AWARE_PRODUCT_PLAN_v0.1.md and CF-060–067. This is a requirements/planning revision, not implemented modality support or evidence of novel/optimal routing. Historical study inputs and zero-paid NVIDIA authorization are unchanged; paid connectivity grants no new spending. Exact next offline task: CF-060 capability/provenance and task contracts.

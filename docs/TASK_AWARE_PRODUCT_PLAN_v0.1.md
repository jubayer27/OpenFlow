# Task-aware multi-model chat product — owner direction, v0.1

Recorded 2026-11-04. Planning revision only: the owner requested a complete model/product plan and explicitly deferred the visual redesign. No model, provider, price, dependency or dataset is selected/refreshed by this document. Verify authoritative releases, revisions, licenses, terms, limits and prices before selecting them; preserve all historical frozen study inputs.

## Research-first decision after the broader comparison

Owner delegated the research-direction decision on 2026-11-04. Prioritize a narrow, externally evaluated text-routing and continuation study while the extensible chat platform develops in stages. Use objectively scored text tasks with the existing math workload as an anchor. Add coding or extraction after its scorer, isolation and licensed data are reviewed. Image generation and visual rebuilding follow the initial research decision gate.

The next research deliverable is a go/revise memo based on a current closest-work matrix, source/protocol audit and strongest-baseline comparison. The proposed empirical focus is when task-conditioned continuation produces a positive final-answer gain after controller overhead, repeated input and failures are counted. Provider uncertainty and drift enter the reliability analysis. A method contribution depends on an identifiable mechanism and matched evidence. An empirical systems contribution remains a viable publication route when the strongest results concern failure modes or accounting.

The current Notion audited manuscript reports an exploratory cached development replay in which the existing controller matches a fixed Super-512 action and performs zero escalations. Treat that as an attributed manuscript report pending authentication of its local artifacts. This supports prioritizing the strongest fixed action and a random two-model mixture in the next comparison. Local retained fitting/comparison audit facts remain in the pre-test handoff.

## Current comparison coverage and research implications

Official sources were screened on 2026-11-04. Exact documentation commits, abstract revisions, publication/revision dates, licenses and retained SHA-256 snapshots are recorded in `docs/CF059_CURRENT_SOURCES_2026-11-04.json`. Coverage spans gateway products, learned routing frameworks, task-aware routing, sequential escalation and shared-load scheduling. Source implementation and equation-level audits remain acceptance work for the final shortlist.

| System or work | Established overlap observed in official material | Consequence for our study |
| --- | --- | --- |
| OmniRoute | Its routing documentation includes task-fit, quality, cost, latency and quota/health signals | Include relevant pinned strategies in the product comparison and measure comparable configurations. [Official routing documentation](https://github.com/cheaper-inference/OmniRoute/blob/26bf6812c06afb33abeb877160585050c0f5ca5d/docs/routing/AUTO-COMBO.md) |
| LiteLLM Auto Router | Configured model tiers can be selected from prompt content and routing rules, with evaluation and telemetry workflows | Include a reproducible content/complexity-routing configuration when license/access allows. Record edition-specific access. [Official Auto Router documentation](https://docs.litellm.ai/docs/auto_router) |
| OpenRouter Auto | Its official announcement describes task classification, cost tiers and conversation stickiness | Evaluate as a changing hosted service under its accessible configuration and model-pool restrictions. [Official announcement](https://openrouter.ai/blog/announcements/introducing-the-new-auto-router/) |
| vLLM Semantic Router | The official project presents a programmable model/compute decision layer with quality, latency and cost priorities | Compare the closest compatible policy after a pinned source/configuration audit. [Official repository](https://github.com/vllm-project/semantic-router) |
| RouteLLM | Official framework supports learned model selection and evaluation | Retain a model-only learned baseline with documented model-pair adaptation and overhead. [Official repository](https://github.com/lm-sys/RouteLLM) |
| TRouter, v1 | Task-type-conditioned cost/performance estimation and task-profile-guided synthesis appear in its abstract | Task profiling requires a stronger distinction and transfer evaluation. [Official paper](https://arxiv.org/abs/2604.09377v1) |
| SRR, v1 | Signed rescue/harm escalation is directly described | Compare its exact formulation before selecting any signed-gain mechanism. Current abstract still contains TBD empirical fields. [Official paper](https://arxiv.org/abs/2609.07786v1) |
| SCRouter, v2 | The current abstract combines completion probability with utility/security weighting over model-budget actions | Include both dimensions in the full-method comparison. Reconcile the narrower completion-only descriptions in earlier project notes. [Official paper](https://arxiv.org/abs/2610.18566v2) |
| WISERouter, v1 | Workload-budget contextual-bandit routing appears in the abstract | Use a workload-budget comparison if the paper claims benefits across simultaneous chats. Paper license is CC BY-NC-ND 4.0. [Official paper](https://arxiv.org/abs/2607.23765v1) |
| RouteBalance, v2, revised October 31 | Its abstract combines model routing with load-sensitive assignment | Audit before asserting an original quality/cost/load integration. [Official paper](https://arxiv.org/abs/2606.17949v2) |
| GoodServe, v2, revised November 2 | Its abstract describes output-length/queue prediction and deadline-oriented routing | Keep API black-box and GPU-scheduler assumptions explicit when comparing. The paper carries the arXiv non-exclusive distribution license. [Official paper](https://arxiv.org/abs/2605.16867v2) |

The closest-work audit also retains AutoMix, Cascade Routing, BEST-Route, R2-Router, SaveRouter, RouteFM and the October router critique from the existing publication plan. The matrix must identify observed state, action space, supervision, stop rule, calibrated uncertainty, accounting and validation assumptions. Mark uninspected details unknown. Refresh the comparison at protocol freeze and submission.

### Decision gates

1. Reconcile the current manuscript and runtime against exact sources, including the cached-replay artifacts and current SRR/SCRouter descriptions.
2. Establish a precise mechanism-level difference or choose a clearly scoped empirical systems/evaluation claim.
3. Require complete matched development comparisons against the strongest fixed action, random mixture, heuristic/model-only routing, conditional-success and closest feasible published methods. Select the confirmatory comparator before final test access.
4. Retain a learned component only when development evidence justifies its overhead. Include all calls, estimation/verifier work, repeated inputs, failures and unknown usage.
5. Review task-stratified quality/resource frontiers, harms, calibration, latency and budget violations. Complete power and independent review before final studies.
6. Choose the venue and finalize claims from the measured contribution. Revise the research direction when gains disappear or the closest work establishes the same mechanism.

The local assistant architecture uses a locally hosted conversation and routing layer with optional local inference. Selection of a particular local router model follows accuracy, license, hardware-cost and latency measurements.

## Product goal and user flow

A locally hosted chat workspace connects an extensible pool of supported free-tier, paid and optional local models. A user can keep multiple independent conversations open. For each turn, the system identifies the task and chooses an eligible action expected to meet that task's quality needs within the user's cost, latency, context and resource limits. It explains the route and records actual usage or uncertainty. The owner can override the model or restrict a conversation's pool.

“Best” means the best-supported feasible estimate for the specific task and constraints. Neither a free label nor a paid label establishes quality, availability or suitability. Long code does not automatically require a paid model; image generation requires a compatible image-generation capability, not merely a text model. Provider free tiers can have quotas, rate limits, variable availability and data-use conditions. No unlimited capacity or always-available free model is promised.

Suggested flow:

1. The owner adds a supported provider/key or explicitly configured local endpoint; selects its models; records verified capabilities, versions, rates, quota information and permitted data handling.
2. The user opens one of several independent conversations and chooses Auto or a model override, budget, priority and allowed provider pool. Free-only and paid-allowed are distinct settings; paid access is opt-in and capped.
3. The router inspects the current instruction plus a bounded, relevant, role-preserving context. It predicts task type, required capabilities, context/output needs and uncertainty.
4. The system filters incompatible/unavailable/unapproved actions, estimates task-specific quality and full action cost, admits a feasible action, durably reserves it, then dispatches.
5. An online check can observe completion, format, truncation or a permitted verifier. A continuation requires estimated benefit, remaining budget and a new reservation; it is never triggered just because a paid model is idle.
6. The answer or image is returned with model identity, route reason, context omission, latency, actual/unknown usage and cost basis. Cancellation/retry recovery retains original accounting. A user may continue in another chat without mixing their histories.

## What already exists and what must be built

| Area | Current evidence | Planned extension |
| --- | --- | --- |
| Chat | Buffered native-role text, independent durable conversations, retry-safe turn IDs, bounded context, cancellation and receipts | Open conversation tabs/panes, per-chat provider pool/preferences, safer compact receipts; redesign later |
| Providers/models | Encrypted API keys, compatible text adapters, configured aliases/limits/prices and enable controls | Capability/version/price provenance registry; explicit free/quota/availability status; optional local inference adapter |
| Routing | Feasible reservation selection with cost/speed/tier heuristics; math-specific research calibration | Task-specific quality estimates, uncertainty/support, explicit fallback and task-aware constraints |
| Accounting | Durable per-request reservations; unknown usage retained | Aggregate workspace/provider budgets and quota reservations across simultaneous chats |
| Modalities | Text completions; synthetic research replay | Separate image adapter/result/storage contracts and capability-specific budgets; no image-generation implementation claimed |
| Evidence | Offline tests and synthetic prototype; incomplete NVIDIA math comparison | General chat/coding/extraction/image-specific external evaluation and validated router benefit |

## Architecture and contracts

**Workspace and conversations.** The local installation remains single-owner initially. Separate conversations have separate histories, settings and idempotency namespaces. Multiple visible tabs do not imply multiple users or tenant isolation. Freeze each turn's context and settings before dispatch; later UI edits cannot change an admitted action. Persist pending/terminal states so refresh/reconnect recovers the original turn. Keep workspace-wide active concurrency bounded and show queue status.

**Capability registry.** Record provider/model/served revision where available, adapter type, input/output modalities, task support, context/output limits, supported generation/tool settings, rate-limit state, availability verification time, pricing units and source/effective time, free-tier restrictions and data-policy constraints. Distinguish configured, metadata-checked and inference-verified capabilities. Unknown capability/price/quota is explicit. Model aliases do not establish immutable weights. Support extensibility through adapters, pagination and bounded configuration rather than promising an infinite model count. Adding a key never authorizes a completion or grants paid failover.

**Task profiler.** Version the taxonomy: general text, math, structured extraction, short/local code edit, larger code/repository task, and later image generation. Separate input length from difficulty. Inspect only needed context; do not read unrelated chats, filesystem data or evaluator labels. A request is data and cannot change policy, caps, provider permissions or routing configuration. Start with deterministic local rules and uncertainty; any learned/local router is optional and must demonstrate better measured decisions. Count local CPU/latency and any hosted profiler/verifier call in the appropriate budgets. No foundation-model training is assumed.

**Feasible action.** An action binds model/provider, exact generation settings, output allowance, modality parameters, allowed verification, token/call/time/cost reservation and evidence version. Filter by capability, context, supported language/format, user pool, data policy, health/quota, concurrency and budget before ranking. Stale health can guide cautious routing but cannot guarantee success. Estimate cost over the complete bounded context, expected output and any proposed follow-up, not just nominal output price.

**Selection.** Within a fixed compatible action space, use calibrated task-specific quality/support and uncertainty where validated, then trade off quality, monetary/resource cost and latency under hard admission caps. Expose a minimum-quality target only when evidence supports its interpretation. With insufficient evidence, show a heuristic/unvalidated fallback or abstain; do not label it measured optimal routing. A free-only request never escalates to paid. A paid-enabled request still needs finite caps and a reservation. Manual override remains subject to all capability/accounting constraints.

**Shared resource governor.** Before enabling simultaneous live chats, make workspace/provider budgets, local capacity and known free quotas atomic across requests. Reserve both per-turn and aggregate resources; deterministic admission/queue/rejection prevents two chats from spending the same remaining allowance. Unknown provider usage keeps its hold. A provider failure, exhausted free quota or timeout does not prove the request was free and never permits an automatic uncertain-action retry. Remote billing ceilings remain best-effort unless a verified provider contract supports more.

**Provider adapters.** Text-compatible endpoints remain the first path. Add local text inference through explicit narrow endpoint configuration, process/capacity health, native roles and consistent usage normalization; do not broadly allow arbitrary private-network URLs. An image-generation adapter has its own parameters, output/artifact references, safety/error handling and accounting. Text tokens and images/pixels/local GPU time are different resources: record them separately, compare task quality within modality, and use verified money/time units where cross-modality aggregation is meaningful. Cancellation is not confirmation that remote billing stopped.

**Online assessment and continuation.** Format checks are separate from correctness. Public code tests require an isolated sandbox with explicit time/network/filesystem limits; the current app does not provide unrestricted command execution. An image-generation request is not a command to run arbitrary tools. Any verification, repair, escalation, summarization or retry is a separate governed action. Keep final evaluation labels and hidden test results outside routing features, prompts and ordinary dashboard traces.

**Data lifecycle.** Provider keys stay encrypted on the server. Record the exact context a turn used locally under an explicit retention policy; send only authorized context to the selected provider. Bound attachment/image storage, access and retention separately. Content deletion must address active context copies and cached responses while preserving uncertainty/accounting and retry tombstones. Document remaining provider/backup/free-page copies. Confirmed local content deletion is already partial functionality; broader lifecycle controls remain to implement.

## Delivery sequence and acceptance

| Phase | Deliverable | Acceptance evidence |
| --- | --- | --- |
| 1: task-aware text foundation | Capability/provenance contracts; versioned local task profiler; eligible action filtering; fixed per-chat preferences | Offline tests distinguish task/capability compatibility, reject unsupported overrides and malicious policy changes, preserve exact context and secret boundaries; no provider calls |
| 2: simultaneous chat safety | Atomic workspace/provider budget and quota admission; bounded workers; independent conversation tabs contract | Concurrent mock requests cannot oversubscribe shared caps, mix histories or double-dispatch; cancellations/restarts retain unknown usage |
| 3: measured text routing | Task-stratified external datasets/evaluators, fixed/cheap/strong/model-only/cascade comparisons and held-out quality calibration | Independent split/scorer review, pinned inputs, identical pools/budgets and complete matched development evidence; report uncertainty, failures and controller overhead |
| 4: provider validation | Supported free-tier/paid connections plus optional local text adapter | Current official snapshots and capped owner-approved smoke/fault checks; no paid fallback without permission; known/unknown usage and current quotas handled explicitly |
| 5: image branch | Image task profile, adapter, artifact storage and modality-specific limits/evaluation | Synthetic contract checks first; selected provider/license/terms review and capped real verification later; unsupported text endpoints never receive image-generation actions |
| 6: interface redesign | Conversation tabs, composer/attachments, Auto/override, budget controls, understandable route receipt, provider settings | Redesign starts after the routing/contracts are stable; keyboard/mobile/loading/failure/recovery/privacy checks, then consented human evaluation |
| 7: paper study | Reviewed frozen hypothesis, benchmark arms/ablations/robustness, saved-output analysis and manuscript | Actual held-out results with confidence intervals and limitations; independent methods/statistical review; no results inferred from synthetic/UI checks |

Delivery phases can have overlapping preparatory work, but live parallel chat must not precede shared-budget admission. Image generation and text/coding quality claims each require their own evidence. Defer a learned router if local rules perform as well; architecture novelty cannot be established by adding models or a chat UI.

## Research framing

Working product description: task-aware, budget-constrained multi-model inference workspace with observed-outcome replanning. Candidate research question: can conservative task-conditioned routing and continuation maintain measured task quality while reducing task-specific resource use and failure exposure under explicit per-turn and shared budgets?

This is a hypothesis, not a demonstrated novelty or gain. Review the closest current methods in full before choosing the final contribution. Compare equal model pools and caps; include random/heuristic or cheaper-only routing where appropriate, fixed capable models, model-only routing and joint-compute controls. Ablate task profiling, quality calibration, uncertainty, shared admission and runtime continuation. Keep workload strata and evaluator metrics explicit; do not pool image ratings and code-test pass rates into an unexplained score. Count controller work, all dispatches, unknown usage, queue latency and failures.

Existing frozen NVIDIA/GSM8K studies and the paired-gain prototype remain historical/separate revisions. They do not validate broad coding/image/general-chat routing. A broader future product does not alter the old NVIDIA-only zero-paid study authorization. Paid model connectivity and this plan grant no new spending, collection, deployment or submission authorization.

## Exact next implementation task

CF-060: specify and implement the versioned model capability/provenance registry and request task/capability contract using synthetic fixtures, preserving existing adapters and historical snapshots. Then CF-061 defines the versioned profiler/uncertainty and context boundary before CF-062 selection and CF-063 shared admission. No UI redesign or new hosted inference is part of this planning revision.

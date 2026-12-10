# OpenFlow: Reservation-Based Budget Control for Compound AI Workflows

**Md Jubayer Islam**$^1$ and **Ts. Dr. Liyana 'Adilla Binti Burhanuddin**$^2$  
$^1$Department of Software Engineering, Faculty of Computing, Universiti Teknologi Malaysia (UTM), 81310 Johor Bahru, Johor, Malaysia  
$^2$Department of Electronic Systems Engineering, Malaysia-Japan International Institute of Technology (MJIIT), Universiti Teknologi Malaysia (UTM), 54100 Kuala Lumpur, Malaysia  
Correspondence: `m.jubayer@graduate.utm.my` | Repository: `https://github.com/jubayer27/OpenFlow`  
*Preprint Manuscript Version 3.7 · 9 December 2026*

---

## Abstract

An interrupted model call can lose its usage telemetry while the provider still bills it. Pre-dispatch reservation, durable ledgers, and holding uncertain charges are established in concurrent agent-runtime work; OpenFlow contributes a lifecycle for calls whose usage arrives late or never, a comparison of two hold policies (Global Halt stops admission; Budgeted Continuation preserves sibling results and admits repair within held headroom), and evidence that honest usage reporting can diverge from a correct-token ledger. Across 50 paired WAN cloud tasks with controlled faults (100 live runs), both policies recorded zero token-budget overruns and reconciled 55,249 tokens across 289 calls with zero delta against a telemetry-derived shadow export; Budgeted Continuation completed 38/50 workflows versus 12/50 (19/50 versus 6/50 within-cap correct), whereas an overage hidden behind missing usage caused 6/8 continuation overruns versus 0/8 for halting. In a three-wave DAG under partial late settlement, OpenFlow achieved 54/108 controlled and 11/18 live within-cap completions with zero overruns, versus 36/108 and 6/18 silent overruns for unheld retries. In a synthetic virtual-clock study (12,800 trials), booking missing usage as zero exceeded tight caps in 29–75% of trials, and when 20% of late usage never arrived, Global Halt's $\text{pass}^8$ fell to 0.20 versus 0.925 for Budgeted Continuation. One provider's usage export matched all 274 ledger requests and token counts exactly, yet automatic cache-write billing put the re-priced cost 3.4% above the ledger estimate. A pre-registered follow-up (184 paid calls) found nearly all long input billed as cache writes, no cached reads on 66 repeated prefixes, a correct-token ledger 12.5%–19.9% low, and uncached-rate exact-token reservations exceeded on 80/80 calls while cache-write-rate reservations held; cancelled streams never returned usage to the client and were not billed in the provider's daily export, which matched the per-response billing classes to the micro-dollar, and a local OpenAI-compatible server silently dropped 52%–83% of long prompts. On 96 held-out FinQA questions (576 local runs, zero violations), focused evidence cut tokens per accepted answer by 41.1%–51.4% (45.5%, 95% interval 33.4%–56.3%, at 48/96 accepted on a 4B worker); a cloud reference reached 61/96.

## 1. Introduction

Compound AI systems combine language models, deterministic tools, and graph-structured control logic [6, 19, 31]. Production deployments frequently mix local workers and hosted commercial endpoints across parallel workflow branches [21]. When a transport timeout or stream interruption drops a response mid-flight, the orchestrator faces fundamental accounting ambiguity: unlike reversible database subtransactions, an external model invocation has no compensating undo operation for upstream GPU execution or provider billing once dispatched [9, 32, 35]. Restarting the workflow from scratch discards completed sibling work and risks spending the budget twice, whereas treating timed-out calls as zero cost allows downstream retries to silently overrun hard workflow caps.

OpenFlow enforces a durable pre-dispatch reservation for every model action. When a branch settles without trusted usage telemetry, its reservation remains held in the workflow ledger while completed sibling branches settle to known usage and remain reusable. Within this shared accounting state, Global Halt stops new admissions whenever any reservation is unresolved, whereas Budgeted Continuation admits targeted repair and independent downstream subtrees whenever the sum of settled usage, active holds, and the proposed reservation fits within the workflow cap. When delayed telemetry arrives asynchronously, late reconciliation replaces the held reservation with realized usage and reclaims unused reservation surplus for subsequent workflow waves.

The system exposes this admission contract both through an OpenAI-compatible HTTP and Server-Sent Events (SSE) proxy for unmodified agent frameworks and through a DAG scheduler paired with an offline billing reconciler. Optional runtime modules adjust reservation buffers from sequential residuals, preempt runaway reasoning streams before visible output appears, verify structured steps, and route prompts across local model tiers. Because procedural completion, externally verified answer correctness, and realized budget compliance are distinct system outcomes, our evaluation measures and reports each dimension explicitly without conflating online structural signals with ground-truth accuracy.

**Positioning.** Reserve-then-settle admission, durable atomic ledgers, holding charges whose outcome is unknown, and nested or windowed budgets are established in concurrent 2026 agent-runtime preprints [48–52], and period reconciliation of metered usage against invoices appears in [53]; OpenFlow does not claim these primitives as novel. Its contribution lies where those works stop. Enforcement runtimes treat provider-reported usage as the settlement value, treat canceled-stream usage as advisory, or discard runs whose usage is missing [48, 49], while billing-audit work assumes a dishonest provider [57–59]. We study the case between them: an honest provider whose usage arrives late, never arrives, or is billed in classes the ledger did not model.

This paper makes four contributions:
1. **Late/missing-usage hold lifecycle and policy comparison.** We formalize admission when a call returns without usage, prove the held-commitment safety boundary (Proposition 1) and the three-regime multi-wave DAG dominance conditions under partial late settlement (Proposition 3), implement single-query indexed SQL wallet auditing in an HTTP/SSE proxy and DAG runtime, and compare Global Halt with Budgeted Continuation for completion, realized overruns, and reliability ($\text{pass}^k$) in live and synthetic late-usage studies (Sections 4.1–4.3 and 4.6).
2. **Multi-wave recovery and non-trivial scheduler comparison.** Across paired local, loopback `LangGraph`, WAN cloud, flat fan-out, and three-wave seven-node sustained-arrival DAG benchmarks, we characterize the safety–completion–latency frontier of OpenFlow against Global Halt, Bounded Wait-for-Reconciliation, unheld Optimistic Stage-Quota retry, and session-cap comparators, including adversarial concealed-overage boundaries.
3. **Honest-provider usage divergence and silent local truncation.** A token-level reconciliation against one provider's usage export matched every request and token count, yet automatic prompt-cache writes placed the re-priced cost 3.4% above the ledger estimate; separately, a local OpenAI-compatible server silently truncated prompts while reporting the truncated prompt-token count. A pre-registered follow-up measures both effects and shows that a sound pre-dispatch reservation must price input at the highest billing class it may fall into; fail-closed truncation detection caught every measured truncation (Sections 4.7 and 4.9).
4. **Structured compound execution and multi-regime financial-report evaluation.** We isolate deterministic typed-contract assembly and evaluate reservation-gated evidence focusing on 96 held-out FinQA filing-year questions across three prospective regimes (`4B` bare-number, `4B` step+AST tool, and `9B` step+AST tool), demonstrating 41.1%–51.4% reductions in local tokens per accepted answer across `22.9%`–`53.1%` accuracy operating points with zero reservation violations, and add a capped cloud reference with an exploratory label-free escalation analysis (Section 4.8).

---

## 2. Related Work

**Backend serving and structured program execution.** Engine-level systems optimize memory and scheduling inside model servers: vLLM virtualizes KV-cache memory via PagedAttention [29], SGLang accelerates structured multi-call LM programs with RadixAttention prefix reuse and constrained decoding [30], CALSI skips layers for on-device inference [27], FuseSpill manages GPU KV-cache spillover [28], and LiPER-Sched schedules heterogeneous serving nodes using predicted output-length buckets [26]. These backend optimizations reduce per-call execution cost, whereas OpenFlow governs cross-call workflow budget liability when calls span external or heterogeneous endpoints that may fail without returning usage telemetry.

**Model cascades and declarative LM pipelines.** Model routers and cascades trade off cost and quality across heterogeneous models or test-time effort [1–5, 18, 22–25]. Workload-budgeted routers allocate spend across request streams [7, 8], while Wang et al. audit when dynamic routers underperform strong static baselines [11]. Agentic tool loops such as ReAct interleave reasoning with external actions [19], and declarative compilers such as DSPy optimize multi-stage LM pipelines [31]. OpenFlow is orthogonal to prompt compilation and tier scoring: it determines whether an additional routed or fallback call is budget-admissible given unresolved in-flight or timed-out actions.

**Workflow scheduling, checkpointing, and irreversible side effects.** Multi-agent orchestrators and routers coordinate roles and models across workflow steps [15–17, 21]. Cloud and edge-continuum DAG schedulers optimize cost, energy, and deadlines via schedule planning, hedged requests, or proactive replication [10, 33, 34], and Patient Bytes budgets gateway reliability stages [46]. LangGraph persists superstep checkpoints for stateful agent recovery [36]. However, checkpoint replay does not resolve external billing ambiguity: much like long-lived Sagas whose external subtransactions lack rollbacks [32] and network control actions whose rollback leaves persistent state effects [35], an interrupted LLM call cannot have its upstream token charge undone. OpenFlow couples DAG sibling reuse with held-reservation accounting so recovery respects worst-case unresolved liability.

**Credit-control standards and spend gateways.** Pre-dispatch quota reservation originates in telecom credit-control protocols such as IETF RFC 4006 [9] (since obsoleted by RFC 8506). Recent open-source AI gateways adapt flat request or run-level holds—Tollgate reserves per-call spend, TokenOps tracks run-scoped costs, LiteLLM enforces session budgets, and AgentLoop retains run-local reservations while treating checkpoint recovery separately [37, 38, 44, 45]. While these engineering gateways enforce flat session quotas, they do not model multi-wave DAG dependencies, reuse intact sibling subtrees during surgical branch repair, or overlap downstream wave execution with asynchronous late surplus reclamation (Proposition 3). Stepwise verification, test-time scaling, and conformal calibration inform our optional secondary controls [12–14, 20, 39–43], and FinQA motivates our question-focused financial evidence experiments [47].

**Concurrent hard-budget enforcement for agents (2026).** Several preprints posted between May and December 2026 already establish the enforcement primitives OpenFlow uses. Token Budgets catalogs 63 agent budget-overrun incidents and enforces a dollar cap by reserving a conservative estimate before each call and refunding the unspent part, reporting zero cap violations in a live test at 4–6× static over-reservation (2.11× adaptive) [48]. Agent libOS records a durable maximum-usage envelope before dispatch in an SQLite or PostgreSQL transaction, classifies outcomes as committed, failed, or unknown, and maximum-settles ambiguous outcomes, but explicitly excludes monetary spend [49]. Bounded Autonomy keeps a gateway reservation pending when a call's outcome becomes unknown after dispatch, blocks subsequent dispatches that could compromise resource or execution state until liabilities are reconciled, admits new node grants only within the global cap net of settled and pending tokens, and adds a shared, non-resettable recovery pool; it assumes backends always expose usage records [50]. Fault-Tolerant Budget Conservation keeps uncertain effects charged until an authenticated settlement receipt, a fenced authoritative no-effect proof, or permanent retirement, and exercises the protocol with bounded TLA+ model checking, an independent explorer, and crash-injected SQLite experiments that use no model provider [51]. The Irreversibility Budget applies hierarchical, windowed reserve/confirm/cancel ledgers to irreversible side effects [52], and the Two-Ledger Model prices an invocation-grain attribution ledger by token class (including cache reads and writes) and reconciles it at period close against a settlement ledger of billing exports and invoices, evaluated on synthetic data with planted billing errors [53]. Reserve-then-settle admission, durable ledgers, holding unknown outcomes, and nested or windowed budgets are therefore not OpenFlow contributions. Other 2026 work studies budgets rather than enforcement machinery: UnderPar runs agents under a USD 3-per-problem cap priced at list prices [54]; a placebo-controlled study finds that an enforced token cap lowered coding-agent resolution by 20.0 percentage points while cutting tokens per resolved task about 12×, and that disclosing the budget did not help [55]; and BAGEN frames budget awareness as interval estimation of the remaining budget [56]. Reading the three closest works in full (v1 of each, 9 December 2026), we found no lifecycle for a call that completes while the provider returns no usage field, no named choice or empirical comparison between halting and continuing under such holds, no release of held reservations driven by late provider usage data, no $\text{pass}^k$ evaluation of budget policies, and no measurement of ledger-to-bill divergence with an honest provider or of silent server-side prompt truncation; the Two-Ledger Model prices cache classes in accounting but not in pre-dispatch reservations.

**Usage and billing audits.** A separate line audits provider-reported usage under an adversarial threat model. CoIn commits fingerprints of hidden reasoning tokens to a Merkle hash tree for third-party spot checks [57]; PALACE predicts hidden reasoning-token counts from prompt–answer pairs alone [58]; and Token Inflation shows that such auditors can be evaded by a dishonest provider, arguing that reported usage cannot be verified by software alone [59]. Gu et al. detect prompt caching through timing in 8 of 17 API providers, a privacy side channel rather than a billing audit [60]. These works assume dishonest reporting and audit token quantities. The divergence reported in Section 4.7 arises instead under honest reporting with exactly matching token counts, from billing classes and from local prompt truncation.

**Cascades with label-free or budgeted escalation.** Beyond AutoMix's self-verification cascade [3], C3PO optimizes a cascade without labels and uses conformal prediction to bound the probability that inference cost exceeds a user budget [63]; Signed Rescue Routing separately predicts when escalation rescues a small-model error and when it overturns a correct answer, under a budget expressed as a fraction of escalated requests [62]; and Zhang et al. keep numerical data on a local model while a remote model reasons over a topic-shifted query whose code solution executes locally [61]. In the sources we read, none of these reserves a monetary amount before escalating or treats missing usage as a distinct state. Conversely, the single-sample deterministic escalation trigger evaluated in Section 4.8 is at most an incremental variant of existing consistency-based signals.

**Table 1. Capabilities documented for selected systems and study baselines.**

| Line of work | Examples | Main evidence or control | Relationship to this study |
| :--- | :--- | :--- | :--- |
| Serving and LM engines | vLLM, SGLang, LiPER-Sched, CALSI, FuseSpill [26–30] | Paged/Radix KV cache, length buckets, layer skipping | Optimizes execution inside the serving backend |
| Routing, cascades, and tool pipelines | RouteLLM, ReAct, edge QoS, DSPy, s1, C3PO, SRR [2, 19, 25, 31, 43, 62, 63] | Model tier, escalation, tool-augmented steps, declarative pipeline | Complements per-workflow reservation admission |
| Agent and DAG scheduling | Dean and Barroso, MasRouter, ProgRouter, AutoGen, RECR-D [10, 15, 17, 21, 34] | Hedged/replicated execution, role routing, DAG schedules | Motivates matched routing and DAG repair baselines |
| Transactions and credit control | Sagas, RFC 4006, Pan and Liu, LangGraph [9, 32, 35, 36] | Non-reversible external actions, quota holds, checkpoints | Grounds held reservations and hosts loopback tests |
| Spend and reliability gateways | Tollgate, TokenOps, LiteLLM, AgentLoop, Patient Bytes [37, 38, 44–46] | Flat pre-dispatch holds, run caps, reliability budgets | Engineering precedents lacking multi-wave DAG repair |
| Agent budget runtimes (2026 preprints) | Token Budgets, Agent libOS, Bounded Autonomy, Fault-Tolerant Budget Conservation, Irreversibility Budget, Two-Ledger Model [48–53] | Reserve-then-settle, durable ledgers, unknown-outcome holds, nested or windowed budgets, invoice reconciliation | Establish the enforcement primitives OpenFlow builds on |
| Usage and billing audits | CoIn, PALACE, Token Inflation, prompt-caching audit [57–60] | Hidden-token audits under a dishonest-provider model; cache side channels | Contrast: OpenFlow measures divergence under honest reporting |
| OpenFlow | Durable ledger, HTTP/SSE proxy, multi-wave DAG repair | Late/missing-usage holds, Global Halt vs. Budgeted Continuation, sibling reuse, async surplus reclaim | Proves and evaluates hold policies, multi-wave recovery, and honest-usage reconciliation |

---

## 3. System Design and Guarantees

OpenFlow accepts either a multi-step workflow or individual OpenAI-compatible HTTP/SSE requests carrying a workflow identifier, budget headers, and an admission policy. In proxy mode, external orchestrators own control flow while OpenFlow gates each model call; in native DAG mode, the scheduler traverses dependencies, preserves intact sibling subtrees, and submits surgical repairs through the exact same durable ledger. Figure 1 illustrates both paths and separates online runtime controls from external benchmark evaluation.

![Detailed OpenFlow system workflow from request to audit.](figures/fig1_v30_system_workflow.png)
*Fig. 1. OpenFlow execution and accounting. Every model call, including a repair, requires a durable pre-dispatch reservation. Unknown usage keeps the hold active; trusted late telemetry can settle it and reclaim surplus, whereas any reservation exceedance latches a violation. Solid arrows denote online runtime transitions; the dashed arrow passes saved outputs to external evaluation without leaking reference labels or hidden tests into runtime admission.*

**Multi-branch walk-through.** When parallel branches execute and one fails without returning usage telemetry, the ledger settles the completed siblings to their reported usage while keeping the failed branch's full reservation in the uncertain set $U_t$. Global Halt denies all subsequent admissions while $U_t\neq\varnothing$. Budgeted Continuation retains intact sibling outputs and submits a repair for only the failed branch through the pre-dispatch check; if admitted, downstream waves proceed without re-executing healthy subtrees. If trusted usage telemetry arrives later, asynchronous reconciliation replaces the held reservation with actual usage—freeing any unused reservation buffer for later waves, or latching a durable violation if actual usage exceeded the reservation.

### 3.1 Workflow Budget and Admission

Each workflow is bounded by a six-dimensional budget vector over accounted cost (in micro-USD), latency commitment, total tokens, model calls, tool calls, and verification calls (with unspecified dimensions treated as $+\infty$):

$$
\mathbf B=(C_{\max},L_{\max},T_{\max},K_{\mathrm{model}},K_{\mathrm{tool}},K_{\mathrm{verify}}).
\tag{1}
$$

For cost and tokens, the held commitment $H_d(t)$ combines known settled usage $u_d(a)$ for actions $a\in S_t$ with full pre-dispatch reservations $r_d(a)$ for in-flight ($I_t$) and unresolved ($U_t$) actions:

$$
H_d(t)=\sum_{a\in S_t}u_d(a)+\sum_{a\in I_t\cup U_t}r_d(a),
\qquad d\in\{\mathrm{cost},\mathrm{tokens}\}.
\tag{2}
$$

Call limits use atomic counters, and cost uses provider-reported micro-USD or configured token rates when token counts are known. When token usage is missing, $a$ remains in $U_t$ at $r_d(a)$ and workflow consumed totals remain marked `unknown`. Any settlement with $u_d(a)>r_d(a)$ sets the durable violation latch $V_t$, which subsequent missing-usage events cannot clear. Letting $F_t(a)$ denote that adding $r_d(a)$ and one model call satisfies $\mathbf B$, admission commits atomically in SQL:

$$
\operatorname{admit}_t(a)= F_t(a)\land\neg V_t\land
\begin{cases}
(U_t=\varnothing), & \text{Global Halt},\\
\mathrm{true}, & \text{Budgeted Continuation}.
\end{cases}
\tag{3}
$$

**Proposition 1 (Held-commitment safety and boundary).** Suppose $H_d(0)\le B_d$ for $d\in\{\mathrm{cost},\mathrm{tokens}\}$. Every admitted action preserves $H_d\le B_d$ by Eq. (3); every settlement with $u_d(a)\le r_d(a)$ reduces or preserves $H_d$; and unresolved actions retain $r_d(a)$ in $U_t$. By induction, $H_d(t)\le B_d$ holds until an action settles with $u_d(a)>r_d(a)$ (which latches $V_t$ and blocks further admission). Consequently, whenever realized provider usage respects each action's reservation ($u_d^{\mathrm{true}}(a)\le r_d(a)$), realized total consumption across all dispatched actions never exceeds $B_d$. Conversely, if a fault conceals an actual reservation exceedance ($u_d^{\mathrm{true}}(a)>r_d(a)$ with missing telemetry), continuing admission can exceed $B_d$ until trusted late usage exposes the exceedance. Latency commitments remain advisory estimates rather than hard wall-clock bounds.

In the HTTP/SSE proxy, Global Halt is the default policy; budget-header mutations return HTTP 409, denied reservations return HTTP 429, action IDs are idempotent, and disconnected streams settle deterministically. Wallet and reservation audits execute in one indexed SQL query per workflow. An offline reconciliation tool compares settled rows against CSV/JSON billing exports while reporting unresolved holds separately.

```algorithm
Algorithm 1. Reservation, settlement, and multi-wave DAG repair
Input: workflow ID, resource caps $\mathbf B$, proposed action, and policy.
1. Load or create the durable ledger; reject mutations to stored caps.
2. Compute base reservation; optionally add adaptive buffer via Eqs. (4)–(5).
3. Atomically evaluate Eq. (3) and persist the reservation; deny on failure.
4. Dispatch the call (with optional client-side reasoning stream guard).
5. If usage is known, settle once and latch $V_t$ on any reservation overage;
   if usage is missing, retain the reservation in $U_t$ for late settlement.
6. In DAG execution, reuse intact sibling subtrees and submit surgical
   repairs for faulted nodes as fresh actions through steps 2–5.
7. When trusted late usage arrives, reconcile $U_t \to S_t$ and reclaim surplus.
```

### 3.2 Optional Adaptive Token Reservations

To guard against systematic prompt-estimator drift when sequential usage feedback is available, an optional per-(provider, model) Adaptive Conformal Inference (ACI) module [40] adjusts future token buffers. Let $e_t=[u_t-r_t^{\mathrm{base}}]_+$ be the observed positive base-reservation residual and $E_t=\mathbb I[\text{known token or cost overage at }t]$. With target miscoverage $\alpha_0$, step size $\gamma>0$, and clip bounds $[\alpha_{\min},\alpha_{\max}]$, the miscoverage state updates as

$$
\alpha_{t+1}=\operatorname{clip}\bigl(\alpha_t+\gamma(\alpha_0-E_t),\alpha_{\min},\alpha_{\max}\bigr).
\tag{4}
$$

Given a sliding window of $n$ recent residuals with $k$th order statistic $e_{(k)}$ and an optional lockout floor $f_t$ (equal to the largest retained exceedance residual during severe-overage lockout or when two-tier mode has $\alpha_t\le\alpha_0$, and $0$ otherwise), the buffered reservation capped by context limit $L_{\mathrm{ctx}}$ is

$$
\begin{aligned}
k_t &=\min\bigl(n,\max(1,\lceil(n+1)(1-\alpha_t)\rceil)\bigr)
       &&(n>0),\\
\Delta_t &=
\begin{cases}
\Delta_{\max}, & \alpha_t\le 0,\\
0, & \alpha_t>0\text{ and the window has no positive residual},\\
\min(\Delta_{\max},\max(e_{(k_t)},f_t)), & \text{otherwise},
\end{cases}\\
r_t &= \min\bigl(L_{\mathrm{ctx}},r_t^{\mathrm{base}}+\Delta_t\bigr).
\end{aligned}
\tag{5}
$$

**Proposition 2 (Sequential one-sided exceedance bound).** Consider $T$ sequential observations with initial target $\alpha_1=\alpha_0\in(0,1)$, upper bound $\alpha_{\max}\ge\alpha_0$, step $\gamma>0$, lower clip $\alpha_{\min}\le-\gamma(1-\alpha_0)$, bounded residuals $e_t\le\Delta_{\max}$, $r_t^{\mathrm{base}}+\Delta_{\max}\le L_{\mathrm{ctx}}$, and no cost exceedance. Lower clipping never activates because $\alpha_t\le 0\implies\Delta_t=\Delta_{\max}\implies E_t=0$ and $\alpha_t>0\implies\alpha_t+\gamma(\alpha_0-E_t)>-\gamma(1-\alpha_0)\ge\alpha_{\min}$. Thus $\alpha_{t+1}-\alpha_t\le\gamma(\alpha_0-E_t)$, and telescoping over $t=1,\dots,T$ yields

$$
\begin{aligned}
\frac{1}{T}\sum_{t=1}^T E_t
&\le \alpha_0+\frac{\alpha_1-\alpha_{T+1}}{\gamma T}\\
&\le \alpha_0+\frac{\alpha_{\max}-\alpha_{\min}}{\gamma T}.
\end{aligned}
\tag{6}
$$

This guarantee is strictly sequential and conditional on bounded residuals; concurrent in-flight bursts or residuals exceeding $\Delta_{\max}$ remain governed by Proposition 1's violation latch.

### 3.3 Streaming, Verification, and Graph Repair

The selective SSE stream guard aborts runaway `<think>` traces when estimated pre-answer reasoning tokens exceed a threshold before any visible answer text arrives; upstream provider billing still depends on server telemetry. Zero-model-cost structural verifiers check JSON schemas, arithmetic equations, and sandboxed code snippets to provide online candidate-ranking signals, kept strictly separate from benchmark ground-truth scoring.

In a multi-stage DAG, a fault at node $u$ invalidates only $u$ and its already-executed transitive descendants (re-execution work $C_D\ge 0$), while intact sibling subtrees are preserved. Compared with proactive hedged duplication [10, 34] (paying spare node cost $C_u>0$ on every run), reactive surgical repair under failure probability $p_f$ incurs lower expected incremental work whenever

$$
p_f(C_u+C_D)<C_u
\quad\Longleftrightarrow\quad
p_f<\frac{C_u}{C_u+C_D},\qquad C_u>0,\ C_D\ge0,
\tag{7}
$$

with $C_D=0$ when wave barriers detect the fault before dependent reducers launch. Crucially, in DAGs of depth $W\ge 3$, coupling surgical sibling reuse with asynchronous late settlement creates three distinct operating regimes that separate OpenFlow from flat credit holds, synchronous waiting, and unheld stage retries:

**Proposition 3 (Multi-wave DAG recovery regimes under partial late settlement).** Consider a three-wave DAG ($N_{\mathrm{clean}}$ nodes, reservation $r$ and realized usage $u\le r$ per call with positive surplus $\sigma=r-u>0$) where one Wave-1 leaf drops usage telemetry ($u^{\mathrm{true}}\le r$), trusted late telemetry arrives after delay $\delta>0$ with probability $p_{\mathrm{late}}\in[0,1]$, and Wave 2 (surgical repair plus intact sibling reducers) has duration $\tau_2$ and peak held commitment $H_2^{\max}\le H_{\mathrm{rec}}^{\max}+\sigma=H_{\mathrm{unrec}}^{\max}$ before Wave-3 root admission:
1. *Headroom ($B\ge H_{\mathrm{unrec}}^{\max}$)*: Budgeted Continuation completes with probability $1$ for all $p_{\mathrm{late}}\in[0,1]$ without waiting, strictly dominating Global Halt ($0$) and Bounded Wait with timeout $T_w$ (completion probability $p_{\mathrm{late}}\mathbb I[\delta\le T_w]$ and synchronous wait overhead $+\delta$ or $+T_w$).
2. *Surplus-dependent ($H_{\mathrm{rec}}^{\max}\le B < H_{\mathrm{unrec}}^{\max}$ and $H_2^{\max}\le B$)*: When $\delta\le\tau_2$, Wave 2 executes concurrently with late telemetry while asynchronous reconciliation reclaims $\sigma$ prior to Wave-3 admission, yielding completion probability $p_{\mathrm{late}}$ with zero synchronous wait penalty and $0$ realized overruns when late telemetry is absent ($1-p_{\mathrm{late}}$).
3. *Tight overage ($N_{\mathrm{clean}}u\le B < (N_{\mathrm{clean}}+1)u$ with Wave-3 optimistic check $N_{\mathrm{clean}}u-u+r\le B$)*: Unheld optimistic retry (treating the unresolved Wave-1 timeout as zero accounted tokens) admits all $N_{\mathrm{clean}}+1$ calls and overruns $B$ with probability $1$, whereas Proposition 1 guarantees $0$ realized overruns under OpenFlow.

### 3.4 Local Model Routing and Day-to-Day Workspace

For local multi-tier deployments, `CalibratedTierRouterV2` predicts the smallest passing worker tier $\mathcal C=\{\text{small},\text{medium},\text{large},\text{unsolved}\}$ from prompt features by averaging logits $z_{j,c}(x)$ across $M=5$ seed classifiers with calibration-set temperature $\tau$:

$$
\bar z_c(x)=\frac1M\sum_{j=1}^M z_{j,c}(x),\qquad
\hat p_c(x)=\frac{\exp(\bar z_c(x)/\tau)}{\sum_{k\in\mathcal C}\exp(\bar z_k(x)/\tau)}.
\tag{8}
$$

Router inference reserves a ledger slot, and `unsolved` predictions can abstain or escalate. In the interactive workspace, the Daily chat preset defaults to a `$0` USD per-turn cap (admitting only zero-rate local models unless raised), displays cost provenance (provider-reported, price-estimated, or unknown), and isolates Saved Task file attachments with explicit approval gates before cloud dispatch. Section 4.5 evaluates question-focused document evidence selection under the same `DurableBudgetLedger`.

---

## 4. Experimental Evaluation

We organize the evaluation around nine research questions: (1) local unknown-usage recovery, concealed-overage boundaries, adaptive buffering, and selective stream stopping (Section 4.1); (2) multi-provider WAN cloud recovery, shadow-billing reconciliation, and unmodified `LangGraph` proxy enforcement (Section 4.2); (3) multi-stage deep-DAG concurrency and partial late settlement against four schedulers (Section 4.3); (4) local model tier routing and multi-domain holdout admission attribution (Section 4.4); and (5) deterministic structured-deliverable contracts and public financial-report QA across three accuracy and model-scale regimes on FinQA (Section 4.5); (6) hold-policy reliability under late and missing usage in a synthetic virtual-clock study (Section 4.6); (7) ledger-to-provider token reconciliation and silent local prompt truncation (Section 4.7); (8) a capped cloud reference and label-free escalation on FinQA (Section 4.8); and (9) a prospective, capped measurement of the ledger-to-bill gap and of silent local truncation (Section 4.9). Tasks are paired within each study, online admission uses zero ground-truth labels, and live workloads, trace replays, and injected-fault blocks are reported separately without cross-study pooling. In tables, `GH` denotes Global Halt and `BC` denotes Budgeted Continuation. Four PostgreSQL 16.15 checks independently verified migration `0006`, concurrent reservation safety, and violation latching.

### 4.1 Local Fault Recovery, Adaptive Buffering, and Stream Guard

On 40 paired local math and code tasks (80 runs; Table 2), `BC` recovered 16/16 valid-cap headroom faults that `GH` halted and cleanly blocked 8/8 tight-cap faults (`0` overruns). In the adversarial concealed-overage block—where a dropped response hid an injected $+520/+650$-token overrun—`BC` overran in 6/8 runs versus 0/8 for `GH` (two-sided exact McNemar $p=0.03125$; Holm-adjusted $p=0.15625$ across the five block tests), empirically confirming Proposition 1's exact boundary. Across 200 arrival-order permutations of the 40-task trace, Two-Tier Online ACI ($L_{\mathrm{rec}}=0$) averaged 19.23 completions at 0.90 overruns, exceeding the interpolated `GH–BC` static hull by $+7.645$ workflows ($+19.1$ percentage points; Fig. 2a) and recovering 11/16 earlier cloud `+24`-token template-drift traces with zero overruns. In a separate stateful 32-task live Ollama pilot with delayed two-branch reconciliation and injected drift (`CF-137`, detailed in Appendix A, Table A2), Two-Tier ACI and a fixed rolling-quantile buffer both completed 11/32 workflows (`1/32` versus `2/32` verified within budget; `1/32` versus `2/32` overruns), showing no live verified-completion advantage over a rolling quantile on that small single-order panel.

In the 48-stream live `qwen3.5:2b` SSE preemption test (Fig. 2b), the selective 64-token `<think>` guard cut runaway-reasoning latency by 78.4% (from 11.97 s to 2.58 s across 8/8 runaway streams) while preserving 100% of visible responses (1,000.2 mean characters versus 365.1 under a naive 64-token cap) when `think=False`. In an eight-prompt `think=True` check under a 384-token generation cap (`CF-137`), even the unguarded control produced 0/8 visible answers before truncation, leaving false-stop rates on productive thinking streams open.

**Table 2. Local Two-Sided Unknown-Usage Frontier (`N=40` Pairs / `80` Runs) and Counterfactual Two-Tier Online ACI Replay.**

| Experiment / Policy Arm | Valid-Cap Headroom (`Comp/Ov`) | Injected Drift (`Comp/Ov`) | 200-Perm MC Replay (`Comp/Ov`) | Static Mix. at Same `Ov` | Replay $\Delta$ vs. Hull | Cloud `+24`-Tok Trace (`Comp/Ov`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Static `Global Halt` (Local Study) | `0/16` / `0/16` | `0/8` / **`0/8`** | `8.00` / `0.00` | `8.00` | `0.00` (Anchor) | `4/16` / `0/16` |
| Static `Budgeted Cont.` (Local Study) | **`16/16`** / `0/16`† | `8/8` / **`6/8`**‡ | `32.00` / `6.00` | `32.00` | `0.00` (Anchor) | `11/16` / `0/16` |
| Unbuffered 1-Event Tripwire | `—` | `—` | `11.06` / `0.78` | `11.10` | `-0.04` (Below) | `3/16` / `0/16` |
| **Two-Tier Online ACI (`L_rec = 0`)** | **`16/16` / `0/16`** | **`21/40` Drift→Rec (`0` ov)** | **`19.23` / `0.90`** | `11.58` | **`+7.645` (`+19.1 pp`)** | **`11/16` / `0/16`** |
| **Two-Tier Online ACI (`L_rec=1/2/5`)** | `—` | `—` | `18.10` / `17.02` / `15.98` | `12.30` / `12.88` / `14.48` | **`+5.80` / `+4.13` / `+1.50`** | `—` |

*†All 16 valid-cap headroom pairs completed only under BC; all 8 tight-cap pairs halted cleanly. ‡Injected $+520/+650$-token concealed overage (raw exact $p=0.03125$, five-block Holm-adjusted $p=0.15625$).*

![Fig. 2. Counterfactual Two-Tier Online ACI Replay Frontier and Live Selective SSE Preemption.](figures/fig6_v22_aci_and_selective_sse.png)
*Fig. 2. (a) 200-permutation counterfactual replay showing Two-Tier Online ACI ($L_{\mathrm{rec}} \in \{0,1,2,5\}$) above the dashed static `GH–BC` convex hull (`+7.645` workflows at $L_{\mathrm{rec}}=0$). (b) Live Ollama `qwen3.5:2b` selective SSE preemption (`48` streams) cutting runaway `<think>` latency `-78.4%` while preserving `100.0%` of non-thinking (`think=False`) visible replies (`36.5%` under Naive Cap-64).*

### 4.2 Scaled Cloud WAN Recovery, Loopback HTTP/SSE Proxy, and Joint Within-Cap Endpoint

In the 50-pair multi-provider WAN study (100 live workflows, 289 calls across Groq `openai/gpt-oss-20b` in parallel with NVIDIA NIM `nvidia/nemotron-3.5-bolt-e4b`, and repair/downstream calls on `nvidia/nemotron-3.5-lightning-30b-a3b`; Table 3 and Fig. 3), both arms executed under zero paid spend (`$0.006048` published-rate shadow cost) and recorded `0/100` realized token-budget overruns. `BC` completed 38/50 workflows (171 calls, recovering all 26 headroom pairs; descriptive exact McNemar $p=2.98\times 10^{-8}$) versus 12/50 for `GH` (118 calls), while both halted on all 12 tight-cap pairs. Settled `Alembic 0006` ledger totals matched the telemetry-derived shadow billing export across all 289 calls (`55,249` versus `55,249` tokens; `0` token and `0` micro-USD delta across 76 late reconciliations). All 25 completed math runs passed exact answer checks and all 25 completed code runs passed branch-level hidden unit tests, whereas 0/25 cloud code runs satisfied the strict five-field JSON final bundle match (diagnosed in Section 4.5).

**Table 3. Scaled Multi-Provider WAN Cloud Study (`50` Pairs / `100` Live Groq $\parallel$ NVIDIA NIM Workflows: `BC` vs. `GH`) & `Alembic 0006` Shadow-Billing Reconciliation (`289` Calls).**

| Cloud Block ($N$ Pairs) | Arm | Comp. ($/N$) | `D4` Exact / `P5` Unit Tests | Held / Proxy Tok. | Overrun / Viol. | Mean Wall (ms) | Wave-1 Speedup & Stats |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Control Known (`12`)** | `GH` / `BC` | `12/12` / `12/12` | `6/6` & `6/6` each | `697` / `678` | **`0/12`** / `0` | `3,054` / `2,840` | `1.624×` (`127.2` rsn tok) |
| **Interr. + Headroom (`13`)** | `GH` / **`BC`** | `0/13` / **`13/13`** | `0` / **`7/7` & `6/6`** | `772` / `1,164` held | **`0/13`** / `0` | `852` / `3,700` | `1.745×` |
| **Interr. + Tight Cap (`12`)** | `GH` / **`BC`** | `0/12` / `0/12` | `0` / `0` (`12/12` atomic halt) | `774` / `776` held | **`0/12`** / `0` | `989` / `1,038` | `1.685×` (`113.2` rsn tok) |
| **Miss. Use + Headroom (`13`)** | `GH` / **`BC`** | `0/13` / **`13/13`** | `0` / **`6/6` & `7/7`** | `776` / `1,055` held | **`0/13`** / `0` | `1,082` / `2,863` | `1.677×` |
| **Pooled Totals (`50` Pairs)** | `GH` / **`BC`** | `12/50` / **`38/50`** | GH `6/6, 6/6`; BC **`19/19, 19/19`** | `756` / `926` held | **`0/100`** / **`0`** | — | **`1.684×` (26–0 headroom pairs)** |
| **Billing Audit (`289` Calls)†** | `Alembic 0006` vs. CSV | `289` settled (`0` unc.) | `gpt-oss` `30,062` / `Nem30B` `15,463` / `Nem4B` `9,724` | `55,249` vs. `55,249` tok | **`0` tok / `0` μUSD Δ** | `$0.006048` shadow | `free_tier_shadow_export` (`0.0%` Δ) |

*†Confirmed across `666/666` pre-violation invariants, `100/100` SQLite reloads, and `76/76` late reconciliations; `is_independent_cash_invoice = false`.*

![Fig. 3. Scaled N=100 Live Commercial Cloud Study and Alembic 0006 Shadow-Billing Reconciliation.](figures/fig8_v29_scaled_cloud_r10c_and_billing.png)
*Fig. 3. Scaled Groq $\parallel$ NVIDIA NIM WAN cloud evaluation (`100` workflows, `$0.00` paid / `$0.006048` shadow USD): (a) Per-block completions (26 headroom recoveries and 0/100 overruns) and `1.684×` mean Wave-1 parallel speedup. (b) Per-model `Alembic 0006` settled tokens vs. shadow billing CSV across `289` live calls (`55,249` vs. `55,249` tokens, `0` μUSD delta).*

Over loopback TCP HTTP with unmodified `LangGraph 1.2.24` (20 four-step tasks across six buffered arms plus four live SSE runs; Table 4 and Fig. 4), direct `LangGraph`, a fair `B_0/4` per-call cap, and a `LiteLLM`-style session cap each incurred `5/20` token-budget overruns in the drift block. All three OpenFlow proxy policies achieved `0/20` overruns (`0/4` on SSE) at `9.03–9.91 ms` mean per-call proxy overhead, trading lower completion (`5/20` `GH`, `10/20` `BC`, `8/20` Two-Tier ACI) for hard budget enforcement.

**Table 4. Real Loopback TCP HTTP + Unmodified `LangGraph 1.2.24` and Study Comparators (`120` Buffered + `4` SSE Workflows).**

| `LangGraph 1.2.24` Arm (Loopback TCP HTTP) | Comp. (`n/20`) | Verified Acc. (`%` Comp.) | Total Overruns | Drift Ov. (`n/5`) | Headroom Rec. (`n/5`) | Call Overhead (ms) | Cumulative / Wf (ms, Comp. `%`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Vanilla LangGraph` *(direct)* | `20/20` | `16/20` (`80.0%`) | **`5/20`** | `5/5` | `5/5` | `—` | `—` |
| `Fair Per-Call Cap (B_0 / 4)` | `20/20` | `18/20` (`90.0%`) | **`5/20`** | `5/5` | `5/5` | `—` | `—` |
| `LiteLLM`-Style Session Cap [44] | `15/20` | `14/15` (`93.3%`) | **`5/20`** | `5/5` | `5/5` | `—` | `—` |
| `OpenFlow Proxy (Global Halt)` | `5/20` | `4/5` (`80.0%`) | **`0/20`** | **`0/5`** | `0/5` | `9.03` | `22.59` (`42.79` / `2.69%`) |
| **`OpenFlow Proxy (Budgeted Cont.)`** | **`10/20`** | **`9/10` (`90.0%`)** | **`0/20`**† | **`0/5`** | **`5/5`** | `9.91` | `32.21` (`50.28` / `2.61%`) |
| `OpenFlow Proxy (Two-Tier ACI)` | `8/20` | `7/8` (`87.5%`) | **`0/20`**‡ | **`0/5`** | `3/5` | `9.64` | `27.01` (`50.62` / `3.55%`) |
| *Live SSE `stream: true` (`n=4`)* | `4/4` | `3/4` (`75.0%`) | **`0/4`** | `—` | `—` | `40` SSE chunks | Live `StreamingResponse` |

*†Stateless paired McNemar vs. the three study comparators: `5 vs. 0` ($p = 0.0625$ exact floor at $n=5$). ‡Stateful Two-Tier ACI is non-exchangeable across tasks and completed fewer workflows (`8/20`) than static `BC` (`10/20`) on this 20-task run.*

![Fig. 4. Real Loopback HTTP LangGraph 1.2.24 Head-to-Head vs. Fair Per-Call Cap and LiteLLM-Style Session Cap.](figures/fig7_v22_langgraph_http_vs_litellm.png)
*Fig. 4. Real loopback TCP HTTP benchmark (`120` buffered workflows on `20` shuffled 4-step tasks): (a) Completed workflows, verified accuracy, and realized overruns across all 6 arms. (b) Per-call (`9.0–9.9 ms`) vs. cumulative workflow (`42.8–50.6 ms` / `2.61%–3.55%` on completed fast local runs) proxy overhead.*

Table 5 reports a unified post hoc joint endpoint across the local, cloud, and loopback studies requiring workflow completion, strict workflow-level external correctness (including the strict five-field bundle check on cloud code runs), and realized token usage within cap. `BC` outperforms `GH` by $+30$ and $+26$ percentage points in local and cloud recovery, while trailing permissive loopback comparators by $15$–$25$ points because permissive arms continue admitting calls across drift blocks where 25% of their runs breach the budget cap. Reporting joint within-cap accuracy alongside overrun counts exposes this exact operator trade-off.

**Table 5. Paired reanalysis of externally verified completion within the recorded token cap.**

| Paired study | Comparator | Comparator passes | BC passes | BC-only / comparator-only | Difference (percentage points) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| Local recovery (`N=40`) | Global Halt | `2/40` | `14/40` | `12 / 0` | `+30` |
| Cloud recovery (`N=50`) | Global Halt | `6/50` | `19/50` | `13 / 0` | `+26` |
| Loopback HTTP (`N=20`) | Direct LangGraph (`5/20` ov.) | `12/20` | `9/20` | `2 / 5` | `-15` |
| Loopback HTTP (`N=20`) | Per-call cap (`5/20` ov.) | `14/20` | `9/20` | `0 / 5` | `-25` |
| Loopback HTTP (`N=20`) | LiteLLM-inspired cap (`5/20` ov.) | `14/20` | `9/20` | `0 / 5` | `-25` |

### 4.3 Multi-Stage Deep-DAG Concurrency, Partial Late Settlement, and Index Scaling

To evaluate concurrency beyond two-branch graphs and test non-trivial recovery policies when delayed telemetry is only intermittently available, we ran two frozen SQLite-backed studies (Table 6):
1. **Flat single-wave fan-out (`CF-146`).** Across fan-out $\{2,4,8\}$ and concurrency $\{1,4,8\}$ (144 controlled triplets with `30 ms` late-usage delay across clean, headroom, tight-cap, and concealed-overage blocks, plus 16 live `qwen3.5:2b` triplets at fan-out $\{2,4\}$ and concurrency $\{1,4\}$; `5,504` passing ledger checks), `Wait for trusted usage` matched immediate `BC` at `72/144` controlled and `16/16` live within-cap exact completions while eliminating all `36/144` concealed-overage overruns at the cost of higher P95 latency (`176.5 ms` versus `148.8 ms` controlled; `3.04 s` versus `2.16 s` live).
2. **Three-wave seven-node sustained-arrival DAG under partial late settlement (`CF-148 R2`).** Real multi-stage workflows cannot rely on 100% timely late telemetry. After an initial diagnostic check (`R1`) exposed a numeric JSON-index prompt distractor and tight SQLite wait margin, we froze `CF148-DEEP-DAG-R2` (`bf734ba4`) on a three-wave seven-node hierarchy: four parallel Wave-1 JSON extractors (`L0..L3` on slots `A..D`) feed two Wave-2 reducers (`M0 = L0+L1`, `M1 = L2+L3`), which feed a Wave-3 root reducer (`R = M0+M1`). When `L0` drops usage telemetry, intact subtree `M1` remains reusable while `L0` requires repair before `M0` and `R`. We compared four schedulers under sustained paced arrivals across partial late-settlement rates $p_{\mathrm{late}}\in\{0.0,0.5,1.0\}$ and three natural `64`-token-per-call reservation regimes—headroom (`352` controlled / `368` live tokens), surplus-dependent (`320` / `340` tokens, where Wave 2 fits immediately under held `L0` while Wave 3 `R` fits only if async late reconciliation reclaims `L0`'s unused reservation buffer during Wave 2), and tight-overage (`280` / `296` tokens, where a 7-call clean DAG fits within cap but an 8-call repaired DAG truly exceeds the cap). Across 432 controlled workflows (`108` per arm, concurrency $\{2,8\}$, `4 ms` pacing; `6,024` invariant checks, `0` failures) and 72 live `qwen3.5:2b` workflows (`18` per arm, concurrency `4`, `25 ms` pacing, unadulterated Ollama token counts; `996` invariant checks, `0` failures):
   - **OpenFlow `BC` + Async Late Reconciliation** achieved **`54/108` (`50.0%`)** controlled and **`11/18` (`61.1%`)** live exact within-cap completions with **`0/108` and `0/18` realized overruns**, scaling monotonically across partial late-settlement availability (`12/36` at $p_{\mathrm{late}}{=}0.0 \to 18/36$ at $p_{\mathrm{late}}{=}0.5 \to 24/36$ at $p_{\mathrm{late}}{=}1.0$).
   - **Bounded Wait-for-Reconciliation** (`200 ms` controlled / `1.5 s` live timeout) achieved only `28/108` (`25.9%`: `0/36`, `9/36`, `19/36` across $p_{\mathrm{late}}$) and `5/18` (`27.8%`) live within-cap completions (`0` overruns), failing closed whenever late telemetry was absent and suffering `1.87×` higher controlled median latency (`183.7 ms` versus `98.4 ms`) and `44%` lower throughput (`17.93` versus `32.10` workflows/s) because synchronous waiting stalls Wave 2 instead of overlapping late reconciliation with Wave-2 execution.
   - **Optimistic Stage-Quota** (contemporary per-call cap + retry limit treating timed-out calls as zero accounted tokens) reached `72/108` controlled and `11/18` live within-cap completions only by silently overrunning the realized workflow budget on **`36/108` (`33.3%`) controlled and `6/18` (`33.3%`) live workflows** (`100%` overrun rate in tight-overage caps) while falsely reporting `known` ledger status on every unresolved workflow.

In a standalone 40,000-row SQLite history microbenchmark holding an active workflow at eight reservations (`0effc1d6`), the composite per-workflow reservation index reduced median single-query wallet audit latency by `96.7%`, from `3.370 ms` to `0.111 ms`.

**Table 6. Flat Fan-Out (`CF-146`) and Three-Wave Seven-Node Sustained-Arrival DAG Recovery (`CF-148 R2`) Across Schedulers.**

| Study, Topology, and Per-Arm Runs | Scheduler Policy | Exact Within Cap | Realized Overruns | Partial Late-Rate Curve / P50 & P95 Latency |
| :--- | :--- | :---: | :---: | :--- |
| `CF-146` Flat Fan-Out (Ctrl., `144`) | Global Halt | `36/144` (`25.0%`) | `0/144` | Clean block only; P95 `145.7 ms` |
| `CF-146` Flat Fan-Out (Ctrl., `144`) | Immediate BC (no wait) | `72/144` (`50.0%`) | `36/144` | `36/36` concealed-drift ov.; P95 `148.8 ms` |
| `CF-146` Flat Fan-Out (Ctrl., `144`) | Wait for trusted usage | `72/144` (`50.0%`) | `0/144` | `100%` late-usage channel; P95 `176.5 ms` |
| `CF-146` Flat Fan-Out (Live `2B`, `16`) | GH / Immediate BC / Wait | `8` / `16` / `16` (`/16`) | `0/16` each | Live P95: `1.96 s` / `2.16 s` / `3.04 s` |
| `CF-148 R2` 3-Wave 7-Node (Ctrl., `108`) | Global Halt | `0/108` (`0.0%`) | **`0/108`** | $p_{\mathrm{late}}$ `0/0.5/1`: `0 / 0 / 0`; P50 `34.9 ms` (`66.4` wf/s) |
| `CF-148 R2` 3-Wave 7-Node (Ctrl., `108`) | Bounded Wait-for-Reconcile | `28/108` (`25.9%`) | **`0/108`** | $p_{\mathrm{late}}$ `0/0.5/1`: `0 / 9 / 19`; P50 `183.7 ms` (`17.9` wf/s) |
| `CF-148 R2` 3-Wave 7-Node (Ctrl., `108`) | Optimistic Stage-Quota | `72/108` (`66.7%`) | **`36/108` (`33.3%`)** | `12/36` silent overruns at each $p_{\mathrm{late}}$; false `known` status |
| **`CF-148 R2` 3-Wave 7-Node (Ctrl., `108`)** | **`OpenFlow BC + Async Late`** | **`54/108` (`50.0%`)** | **`0/108`** | **$p_{\mathrm{late}}$ `0/0.5/1`: `12 / 18 / 24`; P50 `98.4 ms` (`32.1` wf/s)** |
| `CF-148 R2` 3-Wave 7-Node (Live `2B`, `18`) | Global Halt | `0/18` (`0.0%`) | **`0/18`** | Halts after Wave-1 leaf drop; P50 `1.86 s`, P95 `2.86 s` |
| `CF-148 R2` 3-Wave 7-Node (Live `2B`, `18`) | Bounded Wait-for-Reconcile | `5/18` (`27.8%`) | **`0/18`** | `0/6` headroom-no-late, `5/6` surplus-late; P50 `2.51 s` |
| `CF-148 R2` 3-Wave 7-Node (Live `2B`, `18`) | Optimistic Stage-Quota | `11/18` (`61.1%`) | **`6/18` (`33.3%`)** | `6/6` real Ollama token overruns in tight cap (`296` tok) |
| **`CF-148 R2` 3-Wave 7-Node (Live `2B`, `18`)** | **`OpenFlow BC + Async Late`** | **`11/18` (`61.1%`)** | **`0/18`** | **Matches Optimistic within-cap (`6/6` + `5/6`) with `0` overruns** |

### 4.4 Local Model Tier Routing and Multi-Domain Holdout Attribution

On the balanced 180-task local worker cohort (`108` train / `36` calibration / `36` held-out `DEV`, `576` total generations across `qwen3.5` `0.8B`, `2B`, `4B`, and specialist `9B`; Table 7 and Fig. 5), the five-seed `CalibratedTierRouterV2` ensemble ($\tau=1.32$) achieved `80.56%` exact minimum-tier accuracy (`29/36`, macro-F1 `0.8667`), `87.5%` medium-tier recall (`7/8`), and `100%` large and unsolved recall (`4/4` each) on `DEV`. With abstention enabled, the router matched always-`4B` at `31/36` verified passes (`31/32` among dispatched tasks) while cutting mean latency by `52.2%` (`2,400.0 ms` versus `5,025.2 ms`); vs. always-`2B` (`28/36`), the three-task gain yielded exact paired $p=0.375$ on this 36-task split, and non-thinking `9B` escalation rescued `0/4` router-abstained tasks.

**Table 7. Balanced Local-Worker Cohort (`N=180` / `576` Generations) & `CalibratedTierRouterV2` Held-Out `DEV` Evaluation ($N=36$).**

| Split and policy | Tier accuracy / pass rate | Medium / large / unsolved recall | ECE ($T^*$) | Mean Latency (ms) | Mean Tok. | Dispatch (`S/M/L/Abs/9B`) / Comparison |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `CAL` ($N{=}36$): **5-Seed `MLP` ($T^*{=}1.32$)** | `69.44%` acc (`0.671` F1) | `71.4% / 66.7% / 66.7%` | `0.105 → 0.082` | `—` | `—` | Selected (NLL `0.7415`, Brier `0.3913`) |
| `DEV`: Always 0.8B | `55.56%` (`20/36`) | `—` | `—` | **`1,536.1`** | `151.5` | `36/0/0/0/0` (`Router` `+30.6 pp`, `11–0`, $p=9.77\times 10^{-4}$) |
| `DEV`: Always 2B | `77.78%` (`28/36`) | `—` | `—` | `3,299.3` | `144.4` | `0/36/0/0/0` (`Router` `+8.3 pp` NS, `-27.3%` ms) |
| `DEV`: Always 4B | `86.11%` (`31/36`) | `—` | `—` | `5,025.2` | `140.8` | `0/0/36/0/0` (`Router` tie `1–1`, `-52.2%` ms) |
| `DEV`: Always 9B | `83.33%` (`30/36`) | `—` | `—` | `8,218.3` | `139.9` | `0/0/0/0/36` (`Router` `+2.8 pp`, `-70.8%` ms) |
| **`DEV`: Router (abstain)** | `80.6%` acc / **`86.11%`** (**`96.9%`**) | **`87.5% / 100% / 100%`** | `0.078 →` **`0.156`** | **`2,400.0`** | **`114.4`** | **`15/13/4/4/0`** |
| `DEV`: Router (4B fallback) | `86.11%` (`31/36`) | `87.5% / 100% / 100%` | `0.156` | `3,813.0` | `146.6` | `15/13/8/0/0` (`-24.1%` ms vs. `4B`) |
| `DEV`: Router (9B fallback) | `86.11%` (`31/36`) | `87.5% / 100% / 100%` | `0.156` | `4,887.8` | `146.6` | `15/13/4/0/4` (**`0/4` rescued by non-thinking `9B`**) |
| `DEV`: Oracle (abstain) | `88.89%` (`32/36`, `100%`) | `100% / 100% / 100%` | `—` | `2,179.6` | `114.8` | `20/8/4/4/0` (Oracle upper bound) |

![Fig. 5. Local routing recall, pass rate, and latency.](figures/fig9_v24_calibrated_tier_router_r2.png)
*Fig. 5. Balanced `N=180` local Ollama tier-routing evaluation (`576` generations): (a) Four-class recall on `CALIBRATION` and held-out `DEV` (`87.5%` medium, `100%` large & unsolved, `0.8667` macro-F1, `DEV` ECE `0.156`). (b) Pass rate and latency on the development split.*

On the frozen 318-task multi-domain `FINAL` holdout at a `750`-token hard cap (Table 8 and Fig. 6), ungated `RouteLLM` [2] admitted only `59/318` tasks (`14.47%` effective accuracy), whereas budget-feasible admission admitted `315/318` (`+80.5` percentage points) and `Highest-Scoring Feasible` / OpenFlow `Hybrid+6D` reached `81.13%` effective accuracy (`+16.04` points over `Cheapest-Token` and `+4.09` points over `TRAIN-Prior`). In matched-concurrency live local DAG benchmarks (`168` runs; Table 8), `OpenFlow Hybrid Parallel` matched `RECR-D`-style duplication at `19/20` accuracy while reducing mean wall time by `15.34%` ($p=4.0\times 10^{-5}$) and tokens by `21.21%`, and eliminated estimated missing-usage overrun exposure (`0/16` versus `6/16` for per-call retry).

**Table 8. Multi-Domain Holdout Admission Attribution (`FINAL` $N=318$) and Direct Matched-Concurrency Local DAG Timing (`168` Live Runs).**

| Study | Policy | Admitted or completed | Accuracy | Mean tokens | Mean / P95 ms | Finding |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| *Replay,* $T_{\max}{=}750$ | `RouteLLM` (Ungated) [2] | `18.6%` (`59/318`) | `14.47%` | `91.1` | `—` | `81.4%` pre-dispatch blocked |
| *Replay,* $T_{\max}{=}750$ | `Cheapest-Token` / `TRAIN-Prior` Feasible | `99.1%` (`315/318`) | `65.09%` / `77.04%` | `494.9` / `332.9` | `—` | `+80.5 pp` admission gain |
| *Replay,* $T_{\max}{=}750$ | **`Highest-Score` / `OpenFlow Hybrid+6D`** | `99.1%` (`315/318`) | **`81.13%`** (`81.9%` adm.) | **`344.6`** | `—` | **`+16.0 pp`** Cheap / **`+4.1 pp`** Prior |
| *Replay (Unconstrained B1)* | `fast_pool` / `OpenFlow` / `RouteLLM` | `100%` (`318/318`) | `80.2%` / `85.9%` / `87.4%` | `373` / `1,058` / `1,006` | `—` | `-30–50%` harms (`p=0.277` NS vs. 1-call) |
| *Live DAG A,* $N{=}20$ | `RECR-D`-Insp. / `Parallel Full Restart` | `20/20` / `20/20` | `95.0%` / `95.0%` | `854.3` / `824.5` | `11,105 / 21,732` | `0/20` overrun; `35–40%` `>15s` |
| *Live DAG A,* $N{=}20$ | **`OpenFlow Hybrid Parallel`** | `20/20` | **`95.0%`** (`19/20`) | **`673.1`** | **`9,401 / 19,333`** | **`-15.3%` time vs. `RECR-D`**, $p{=}4.0{\times}10^{-5}$ |
| *Live DAG B,* $N{=}16$ *(faults)* | `Per-Call Retry` vs. **`OpenFlow Ledger`** | `16/16` vs. `12/16` | `100%` vs. `12/12` clean | `694.9` vs. `497.5` | `9,462` vs. **`8,343`** | **`6/16` (`37.5%`) $\to$ `0/16` (`0%`) exposure** |

![Fig. 6. Multi-Domain Hard-Budget Frontier and Admission-vs.-Ranking Attribution.](figures/fig2_v16_hard_budget_fallback.png)
*Fig. 6. Frozen `FINAL` holdout ($N=318$): (a) Effective accuracy across six `TRAIN`-only P90 token caps comparing ungated `RouteLLM`, router-free feasible fallbacks, `Highest-Scoring Feasible`, and OpenFlow. (b) Decomposition at $T_{\max}=750$ separating admission gain (`+80.5 pp`) from per-query ranking gain (`+16.0 pp` vs. cheapest, `+4.1 pp` vs. `TRAIN`-prior).*

### 4.5 Structured Deliverable Contracts and Public Financial Report Evaluation (FinQA)

**Structured deliverable assembly.** Inspecting the 25 archived cloud code artifacts from Section 4.2 revealed that every `C_sibling` metadata output matched `service` and `version` but appended `" engineering team"` to the expected owner code; intermediate sample outputs were not archived, leaving the original `0/25` strict bundle score unchanged as historical evidence. In a fresh 32-task local factorial crossing `GH`/`BC` with LLM-join versus deterministic JSON serialization (`CF-149`, full table in Appendix A, Table A2), deterministic assembly under `BC` preserved the `4/32` exact acceptance count (`1/32` under `GH`, exact $p=0.25$) while cutting tokens per accepted task by `40.8%` (`1,336.5` versus `2,258.0`) with zero overruns, though untyped free-text extraction limited overall pass rates. Isolating an explicit typed-metadata contract on 24 paired tasks where schema-valid caller fields are carried directly versus copied by an LLM (`CF-150`, Table 9) achieved identical `21/24` acceptance with zero metadata mismatches while halving model calls (`24` versus `48`) and cutting tokens per accepted task by `79.9%` (`31.1` versus `154.5`).

**Table 9. Explicit Typed-Metadata Deliverable Contract (`N=24` Paired Tasks, `CF-150`).**

| Metadata path | Accepted | Model calls | Total local tokens | Tokens per accepted task |
| :--- | :---: | :---: | :---: | :---: |
| Model copies the typed record | `21/24` | `48` | `3,245` | `154.5` |
| Validate and carry the caller's fields | `21/24` | `24` | `653` | `31.1` |

**Public financial reports across three accuracy and model-scale regimes (FinQA).** To test reservation-gated context selection on real corporate filings, we froze 96 held-out numeric questions (one per issuer and fiscal year, excluding percentage/ambiguous-unit items) from the FinQA public test split [47], rehearsing strictly on eight disjoint `dev` filings (`panel_seed = 15320261207`) under pinned local `ollama 0.35.0` workers, a `16,384`-token `DurableBudgetLedger` cap, at most two model calls, and counterbalanced arm order. `Full evidence first` dispatches the entire report page; `Focused evidence first` retains the table header plus top-$k$ TF-IDF-style question-overlap entries, escalating to a second full-evidence call only when the first call abstains or fails parsing and remaining reservation headroom fits the `16,384`-token cap. Answers are scored against FinQA's executable reference within $\max(0.1\%\cdot|y|,5\times 10^{-5})$, with tokens per accepted answer $C_a=\sum_i(I_{ia}+O_{ia})/\sum_i A_{ia}$ charging all attempts (including failures).

We evaluated three frozen prospective protocols across `576` paired runs (`647` live calls, `0` violations) on the identical 96-question test panel (Table 10):
1. **4B bare-number regime (`CF-153`, `qwen3.5:4b`, receipt `003e7acc`).** Constraining `output_limit = 64` (`k=6`) to a bare number without steps reduced tokens per accepted answer by **`51.4%`** (`7,019.7` to `3,412.5`; 95% paired bootstrap CI `33.5%` to `67.0%`; 56-issuer cluster CI `31.4%` to `64.3%`) and median latency from `4.05 s` to `2.27 s`, while capping acceptance at `22/96` (`22.9%`) versus `19/96` (`19.8%`, McNemar $p=0.508$).
2. **4B step-structured + deterministic AST calculator regime (`CF-155`, `qwen3.5:4b`, receipt `40653361`).** Allowing up to three extraction lines ending in `EXPR:` and `ANS:` (`output_limit = 224`, `k=8`; `dev` acceptance `5/8` and `5/8`) and evaluating pure numeric `EXPR:` lines via an AST-safe local arithmetic tool (`90/96` questions tool-evaluated per arm) **more than doubled held-out acceptance to `48/96` (`50.0%`, strict `47/96`) for focused-first and `47/96` (`49.0%`, strict `45/96`) for full-first** (`9` versus `8` discordant rescues, McNemar $p=1.0$; paired delta `+1.0` points, 95% CI `-7.3` to `+9.4`). Consuming virtually the same total tokens as `CF-153` (`75,084` versus `75,076` across `109` calls), `CF-155` focused-first cut tokens per accepted answer by **`45.5%`** relative to `CF-155` full-first (`2,871.6` to **`1,564.2`**; 95% CI **`33.4%` to `56.3%`**; issuer CI `31.8%` to `56.5%`) and median latency by `31.8%` (`2.32 s` versus `3.40 s`).
3. **9B model-scaling + AST calculator regime (`CF-157`, `qwen3.5:9b`, receipt `e8ed7df3`).** Scaling to `qwen3.5:9b` (`output_limit = 256`, `k=8`, `92/96` tool-evaluated per arm) lifted `full_first` acceptance to **`51/96` (`53.1%`, strict `50/96`)** compared with **`48/96` (`50.0%`, strict `48/96`)** for `focused_first` (`9` focused-only versus `12` full-only rescues, McNemar $p=0.664$; paired delta `-3.1` points, 95% CI `-12.5` to `+6.2`). Even with `9B`'s stronger full-page reading on the `28/96` lexical-omission items (`16/28` versus `8/28`), focused-first outperformed full-first when all annotated lines were retained (`40/68 [58.8%]` versus `35/68 [51.5%]`; `41/68` versus `35/68` on `4B`), reduced tokens per accepted answer by **`41.1%`** (`2,601.9` to **`1,533.4`**; 95% CI **`26.7%` to `52.9%`**; issuer CI `26.7%` to `52.6%`), cut median wall time by `33.8%` (`4.49 s` versus `6.79 s`), and under a tight `4,096`-token reservation-cap replay solved **`42/96` (`43.8%`) versus `6/96` (`6.2%`)** (`43/96` versus `7/96` on `4B`).

**Table 10. Paired Local FinQA Outcomes Across Bare-Number (`CF-153`), `4B` Step+AST (`CF-155`), and `9B` Step+AST (`CF-157`) Regimes (`N=96` Filings/Arm).**

| Protocol, Model, & Initial Evidence Arm | Accepted (`Strict`) | Model Calls (`Retries`) | Total Local Tokens | Tokens / Accepted | Efficiency Gain (95% CI) | Median Wall (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `CF-153` `4B` Bare (`out=64, k=6`): Full first | `19/96` (`18/96`) | `108` (`12`) | `133,375` | `7,019.7` | Baseline (`4B` bare) | `4.05` |
| `CF-153` `4B` Bare (`out=64, k=6`): Focused first | `22/96` (`22/96`) | `124` (`28`) | `75,076` | `3,412.5` | `-51.4%` (`33.5–67.0%`) | `2.27` |
| `CF-155` `4B` Step+AST (`out=224, k=8`): Full first | `47/96` (`45/96`) | `101` (`5`) | `134,964` | `2,871.6` | Baseline (`4B` step+AST) | `3.40` |
| **`CF-155` `4B` Step+AST (`out=224, k=8`): Focused first** | **`48/96` (`47/96`)** | `109` (`13`) | **`75,084`** | **`1,564.2`** | **`-45.5%` (`33.4–56.3%`)** | **`2.32`** |
| `CF-157` `9B` Step+AST (`out=256, k=8`): Full first | `51/96` (`50/96`) | `98` (`2`) | `132,699` | `2,601.9` | Baseline (`9B` step+AST) | `6.79` |
| **`CF-157` `9B` Step+AST (`out=256, k=8`): Focused first** | **`48/96` (`48/96`)** | `107` (`11`) | **`73,603`** | **`1,533.4`** | **`-41.1%` (`26.7–52.9%`)** | **`4.49`** |

### 4.6 Late and Missing Usage: Hold-Policy Reliability (`CF-165`)

The live studies above inject a small number of missing-usage faults. To ask how each hold policy behaves as late usage becomes slower or never arrives, we froze a synthetic virtual-clock protocol (`CF165_LATE_USAGE_R0_PROTOCOL.json`, `e735d9a5`, frozen 9 December 2026 before the full run) that drives the real `WorkflowProxy` and ledger with a simulated provider. Each trial is an eight-step agent task. Each call independently loses its usage, and its answer, with probability $p$, so the step is redone; the lost call's true usage later arrives through the real late-reconciliation path after a uniform delay, or never. All arms share the same fault stream for each condition, task, and trial. We compare five arms: an `instant usage` reference (a failed call's true usage is booked at once), `naive zero` (missing usage booked as zero), Global Halt, Budgeted Continuation, and `halt lease` (Global Halt plus settling any hold older than 30 s at its full reservation). The loose regime caps tokens at nine call reservations; the tight regime caps them at 1.15× the expected true usage of a fault-free task. With 40 tasks × 8 trials × 5 arms × 4 fault conditions × 2 regimes, the study comprises 12,800 agent trials with no model calls and `$0` spend (report `95f40186`). A trial succeeds when every step finishes, no denial ends it, and true tokens stay within the cap. Reliability is the unbiased $\text{pass}^k$ estimator [64], the mean over tasks of $\binom{c}{k}/\binom{n}{k}$ for $c$ successes in $n=8$ trials.

**Table 11. Synthetic Late-Usage Study (`CF-165`, `320` Trials per Cell): Success Rate / $\text{pass}^8$ / Over-Cap Rate / Idle-Hold Fraction.**

| Regime, fault rate $p$, and late-usage delay | Instant usage (ref.) | Naive zero | Global Halt | Budgeted Cont. | Halt lease |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Loose, $p=0.10$, 1–10 s | `.994 / .950 / 0 / 0` | `.997 / .975 / 0 / 0` | `.994 / .950 / 0 / .29` | `.991 / .925 / 0 / .01` | `.994 / .950 / 0 / .29` |
| Loose, $p=0.10$, 1–60 s | `.997 / .975 / 0 / 0` | `.997 / .975 / 0 / 0` | `.991 / .925 / 0 / .63` | `.997 / .975 / 0 / .03` | `.978 / .850 / 0 / .55` |
| Loose, $p=0.10$, 1–60 s, 20% never arrive | `1.00 / 1.00 / 0 / 0` | `1.00 / 1.00 / 0 / 0` | **`.847 / .200`** `/ 0 / .80` | `.991 / .925 / 0 / .14` | `.972 / .800 / 0 / .57` |
| Loose, $p=0.25$, 1–60 s | `.853 / .325 / 0 / 0` | `.856 / .350 / .003 / 0` | `.847 / .275 / 0 / .80` | `.847 / .350 / 0 / .40` | `.759 / .025 / 0 / .75` |
| Tight, $p=0.10$, 1–10 s | `.516 / 0 / 0 / 0` | `.684 / .025 /` **`.294`** `/ 0` | `.503 / .025 / 0 / .29` | `.503 / 0 / 0 / .13` | `.506 / .025 / 0 / .29` |
| Tight, $p=0.10$, 1–60 s | `.494 / 0 / 0 / 0` | `.644 / .025 /` **`.338`** `/ 0` | `.463 / 0 / 0 / .63` | `.481 / 0 / 0 / .53` | `.434 / 0 / 0 / .55` |
| Tight, $p=0.10$, 1–60 s, 20% never arrive | `.447 / 0 / 0 / 0` | `.588 / .025 /` **`.372`** `/ 0` | `.431 / 0 / 0 / .80` | `.431 / 0 / 0 / .77` | `.412 / 0 / 0 / .56` |
| Tight, $p=0.25$, 1–60 s | `.150 / 0 / 0 / 0` | `.241 / 0 /` **`.753`** `/ 0` | `.156 / 0 / 0 / .80` | `.134 / 0 / 0 / .69` | `.122 / 0 / 0 / .74` |

Four findings follow. First, booking missing usage as zero breaks the cap: in the tight regime `naive zero` ended above the true cap in 29–75% of trials, and its higher success rate comes from admitting calls the ledger could not afford, whereas no other arm exceeded the cap in any cell. Second, in the loose regime Budgeted Continuation's success rate and $\text{pass}^8$ stayed close to the instant-usage reference at 1–40% idle time. Third, Global Halt is fragile when usage never arrives: with 20% of late usage lost, its $\text{pass}^8$ fell to 0.20, against 1.00 for the reference and 0.925 for Budgeted Continuation, with 80% of agent time spent waiting on holds. The false-denial rate (hold denials where the true spend plus the request would have fit) was 0.62–1.00 for Global Halt and 0.19–0.74 for Budgeted Continuation. Fourth, a naive lease that settles stale holds at their full reservation spends budget that was never used; it had a lower success rate than Budgeted Continuation in every condition with delays up to 60 s, and lower than Global Halt at $p=0.25$. In the tight regime all reservation-holding arms sit near the reference, so the binding cost there is reservation conservatism rather than late usage. *Limits:* the provider and the clock are simulated; fault rates, delays, and the lost fraction are assumptions rather than measurements of any provider, and the fixed 5 s backoff on a hold is one simple agent policy. Measured provider usage delays are needed to place real systems on these curves.

### 4.7 Ledger-to-Provider Reconciliation and Silent Local Truncation (`CF-139`, `CF-163`)

**Token-level reconciliation with one provider (`CF-139`).** On 9 December 2026 we reconciled the 274 paid calls of Section 4.8 against the owner-downloaded OpenAI completions usage export, which contains tokens but no dollar column (export SHA-256 prefix `bc05a68a`). Request, input-token, and output-token counts matched the ledger exactly (Table 12). The export further splits input tokens into cached reads, 30-minute cache writes, and uncached input, whereas the ledger priced all input at the uncached rate and rounded each call's input and output charges up to whole micro-dollars. OpenAI's automatic prompt caching wrote 129,377 input tokens, billed at 1.25× the uncached rate, and read 22,124 at 0.1×. Re-pricing the export at published rates verified the same day gives `$0.031785`, 3.4% above the ledger's `$0.030752` estimate (4.1% above the `$0.030542` that the same token counts cost at the uncached list rate without per-call rounding; the rounding therefore absorbed part of the cache-write surcharge) and well below the `$0.149944` reserved, so every reservation still covered actual cost. An exactly correct token ledger therefore under-estimated cost through billing classes rather than token counts. This is a token-level reconciliation for one provider: the dollar figure is re-priced at published rates, not read from a dollar invoice or cost export.

**Table 12. Ledger-to-Provider Usage Reconciliation (`CF-139`, `274` Calls of `CF-166`, `gpt-6-luna`).**

| Quantity | OpenFlow ledger | Provider usage export | Result |
| :--- | :---: | :---: | :--- |
| Model requests | `274` | `274` | Exact match |
| Input tokens | `250,301` | `250,301` | Exact match |
| Output tokens | `11,024` | `11,024` | Exact match |
| Input by billing class (cached read / 30-min cache write / uncached) | Not modelled (all uncached) | `22,124` / `129,377` / `98,800` | Cache-write class unmodelled |
| Cost, USD (rates per 1M: input `0.10`, cached `0.01`, 30-min write `0.125`, output `0.50`) | `0.030752` configured | `0.031785` re-priced | Ledger `-0.001033` (`3.4%` low) |
| Reserved, USD | `0.149944` | — | Covered the re-priced cost |

**Silent prompt truncation on a local OpenAI-compatible server (`CF-163`).** On 9 December 2026 we found that the OpenAI-compatible `/v1` endpoint of Ollama 0.35.0 ignores the `num_ctx` option and ran at a 4,096-token context: a prompt of about 6,000 tokens (30k characters) reported 2,050 prompt tokens. Nothing else in the response signalled the loss; it was visible only as a reported prompt-token count far below the prompt's length. Because a truncated call reports fewer prompt tokens than were reserved for the full text, it cannot by itself breach the cap; the harm is a silently degraded answer and usage that describes what was processed rather than what was sent. Plain-text Ollama turns now use the native `/api/chat` endpoint with `num_ctx` sized to need (buckets from 4,096 to 131,072 tokens, capped at the model's context limit), and the remaining local calls that keep `/v1` (tool and image calls) fail closed as `provider_prompt_truncated`, with usage kept known, when reported prompt tokens fall far below the text (`tests/test_cf163_ollama_context.py`; `$0` spend). The frozen FinQA studies in Section 4.5 used the native API and are unaffected. *Limits:* the reconciliation covers one provider, one model, and one 274-call run, and stops at token counts plus published rates; the truncation result is one measured case on one Ollama version, and we did not survey other local servers.

### 4.8 Cloud Reference and Label-Free Escalation on FinQA (`CF-166`, `CF-164`)

**Capped cloud reference (`CF-166`).** To place the local FinQA results against a hosted model, we froze `CF166_FINQA_OPENAI_R1_PROTOCOL.json` (`5adf6a8e`) on 9 December 2026 before any paid call and reran the identical `CF-155` panel and step-structured `EXPR:`/`ANS:` + AST contract with only the model changed: OpenAI `gpt-6-luna` via Chat Completions with `reasoning_effort=none` and `max_completion_tokens=224`, matching the local `224`-token output contract, at published prices of USD 0.10 and 0.50 per million input and output tokens (verified 9 December 2026). All 274 calls (an 8-question `dev` rehearsal, which accepted 5/8 on both arms, then the 96-question `test` panel on both arms) were reserved before dispatch against per-question ledgers and a study-wide `$1.00` cap within the owner's `$5.00` cumulative cap. All usage was reported (0 unknown, 0 violations, 0 reasoning tokens). Configured spend was `$0.0308` (`$0.0018` `dev`, `$0.0290` `test`), re-priced to `$0.031785` in Section 4.7. The comparison with local receipts is descriptive; no hypothesis test against them was pre-registered.

**Table 13. Cloud Reference on the Frozen FinQA Panel (`CF-166`, `N=96` per Arm, Identical `CF-155` Contract).**

| Model (study) | Evidence arm | Accepted (`Strict`) | Tokens / accepted | Median latency |
| :--- | :--- | :---: | :---: | :---: |
| `qwen3.5:4b` (`CF-155`) | Full first | `47/96` (`45`) | `2,872` | `3.40 s` |
| `qwen3.5:4b` (`CF-155`) | Focused first | `48/96` (`47`) | `1,564` | `2.32 s` |
| `qwen3.5:9b` (`CF-157`) | Full first | `51/96` (`50`) | `2,602` | `6.79 s` |
| `qwen3.5:9b` (`CF-157`) | Focused first | `48/96` (`48`) | `1,533` | `4.49 s` |
| **`gpt-6-luna` (`CF-166`)** | Full first | **`59/96` (`58`)** | `2,439` | `1.30 s` |
| **`gpt-6-luna` (`CF-166`)** | Focused first | **`61/96` (`61`)** | `1,685` | `1.53 s` |

At about `$0.00015` per question, the cloud model accepted 59/96 and 61/96 against 47/96–51/96 for the local workers. Between its own arms, focused-first evidence cut tokens per accepted answer by 30.9% (paired bootstrap 95% interval 21.7%–39.4%) with no significant acceptance difference (61 vs. 59; discordant 4 vs. 2, exact McNemar $p=0.69$), so the evidence-focusing effect of Section 4.5 carries over to the hosted model; on this task accuracy per dollar favours the cloud model, while the local workers offer data locality and zero marginal cost.

**Label-free escalation (`CF-164` retrospective; `CF-166` cascade exploratory).** `CF-155` and `CF-157` escalate only when the small model gives no answer (`C0`). `CF-164` (protocol `d3bbcd16`, frozen before any trigger statistic was computed; report `16181614`; no model calls, `$0`) replays the frozen `4B` and `9B` receipts with a trigger `C1` that also escalates when either of two parameter-free signals fires on the `4B` response: its `EXPR` value disagrees with its `ANS` line (allowing ×100 and ÷100), or an `EXPR` operand does not appear in the evidence shown. `C1` raised acceptance over `C0` by 3/96 on both evidence arms (paired bootstrap 95% interval 0.0 to +7.3 points; discordant pairs 3 vs. 0; exact McNemar $p=0.25$), which is not significant at $N=96$. The signals were precise (trigger precision 0.83 focused-first, 0.79 full-first) but caught only about a fifth of wrong `4B` answers (recall 0.21 and 0.22), because most `4B` errors were internally consistent and grounded. Substituting `gpt-6-luna` for the `9B` as the escalation stage, a pairing that was not pre-registered, gave 53/96 on both arms while sending 12/96 (focused first) and 14/96 (full first) of questions to the cloud: +5/96 over `C0` on each arm (discordant 5 vs. 0, exact McNemar $p=0.0625$; paired bootstrap 95% intervals +1.0 to +10.4 points focused first and +1.0 to +9.4 points full first), still less than half of the gap to cloud-only (Table 14).

**Table 14. Label-Free Escalation Replays on FinQA (`N=96` per Arm; Accepted, with Escalations in Parentheses).**

| Evidence arm and escalation stage | `4B` only | `C0`: no answer | `C1`: + low-confidence signals | Stage-two model only | Oracle ceiling (uses labels) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Focused first → `9B` (`CF-164`, retrospective) | `48` | `49` (`3`) | **`52`** (`12`) | `48` | `60` |
| Full first → `9B` (`CF-164`, retrospective) | `47` | `47` (`4`) | **`50`** (`14`) | `51` | `60` |
| Focused first → `gpt-6-luna` (`CF-166`, exploratory) | `48` | `48` (`3`) | **`53`** (`12`) | `61` | `69` |
| Full first → `gpt-6-luna` (`CF-166`, exploratory) | `47` | `48` (`4`) | **`53`** (`14`) | `59` | `66` |

*Limits:* one 96-question panel and one model pair per escalation stage. `CF-164` replays already-observed outputs, and its cascade cost assumes the `9B` call would match its standalone receipt; `CF-164`'s `8`-question `dev` rehearsal fired no signal and so could not rehearse `C1`; and the `CF-166` cascade pairing was not pre-registered. A pre-registered prospective cascade on a larger panel is required before any claim of improvement.

### 4.9 Measured Honest-Provider Ledger Gap (`CF-171`)

Section 4.7 found the cache-write gap after the fact. `CF-171` measures it prospectively and asks whether OpenFlow's reservation rules still bound the bill. We froze `CF171_LEDGER_GAP_R1_PROTOCOL.json` (`9dad5586`) on 9 December 2026 before any `CF-171` call, with five hypotheses. The paid part sent 130 sequential Chat Completions calls to `gpt-6-luna` (`reasoning_effort=none`) built from pinned FinQA filing text: 30 unique prompts below the 1,024-token caching minimum (`short`), 30 unique prompts of about 5,300 tokens whose first characters differ (`long unique`), 10 groups of 4 calls sharing one such prefix about 1 s apart (`shared prefix`), and 30 streamed calls with `include_usage` of about 2,700 tokens, 20 of them closed by the client after the first content chunk (`aborted`) and 10 streamed to the end (`completed`). Every call was reserved before dispatch in its own durable ledger on the byte envelope at the 30-minute cache-write input rate, settled at the cost implied by the response's `usage.prompt_tokens_details` (`cached_tokens`, `cache_write_tokens`), and counted against a `$0.25` study cap that charged each call with unknown usage its full reservation. The study spent `$0.053648` on calls with known usage, at most `$0.088606` including the held aborted calls (the aborted calls were later found unbilled), with no refusal, violation, or model substitution (receipt `9a1f903c`). After R1 rejected the shared-prefix hypothesis, we froze a follow-up (`CF171_CACHE_REUSE_R2_PROTOCOL.json`, `9a40c0aa`) varying the gap between calls sharing a prefix (2, 10, or 30 s) and whether a per-group `prompt_cache_key` was set (54 calls, `$0.036264`, receipt `0776f829`).

**Table 15. Measured Billing Classes and Reservation Soundness (`CF-171`, `gpt-6-luna`; Flat Ledger Prices All Input at the Uncached Rate).**

| Condition | Calls | Input billed as cache write / cached read | Flat ledger vs. billed cost | Uncached-rate reservation exceeded (exact tokens / byte envelope) | Cache-write-rate reservation exceeded |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Short unique (≈560 tokens) | `30` | `0%` / `0%` | `0.0%` | `0/30` / `0/30` | `0/30` |
| Long unique (≈5,300 tokens) | `30` | `99.9%` / `0%` | `-19.9%` | `30/30` / `0/30` | `0/30` |
| Shared prefix, ≈1 s apart (R1) | `40` | `99.9%` / `0%` | `-19.9%` | `40/40` / `0/40` | `0/40` |
| Shared prefix, 2/10/30 s apart, ± `prompt_cache_key` (R2) | `54` | `99.9%` / `0%` | `-19.9%` | — | — |
| Completed stream (400-token cap) | `10` | `99.9%` / `0%` | `-12.5%` | `10/10` / `0/10` | `0/10` |
| Aborted stream (closed after first chunk) | `20` | usage never received (`20/20`); not billed (`0` requests, `0` tokens in export) | n/a (billed `$0`) | — | — |

Three results follow. First, above the caching minimum essentially every input token was billed as a cache write at 1.25× the uncached rate, so a ledger with exactly correct token counts under-stated billed cost by 19.9% for short answers and 12.5% for 400-token answers, and was exact below the minimum. Second, repeat calls did not read the cache: across R1 and R2, none of 66 calls that repeated a 5,300-token prefix 1–30 s after an earlier call read a cached token, with or without `prompt_cache_key`; each was billed as a fresh write. Automatic caching thus raised rather than lowered the cost of back-to-back reuse on this day, and a call's billing class could not be predicted from prompt structure. Third, the reservation rule decides soundness. A reservation priced at the uncached input rate on exact prompt tokens, as a tokenizer-based gateway would compute it, was exceeded by the billed cost on all 80 R1 calls that wrote to the cache. OpenFlow's byte envelope was never exceeded, but only because it over-reserves input about four-fold; pricing input at the highest billing class it may fall into (here the 30-minute write rate) bounded every call under either estimate, and for any split of the input across classes, since no class costs more per token. OpenFlow now applies this rule: a model may declare cached-read and cache-write prices, reservations price input at the highest declared class, and settlement uses the classes reported in each response (`CF-168`, `tests/test_cf168_cache_pricing.py`); applied to the Section 4.7 export totals, this settlement reproduces the re-priced `$0.031785` to within one micro-dollar of rounding. Every client-cancelled stream ended without a usage chunk, so its usage was unknown to the client and its reservation stayed held. The provider's daily usage export for 9 December (downloaded after the day closed, SHA-256 prefix `e1f348ff`) settles both open questions. After subtracting the 274 `CF-166` calls of Table 12, it holds 164 `gpt-6-luna` requests, 704,267 input tokens (687,097 as 30-minute cache writes, 17,170 uncached, 0 cached reads), and 4,616 output tokens. That is exactly the number of `CF-171` calls that reported usage (110 in R1 and 54 in R2), and re-priced at published rates it costs `$0.089912`, the same as the sum of the per-response settlements. The 20 cancelled streams therefore added no requests, tokens, or cost, although each had already returned a content chunk, and the billing classes reported per response matched the billed classes. Holding their full reservations (`$0.034958`) was thus conservative by the whole amount on this day. Because the provider documents no rule for cancelled streams, OpenFlow keeps holding such reservations until the export confirms them rather than releasing them at zero.

**Silent local truncation, measured.** The free part of the same protocol sent prompts of 1,000–12,000 planned tokens to `qwen3.5:0.8b` and `qwen3.5:4b` on Ollama 0.35.0 through both the native API (with sized `num_ctx`) and the OpenAI-compatible `/v1` endpoint. Below the 4,096-token default context, `/v1` reported 2 fewer prompt tokens than the native API (its chat template differs). Every prompt above it (4,235 to 11,991 native tokens) was reported as exactly 2,050 prompt tokens with HTTP 200, so 52%–83% of the prompt was dropped without an error. The truncation check of Section 4.7 flagged all 8 truncated cases and none of the 8 intact ones. *Deviation:* the frozen rule labelled a case truncated whenever `/v1` reported fewer tokens than the native API, which also counts the 2-token template difference; we report truncation as `/v1` below 90% of the native count and leave the raw counts in the receipt (`404d2884`).

*Limits:* one provider, one model, one day, and filing text only; caching behaviour may depend on provider load and routing, and other days or prompt layouts may produce reads. The ledger error depends on the output share of cost. The abort-billing and billing-class results come from aggregate subtraction over a token-level export re-priced at published rates, not from a per-request or dollar invoice, and from one day on which cancelled streams went unbilled; the provider does not document this behaviour.

---

## 5. Limitations and Future Work

**Internal and construct validity.** Controlled missing-usage, stream-drop, and estimator-drift faults isolate specific accounting failure modes; `GH` defines the conservative zero-unknown-admission anchor, while `CF-148 R2` adds `Bounded Wait-for-Reconciliation` and `Optimistic Stage-Quota` to benchmark non-trivial scheduler alternatives. Procedure completion, branch unit tests, strict bundle serialization, and within-cap correctness measure distinct construct layers and are never interchangeable. Cloud reconciliation in Table 3 verifies zero-delta consistency against telemetry-derived shadow billing (`is_independent_cash_invoice = false`) under `$0` free-tier quotas; a separate paid run has since been reconciled at token level against one provider's usage export (Section 4.7), while reconciling dollars against a provider cost export or issued invoice remains open (`CF139_DAILY_WORKFLOW_COST_PROTOCOL.md`).

**External validity and secondary modules.** Our live evaluations span `qwen3.5` (`0.8B`–`9B`), Groq `gpt-oss-20b`, NVIDIA NIM `Nemotron` endpoints, and, for the FinQA reference only, OpenAI `gpt-6-luna`, across flat fan-outs up to eight branches and hierarchical DAGs up to three waves (seven nodes). Larger enterprise multi-tenant graphs, natural production outage distributions, and human-rated open-ended quality remain future work. On FinQA, step-structured AST tool evaluation across `4B` and `9B` workers lifted acceptance from `19.8%`–`22.9%` up to `50.0%`–`53.1%` while preserving `41.1%`–`45.5%` token-per-accepted-answer savings (`6×`–`7×` higher acceptance under a `4,096`-token cap), though results remain specific to local non-thinking `Qwen3.5` models on non-percentage numeric filing questions (enabling `think=True` on `4B` exhausted a `1,024`-token output cap before visible output on `dev` checks) without external training-contamination guarantees. Proposition 2's sequential ACI bound showed counterfactual gains (`+7.645` workflows) but no live verified advantage over a rolling-quantile buffer on the small `N=32` stateful pilot (Table A2), and selective `<think>` preemption requires baseline models that complete visible answers within cap when thinking is enabled. Subprocess code verifiers enforce resource limits rather than OS-level sandboxing, and PostgreSQL concurrency tests cover single-node `16.15` deployments.

**Late usage, reconciliation, and escalation.** `CF-165` is a synthetic virtual-clock study whose fault rates, delays, and lost fraction are assumptions; measured provider usage-reporting delays and missing-usage rates are needed before its curves apply to real providers. The `CF-139` reconciliation covers one provider, one model, and one run; it matched tokens, not dollars, and its cost gap came from a billing class (automatic cache writes) that the cost model did not price at the time; class-aware pricing has since been added (Section 4.9). `CF-171` measures billing classes for one model on one day with filing text, and its abort-billing result (cancelled streams unbilled) rests on one day's aggregate token export; the truncation sweep covers two models on one local server version. The `CF-164` escalation result is a retrospective replay and the `CF-166` cascade analysis is exploratory, both on a single panel of $N=96$ questions, so a pre-registered prospective run on a larger panel is required. Finally, we read the three closest concurrent works [50, 51, 53] in full but several other 2026 preprints [48, 49, 52, 54–56] mainly at abstract or partial-text depth, the three closest are unreviewed preprints whose code was not available to run.

## 6. Conclusion and Artifacts

OpenFlow builds on pre-dispatch reservation and durable ledgers, which concurrent agent-runtime work also establishes, and contributes a lifecycle for calls whose usage arrives late or never: unresolved holds are retained under partial telemetry loss, intact DAG subtrees are reused during surgical repair, reservation surplus is reclaimed asynchronously when late usage arrives, and Global Halt and Budgeted Continuation are compared as explicit hold policies. Across 100 WAN cloud runs (`289` calls, `55,249` reconciled tokens), 124 loopback `LangGraph` runs, 504 three-wave seven-node sustained-arrival DAG runs (`CF-148 R2`), and three paired 96-question FinQA evaluations (`CF-153`, `CF-155`, and `CF-157`; `576` runs, `647` calls), OpenFlow prevented realized budget overruns whenever per-call reservations held, matched optimistic within-cap live DAG throughput without its `33.3%` silent overrun rate, and reduced local FinQA tokens per accepted answer by `41.1%`–`51.4%` across `22.9%`–`53.1%` held-out accuracy operating points. In a synthetic late-usage study, Budgeted Continuation kept $\text{pass}^8$ at 0.925 when 20% of late usage never arrived, whereas Global Halt fell to 0.20 and booking missing usage as zero exceeded tight caps in 29–75% of trials. A token-level reconciliation matched one provider's usage export exactly yet found a 3.4% re-priced cost gap from automatic cache-write billing, still covered by reservations, and a local OpenAI-compatible server was found to truncate prompts silently; the hard cap held in both cases. A pre-registered follow-up showed that automatic caching billed nearly all long input as cache writes with no reads on repeated prefixes, so that exact-token reservations at the uncached rate were exceeded on every such call while cache-write-rate reservations held. Client-cancelled streams returned no usage to the client yet were absent from the provider's billed export, which matched the per-response settlements to the micro-dollar. A capped cloud reference reached 61/96 on the same FinQA panel for `$0.031785` re-priced.

Appendices A and B map the main and exploratory results to immutable receipts and offline verifiers. The v3.6 results are unified in `scripts/verify_v36_release.py` (`docs/paper/PAPER_CODE_ALIGNMENT_PROOF_v3.6.json`); the v3.7 additions in Sections 4.6–4.9 are reproduced by their own study scripts and receipts listed in Table A4 and are not yet covered by that unified verifier. Public archival deposition (Zenodo DOI) and a dollar-level reconciliation against a provider cost export or invoice remain next steps.

---

## References

[1] L. Chen, M. Zaharia, and J. Zou, "FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance," *Transactions on Machine Learning Research (TMLR)*, 2024 (arXiv:2305.05176).  
[2] I. Ong, A. Almahairi, V. Wu, W.-L. Chiang, T. Wu, J. E. Gonzalez, M. W. Kadous, and I. Stoica, "RouteLLM: Learning to Route LLMs from Preference Data," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2025 (arXiv:2406.18665v4).  
[3] P. Aggarwal, A. Madaan, A. Anand, S. P. Potharaju, S. Mishra, P. Zhou, A. Gupta, D. Rajagopal, K. Kappaganthu, Y. Yang, S. Upadhyay, M. Faruqui, and Mausam, "AutoMix: Automatically Mixing Language Models," in *Advances in Neural Information Processing Systems (NeurIPS)*, vol. 37, pp. 131000–131034, 2024 (arXiv:2310.12963v5).  
[4] D. Ding, A. Mallick, S. Zhang, C. Wang, D. Madrigal, M. D. C. Hipolito Garcia, M. Xia, L. V. S. Lakshmanan, Q. Wu, and V. Rühle, "BEST-Route: Adaptive LLM Routing with Test-Time Optimal Compute," in *Proceedings of the International Conference on Machine Learning (ICML)*, PMLR, vol. 267, pp. 13870–13884, 2025 (arXiv:2506.22716).  
[5] J. Xue, Q. Lou, J. Xing, and H. Huang, "R2-Router: A New Paradigm for LLM Routing with Reasoning," in *Proceedings of the International Conference on Machine Learning (ICML)*, PMLR, vol. 306, pp. 143255–143268, 2026 (arXiv:2602.02823v2).  
[6] M. Zaharia, O. Khattab, L. Chen, J. Q. Davis, H. Miller, C. Potts, J. Zou, M. Carbin, J. Frankle, N. Rao, and A. Ghodsi, "The Shift from Models to Compound AI Systems," *Berkeley Artificial Intelligence Research (BAIR)*, 2024, `https://bair.berkeley.edu/blog/2024/02/18/compound-ai-systems/`.  
[7] Y. Li, Z. Gao, and L. V. S. Lakshmanan, "WISERouter: LLM Routing with Workload Budget Constraint," *arXiv preprint arXiv:2607.23765v1*, 2026.  
[8] C. H. Lee and P. Wong, "Drift-Aware LLM Routing with Sparse Contexts and Shared Budgets," *arXiv preprint arXiv:2609.00662v1*, 2026.  
[9] H. Hakala, L. Mattila, J.-P. Koskinen, M. Stura, and J. Loughney, "Diameter Credit-Control Application," Internet Engineering Task Force (IETF), RFC 4006, Aug. 2005, doi: 10.17487/RFC4006; obsoleted by L. Bertz, D. Dolson, and Y. Lifshitz, Eds., "Diameter Credit-Control Application," IETF, RFC 8506, Mar. 2019, doi: 10.17487/RFC8506.  
[10] J. Dean and L. A. Barroso, "The Tail at Scale," *Communications of the ACM*, vol. 56, no. 2, pp. 74–80, Feb. 2013, doi: 10.1145/2408776.2408794.  
[11] S. Wang, J. White, S. Allahyar, D. Atreja, U. Zaratiana, and K. Zhang, "Dynamic LLM Routers are Often Misguided," *arXiv preprint arXiv:2610.02762v1*, 2026.  
[12] V. Kapoor, A. Gupta, H. Chen, A. Beniwal, J. Huang, and A. Kumar, "TRIM: Hybrid Inference via Targeted Stepwise Routing in Multi-Step Reasoning Tasks," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2026 (arXiv:2601.10245).  
[13] S. Lee, D. Kim, H. Koh, N. Yang, and K. Jung, "Confidence-Guided Stepwise Model Routing for Cost-Efficient Reasoning," in *Proceedings of the AAAI Conference on Artificial Intelligence*, vol. 40, no. 37, pp. 31483–31491, 2026, doi: 10.1609/aaai.v40i37.40413 (arXiv:2511.06190v2).  
[14] K. Montgomery, S. Tan, Y. Chen, S. Zhuang, T. Zhang, R. A. Popa, and C. Wang, "Budget-aware Test-time Scaling via Discriminative Verification," *arXiv preprint arXiv:2510.14913v1*, 2025.  
[15] Y. Yue, G. Zhang, B. Liu, G. Wan, K. Wang, D. Cheng, and Y. Qi, "MasRouter: Learning to Route LLMs for Multi-Agent Systems," in *Proceedings of the 63rd Annual Meeting of the Association for Computational Linguistics (Volume 1: Long Papers)*, Vienna, Austria, Jul. 2025, pp. 15549–15572, doi: 10.18653/v1/2025.acl-long.757.  
[16] R. K. Paul and S. Nandy, "AgentRouter: Heterogeneous Model Routing for Cost-Optimal Multi-Step Agentic Workflows," in *ICML 2026 Workshop on Statistical Frameworks for Uncertainty in Agentic Systems (AgenticUQ)*, 2026 (arXiv:2609.22951v1).  
[17] S. Li, A. M. Abdelmoniem, and S. Wang, "ProgRouter: Online Progress-Guided Orchestration for Multi-Agent LLM Workflows under Quality-Cost Tradeoffs," in *Findings of the Association for Computational Linguistics: EMNLP 2026*, 2026, pp. 3272–3287, doi: 10.18653/2026.findings-emnlp.156.  
[18] J. Dekoninck, M. Baader, and M. Vechev, "A Unified Approach to Routing and Cascading for LLMs," in *Proceedings of the 42nd International Conference on Machine Learning (ICML)*, PMLR, vol. 267, pp. 12987–13010, 2025 (arXiv:2410.10347v6).  
[19] S. Yao, J. Zhao, D. Yu, N. Du, I. Shafran, K. Narasimhan, and Y. Cao, "ReAct: Synergizing Reasoning and Acting in Language Models," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2023 (arXiv:2210.03629).  
[20] I. Uddin and A. Bauer, "Conformal LLM Routing with Distribution-Free Safety Guarantees," in *Proceedings of the 64th Annual Meeting of the Association for Computational Linguistics (Volume 4: Student Research Workshop)*, San Diego, California, United States, Jul. 2026, pp. 791–799, doi: 10.18653/v1/2026.acl-srw.70.  
[21] Q. Wu, G. Bansal, J. Zhang, Y. Wu, B. Li, E. Zhu, L. Jiang, X. Zhang, S. Zhang, J. Liu, A. H. Awadallah, R. W. White, D. Burger, and C. Wang, "AutoGen: Enabling Next-Gen LLM Applications via Multi-Agent Conversation," in *Proceedings of the First Conference on Language Modeling (COLM)*, 2024 (arXiv:2308.08155).  
[22] Y. Moslem and J. D. Kelleher, "Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey," *Transactions on Machine Learning Research (TMLR)*, 2026 (arXiv:2603.04445).  
[23] R. Mahmood, "Routing, Cascades, and User Choice for LLMs," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2026 (arXiv:2602.09902).  
[24] W. Jitkrittum, H. Narasimhan, A. S. Rawat, J. Juneja, C. Wang, Z. Wang, A. Go, C.-Y. Lee, P. Shenoy, R. Panigrahy, A. K. Menon, and S. Kumar, "Universal Model Routing for Efficient LLM Inference," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2026 (arXiv:2502.08773v2).  
[25] J. Yang, Q. Wu, Z. Feng, Z. Zhou, D. Guo, and X. Chen, "Quality-of-Service Aware LLM Routing for Edge Computing With Multiple Experts," *IEEE Transactions on Mobile Computing*, vol. 24, no. 12, pp. 13648–13662, Dec. 2025, doi: 10.1109/TMC.2025.3590969.  
[26] X. Chen, M. Zhang, R. Wang, M. Wang, T. Du, Z. Wu, Y. Zhao, C. Xu, and G.-M. Muntean, "Semantics-Aware Scheduling for Low-Latency LLM Serving in Heterogeneous Computing Networks," *IEEE Transactions on Cloud Computing*, Early Access, 2026, doi: 10.1109/TCC.2026.3733042.  
[27] P. Luo, M. Yuan, N. Zhang, R. Zhong, J. Zhang, C. Hu, and X.-Y. Li, "CALSI: Context-Aware Layer Skipping Inference for On-Device LLM Serving," *IEEE Transactions on Mobile Computing*, vol. 25, no. 10, pp. 17863–17878, Oct. 2026, doi: 10.1109/TMC.2026.3697502.  
[28] J. Jiang, Y. Chen, Z. Zhang, B. He, P. Luo, M. Lu, Y. Chen, H. Zhang, J. Du, D. Huang, and Y. Lu, "Efficient KV Cache Spillover Management on Memory-Constrained GPU for LLM Inference," *IEEE Transactions on Parallel and Distributed Systems*, vol. 37, no. 1, pp. 90–105, Jan. 2026, doi: 10.1109/TPDS.2025.3626974.  
[29] W. Kwon, Z. Li, S. Zhuang, Y. Sheng, L. Zheng, C. H. Yu, J. E. Gonzalez, H. Zhang, and I. Stoica, "Efficient Memory Management for Large Language Model Serving with PagedAttention," in *Proceedings of the 29th Symposium on Operating Systems Principles (SOSP)*, Koblenz, Germany: ACM, Oct. 2023, pp. 611–626, doi: 10.1145/3600006.3613165.  
[30] L. Zheng, L. Yin, Z. Xie, C. Sun, J. Huang, C. H. Yu, S. Cao, C. Kozyrakis, I. Stoica, J. E. Gonzalez, C. Barrett, and Y. Sheng, "SGLang: Efficient Execution of Structured Language Model Programs," in *Advances in Neural Information Processing Systems (NeurIPS)*, vol. 37, 2024 (arXiv:2312.07104).  
[31] O. Khattab, A. Singhvi, P. Maheshwari, Z. Zhang, K. Santhanam, S. Vardhamanan A., S. Haq, A. Sharma, T. T. Joshi, H. Moazam, H. Miller, M. Zaharia, and C. Potts, "DSPy: Compiling Declarative Language Model Calls into State-of-the-Art Pipelines," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2024 (arXiv:2310.03714).  
[32] H. Garcia-Molina and K. Salem, "Sagas," in *Proceedings of the 1987 ACM SIGMOD International Conference on Management of Data*, San Francisco, CA, USA: ACM, May 1987, pp. 249–259, doi: 10.1145/38713.38742.  
[33] X. Tang, W. Cao, H. Tang, T. Deng, J. Mei, Y. Liu, C. Shi, M. Xia, and Z. Zeng, "Cost-Efficient Workflow Scheduling Algorithm for Applications With Deadline Constraint on Heterogeneous Clouds," *IEEE Transactions on Parallel and Distributed Systems*, vol. 33, no. 9, pp. 2079–2092, Sep. 2022, doi: 10.1109/TPDS.2021.3134247.  
[34] A. Taghinezhad-Niar and J. Taheri, "Fault-Tolerant Cost-Efficient Scheduling for Energy and Deadline-Constrained IoT Workflows in Edge-Cloud Continuum," *IEEE Transactions on Services Computing*, vol. 18, no. 5, pp. 2892–2903, Sep./Oct. 2025, doi: 10.1109/TSC.2025.3599497.  
[35] W. Pan and Z. Liu, "Rollback Is Not Undo: Path-Dependent Failures in LLM-Arbitrated Network Control," in *IEEE INFOCOM 2026 — IEEE Conference on Computer Communications*, May 2026, pp. 1–6, doi: 10.1109/INFOCOM59046.2026.11571400.  
[36] LangChain, "LangGraph," software, v1.0.0 (released 17 Oct. 2025) and v1.2.24 (released 20 Nov. 2026), MIT License, `https://github.com/langchain-ai/langgraph` (accessed 1 Dec. 2026).  
[37] A. Stevens, "Tollgate," software, v0.3.0 (MIT License), Sakura Sky, 30 Oct. 2026, `https://github.com/sakura-sky/tollgate/releases/tag/v0.3.0` (accessed 4 Dec. 2026).  
[38] T. Chawla and S. Koul, "Who spent all the tokens? Real-time, run-scoped cost control for AI agents," Microsoft Command Line, 13 Aug. 2026, `https://commandline.microsoft.com/tokenops-real-time-run-scoped-cost-control-ai-agents/` (verified 27 Nov. 2026).  
[39] V. Vovk, A. Gammerman, and G. Shafer, *Algorithmic Learning in a Random World*, New York, NY, USA: Springer, 2005, ISBN 978-0-387-00152-4.  
[40] I. Gibbs and E. Candès, "Adaptive Conformal Inference Under Distribution Shift," in *Advances in Neural Information Processing Systems (NeurIPS)*, vol. 34, pp. 1660–1672, 2021 (arXiv:2106.00170).  
[41] A. N. Angelopoulos, S. Bates, A. Fisch, L. Lei, and T. Schuster, "Conformal Risk Control," in *Proceedings of the International Conference on Learning Representations (ICLR)*, Spotlight, 2024 (arXiv:2208.02814).  
[42] V. Quach, A. Fisch, T. Schuster, A. Yala, J. H. Sohn, T. S. Jaakkola, and R. Barzilay, "Conformal Language Modeling," in *Proceedings of the International Conference on Learning Representations (ICLR)*, 2024 (arXiv:2306.10193).  
[43] N. Muennighoff, Z. Yang, W. Shi, X. L. Li, L. Fei-Fei, H. Hajishirzi, L. Zettlemoyer, P. Liang, E. Candès, and T. Hashimoto, "s1: Simple Test-Time Scaling," in *Proceedings of the 2025 Conference on Empirical Methods in Natural Language Processing*, 2025, pp. 20275–20321, doi: 10.18653/v1/2025.emnlp-main.1025.  
[44] Berri AI, "LiteLLM," software, v1.111.1 (released 29 Nov. 2026; MIT License except `litellm/enterprise/`, licensed separately), `https://github.com/BerriAI/litellm` (accessed 1 Dec. 2026); feature docs: "Agent Iteration Budgets," `https://docs.litellm.ai/docs/a2a_iteration_budgets`.  
[45] D. T. Mahato, "AgentLoop Admission Budgets," software documentation, v0.3.0, Nov. 2026, `https://github.com/dipeshbabu/agentloop/blob/v0.3.0/docs/BUDGETS.md`.  
[46] H. B. Pasandi, N. Arabzadeh, M. Pan, T. Xu, S. Darabi, M. Hosseini, and H. Haddadi, "Patient Bytes: A Reliability-Budgeted Scheduler for Agentic LLM Workflows," AgenticOS '26, Prague, Czechia, Sep. 2026, author copy, `https://hanabhp.github.io/files/PatientBytes_AgenticOS26.pdf`.  
[47] Z. Chen, W. Chen, C. Smiley, S. Shah, I. Borova, D. Langdon, R. Moussa, M. Beane, T.-H. Huang, B. Routledge, and W. Y. Wang, "FinQA: A Dataset of Numerical Reasoning over Financial Data," in *Proc. EMNLP*, 2021, pp. 3697–3711, doi: 10.18653/v1/2021.emnlp-main.300.  
[48] S. Khan, "Token Budgets: An Empirical Catalog of 63 LLM-Agent Budget-Overrun Incidents, with an Affine-Typed Rust Mitigation as a Case Study," *arXiv preprint arXiv:2606.04056v1*, 2 Jun. 2026.  
[49] Y. Zhang, "Agent libOS: A Runtime Substrate for Capability-Controlled Self-Evolving LLM Agents," *arXiv preprint arXiv:2606.03895v3*, 18 Aug. 2026.  
[50] Z. Chen, Y. Lyu, S. Li, H. Chen, and C. Shan, "Bounded Autonomy: A Trust-Anchored Defense Against Resource-Exhaustion Attacks on Tool-Augmented LLM Agents," *arXiv preprint arXiv:2611.30383v1*, 23 Nov. 2026.  
[51] G. Zhu and C. Wang, "Fault-Tolerant Budget Conservation in Distributed Multi-Agent Delegation," *arXiv preprint arXiv:2610.00349v1*, 29 Sep. 2026.  
[52] B. Mohammadi and L. Bindschaedler, "The Irreversibility Budget: Fleet-Level Risk Accounting and Admission Control for Agent Operating Systems," *arXiv preprint arXiv:2609.00275v1*, 31 Aug. 2026 (accepted at the 2nd AgenticOS Workshop @ SOSP, per the arXiv comment).  
[53] V. Acharya, "The Two-Ledger Model: Transaction-Grain Cost Accounting for Multi-Agent AI Systems Across Clouds, Models, and Systems of Record," *arXiv preprint arXiv:2611.06989v1*, 4 Nov. 2026.  
[54] X. Guo, Z. Zhao, C. S. Mitchell, and Y. Chen, "UnderPar: A Budget-Capped LLM Agent Harness for Lean Proof Optimization," *arXiv preprint arXiv:2612.07926v1*, 4 Dec. 2026.  
[55] I. Nabi, J. U. Alam, S. Hassan, S. A. Shuvo, M. F. A. Islam, Y. Rahman, and M. Hosain, "Does Your Agent Need to Know Its Budget? A Placebo-Controlled Experiment on LLM Coding Agents," *arXiv preprint arXiv:2611.21614v1*, 2026 (submission date listed by arXiv: 8 Aug. 2026).  
[56] Y. Lin, Z. Wang, M. Liu, Y. Shan, L. Bai, J. Zhang, X. Jin, B. Chen, J. Su, X. Wang, J. Pei, and M. Li, "BAGEN: Are LLM Agents Budget-Aware?," *arXiv preprint arXiv:2606.00198v1*, 29 May 2026.  
[57] G. Sun, Z. Wang, B. Tian, M. Liu, Z. Shen, S. He, Y. He, W. Ye, Y. Wang, and A. Li, "CoIn: Counting the Invisible Reasoning Tokens in Commercial Opaque LLM APIs," in *Findings of the Association for Computational Linguistics: EMNLP 2026*, Budapest, Hungary, Oct. 2026, pp. 7594–7620, doi: 10.18653/2026.findings-emnlp.363 (arXiv:2505.13778v1).  
[58] Z. Wang, G. Sun, Y. He, Z. Shen, B. Tian, and A. Li, "Predictive Auditing of Hidden Tokens in LLM APIs via Reasoning Length Estimation," *arXiv preprint arXiv:2508.00912v1*, 29 Jul. 2025.  
[59] S. Hoque, J. Zhang, J. Sun, and F. Suya, "Token Inflation: How Dishonest Providers Can Overcharge for Large Language Model Usage," *arXiv preprint arXiv:2605.30040v2*, 7 Nov. 2026.  
[60] C. Gu, X. L. Li, R. Kuditipudi, P. Liang, and T. Hashimoto, "Auditing Prompt Caching in Language Model APIs," in *Proceedings of the 42nd International Conference on Machine Learning (ICML)*, PMLR, vol. 267, 2025 (arXiv:2502.07776v2).  
[61] M. Zhang, Y. Lu, Y. Zhou, P. Xu, L. L. Cheong, C.-T. Lu, and H. Wang, "Collaborative LLM Numerical Reasoning with Local Data Protection," in *Proceedings of the AAAI Conference on Artificial Intelligence*, vol. 40, pp. 34772–34780, 2026 (arXiv:2504.00299v2).  
[62] Z. Wang, S. Li, P. Song, S. Chen, Q. Song, and Q. Liu, "Signed Rescue Routing: Harm-Aware Cascades for Efficient LLM Inference," *arXiv preprint arXiv:2609.07786v1*, 7 Sep. 2026.  
[63] A. Valkanas, S. Pal, P. Rumiantsev, Y. Zhang, and M. Coates, "C3PO: Optimized Large Language Model Cascades with Probabilistic Cost Constraints for Reasoning," in *Advances in Neural Information Processing Systems (NeurIPS)*, 2025 (arXiv:2511.07396v1).  
[64] S. Yao, N. Shinn, P. Razavi, and K. Narasimhan, "τ-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains," *arXiv preprint arXiv:2406.12045v1*, 2024.  

---

## Appendix A. Extended Benchmarks and Archived Pilot Summary

Table A1 summarizes the earlier edge-anchor, hosted GSM8K, cloud-pilot, sequential-DAG, and `N=120` tier-routing studies; Table A2 preserves the full per-arm breakdowns for the small exploratory delayed-usage (`CF-137`, `N=32`) and untyped finalizer-factorial (`CF-149`, `N=32`) local pilots discussed in Sections 4.1 and 4.5.

**Table A1. Extended Benchmarks (Edge-Anchor Recovery, Hosted GSM8K Panel) and Archived Pilots.**

| Study / Benchmark | Baseline | OpenFlow Result | Key Metric / Disclosure |
| :--- | :---: | :---: | :--- |
| **Edge-Anchor (`FINAL` B2,** $N{=}318$**)** | `65.41%` (`$0` local) | **`86.79%`** (`MLP`) / `84.0%` (`Log`) | `+21.38 pp` (Holm $p < 10^{-14}$); `-9.4%` cloud calls (`Log`); Rescue ECE `0.0225` |
| **Hosted GSM8K Panel (**`N=80`**)** | `58.75%` (`Super-512`) | **`91.25%`** (`73/80`, `26R / 0H`) | $p = 3.0 \times 10^{-8}$; `-44.8%` time vs. 2-call (`32` live Groq + `10` cached fallbacks) |
| **Initial Cloud Replication (`N=32`)** | `4/16` (`GH`) | **`11/16`** (`BC`, `8/8` headroom) | `1.73×` faulted Wave-1 speedup; `0/32` overruns; exposed `+24`-tok template drift |
| **Sequential Local DAGs (`N=30` each)** | `56.7%` mixed / `0%` stress | **`66.7%`** mixed / **`100%`** stress | `-14.7%` tok vs. Restart & `-17.0%` time vs. `RECR-D` (mixed); `-34.7%` tok (stress) |
| **Initial Local Tier Cohort (`N=120`)** | `0.0%` legacy `2B` recall | `62.5%` `2B` recall (`70.8%` pass) | Superseded by balanced `N=180` cohort (`87.5%` `2B`, `100%` `4B`/`unsolved` recall) |

**Table A2. Exploratory Stateful Delayed-Usage Local Pilot (`CF-137`, `N=32` Pairs) and Untyped Finalizer Factorial (`CF-149`, `N=32` Pairs).**

| Exploratory Study | Policy / Arm | Completed or Calls | Verified Within Cap | Overruns or Total Tokens | Tokens / Accepted or Note |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `CF-137` Delayed-Usage Pilot | Global Halt | `0/32` comp. | `0/32` | `0/32` ov. | Single stateful order; injected drift |
| `CF-137` Delayed-Usage Pilot | Budgeted Continuation | `18/32` comp. | `1/32` | `8/32` ov. | `10/10` recovery-block comp. (`1/10` ver.) |
| `CF-137` Delayed-Usage Pilot | Rolling-quantile buffer | `11/32` comp. | `2/32` | `2/32` ov. | `0/10` recovery-block comp. |
| `CF-137` Delayed-Usage Pilot | Two-Tier ACI | `11/32` comp. | `1/32` | `1/32` ov. | `0/10` recovery-block comp. |
| `CF-149` Finalizer Factorial | Global Halt + Model join | `80` calls | `1/32` | `7,637` tok (`0` ov.) | `7,637.0` tok/accepted |
| `CF-149` Finalizer Factorial | Global Halt + Deterministic | `64` calls | `1/32` | `4,951` tok (`0` ov.) | `4,951.0` tok/accepted |
| `CF-149` Finalizer Factorial | BC + Model join | `94` calls | `4/32` | `9,032` tok (`0` ov.) | `2,258.0` tok/accepted |
| `CF-149` Finalizer Factorial | BC + Deterministic | `72` calls | `4/32` | `5,346` tok (`0` ov.) | `1,336.5` tok/accepted (`-40.8%`) |

---

## Appendix B. Code and Evidence

Tables A3 and A4 map claims to code, protocols, and SHA-256 receipt prefixes; research-review files are under `docs/research-review/`. Payload digests hash sorted JSON prior to inserting `payload_sha256`; file digests hash the stored file bytes.

**Table A3. Payload and file SHA-256 prefixes for dual-digest study receipts.**

| Receipt | Payload digest prefix | File digest prefix |
| :--- | :--- | :--- |
| `live_dag_matched_r4` | `6570718a` | `6c7eea2e` |
| `final_confirmatory` | `c47adefe` | `0ddd4a1f` |
| `feasible_fallback_r7` | `809c8f9b` | `4f8c0b96` |
| `cf148_r2_controlled_deep_dag` | `f09f9e41` | `d392317d` |
| `cf148_r2_live_ollama_deep_dag` | `4f0cf26f` | `83e54748` |

**Table A4. Implementation, verifiers, and main receipts.**

| Mechanism | Code, offline verifier, and recorded evidence |
| :--- | :--- |
| Admission and storage | `durable_ledger.py` (`f7e2209c`), `workflow_proxy.py`. PostgreSQL 16.15 receipt (`23c33208`). |
| Cloud and shadow billing (Table 3) | `unknown_usage_policy.py`, `invoice_reconciler.py`. `cf131_cloud_r10c_report.json` (`d56e28d5`) and shadow export receipt (`c426fc25`). |
| Adaptive buffers, loopback, joint reanalysis (Tables 2, 4, 5) | `adaptive_policy.py`, `verify_paper_claims.py --version 3.1`. `cf125_local_r6_report.json` (`536b67af`) and `cf130_r9_report.json` (`69ccc704`). |
| Flat fan-out and index scaling (Table 6) | `run_cf146_fanout.py`, `verify_cf146_fanout.py`. Controlled (`c12cd7c6`), live `2B` (`60b35a7c`), and 40k-row index (`0effc1d6`) receipts. |
| Three-wave deep-DAG sustained load (Table 6) | `run_cf148_deep_dag.py`, `verify_cf148_deep_dag.py`. Protocol `CF148_DEEP_DAG_R2_PROTOCOL.json` (`bf734ba4`) and Table A3 receipts. |
| Local tier routing & holdout replay (Tables 7, 8) | `calibrated_tier_router.py`, `verifiers.py`, `dag.py`. Cohort (`4b2db39d`), selection (`51238249`), `r2` (`b07c0084`), and Table A3 reports. |
| Exploratory pilots & typed deliverables (Tables 9, A2) | `structured_bundle.py`, `verify_bundle_studies.py`. `cf137` (`ebe66f7a`), `cf149` (`f1f29f60`), and `cf150` (`e97690d0`). |
| FinQA `4B`/`9B` matrix (Table 10) | `verify_v36_release.py`; `CF-153` (`003e7acc`); `CF-155` (`4B` step+AST, `362ac67b`, `test` `40653361`); `CF-157` (`9B` step+AST, `ee9c1807`, `test` `e8ed7df3`). |
| Late-usage hold-policy study (Table 11) | `computeflow/research/late_usage_sim.py`, `workflow_proxy.py`; `python -m scripts.run_cf165_late_usage_study` (refuses to run if protocol, config, or sources changed). Protocol `CF165_LATE_USAGE_R0_PROTOCOL.json` (payload `e735d9a5`) and report `CF165_LATE_USAGE_R0.json` (`95f40186`); `0` model calls, `$0`. |
| Provider usage reconciliation (Table 12) | `CF139_OPENAI_USAGE_RECONCILIATION_R1.json`; owner-downloaded usage export `openai_completions_usage_2026-12-03_2026-12-09.csv` (file `bc05a68a`). Token-level only; dollars re-priced at published rates. |
| Local truncation fix (Section 4.7) | `tests/test_cf163_ollama_context.py`; cumulative paid spend cap record `docs/models/CF163_CLOUD_SPEND_CAP_2026-12-09.json` (`$5.00`). |
| Cloud FinQA reference (Table 13) | `scripts/run_cf166_finqa_openai.py` (runner `2b271f4d`); protocol `CF166_FINQA_OPENAI_R1_PROTOCOL.json` (`5adf6a8e`); `dev` (`74bf88e3`) and `test` (`9965f240`) receipts under `experiments/models/cf166-finqa-openai-r1/`; `$0.0308` configured, `$0.031785` re-priced. |
| Label-free escalation (Table 14) | `python -m scripts.replay_cf164_confidence_cascade`; protocol `CF164_FINQA_CONFIDENCE_CASCADE_R0_PROTOCOL.json` (payload `d3bbcd16`) and report `CF164_FINQA_CONFIDENCE_CASCADE_R0.json` (`16181614`), `$0`. Exploratory `CF-166` cascade in `CF166_FINQA_OPENAI_R1_RESULTS.md`. |
| Measured ledger gap and truncation (Table 15) | `scripts/run_cf171_ledger_gap.py` (`0a7f7547`) and `scripts/run_cf171_cache_reuse_r2.py` (`bf8c79b0`); protocols `CF171_LEDGER_GAP_R1_PROTOCOL.json` (`9dad5586`) and `CF171_CACHE_REUSE_R2_PROTOCOL.json` (`9a40c0aa`); receipts under `experiments/models/cf171-ledger-gap-r1/` (`openai` `9a1f903c`, `r2` `0776f829`, `local` `404d2884`); `tests/test_cf171_ledger_gap.py`; `$0.089912` known and confirmed by the 2026-12-09 usage export (`completions_usage_2026-12-04_2026-12-10.csv`, `e1f348ff`); the 20 aborted calls were not billed (`$0`). |

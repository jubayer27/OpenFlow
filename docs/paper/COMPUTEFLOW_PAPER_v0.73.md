<callout icon="🧪" color="yellow_bg">
	**Revision v0.73 — prepared for independent methods/evidence review (not journal-submission ready).** Updated 2026-10-14. Venue-neutral Q2-journal draft; indexing system, category, journal and author contact details remain unselected. This revision preserves the ten-task pilot and interrupted panel, adds a low-volume NVIDIA endpoint diagnostic, and proposes a narrower NVIDIA-only evaluation using Nemotron 3.5 Lightning and Nemotron 3 Super. The diagnostic found one GPT-OSS timeout, one Lightning output-cap exhaustion, one successful Lightning response at a larger cap, and one correct Super response. These arithmetic checks are not benchmark results. No paid OpenAI or Groq calls were made. The independent reviewer must approve the benchmark/scorer, comparator, quality margin, power analysis, endpoint protocol and baseline scope before any confirmatory collection is frozen. Main results remain pending.
</callout>
## Working title
**ComputeFlow: Observation-Driven Resource Orchestration for Cost-Aware LLM Inference**
**Author:** Md Jubayer Islam.
**Affiliation:** Universiti Teknologi Malaysia (UTM), Malaysia. Software Engineering student (author-supplied). Department, corresponding-author email and any coauthors remain to be supplied.
**Target venue:** to be selected. IEEE numbered citations and section structure are used here; the final two-column layout must use the chosen venue’s official template.
# Abstract
Deploying language models under finite budgets requires decisions about model selection, output allowance, additional attempts, and verification. Prior research already addresses learned routing, cascading, joint model-and-sampling allocation, and sequential adaptation. We present ComputeFlow, a local inference orchestration system that combines observation-driven model and token decisions with per-action resource reservations, durable traces, and a separate final evaluator. Its current research controller uses conditional empirical quality estimates and a one-step objective that can subtract estimated reserved USD and reserved tokens; it does not solve a globally optimal planning problem. The implemented selective verifier checks JSON format rather than semantic correctness. We propose a paired evaluation protocol for testing lower provider-reported token use at non-inferior externally scored task success against a prespecified comparator; the free NVIDIA trial does not establish monetary savings. The protocol separates training, calibration, pilot, and test tasks, counts controller and retry overhead, and distinguishes known from unavailable usage. Offline fixtures exercise execution, analysis, and conservative claim rejection. A completed ten-task provider pilot and a two-task NVIDIA model-pool regression now provide descriptive task-success, token and latency observations. They are too small and were not preceded by a confirmatory freeze. A later 100-task response-panel attempt stopped after repeated provider response/transport errors and several unsettled admissions; it contributes no quality result. The manuscript therefore reports pilot values separately and retains **MAIN RESULTS REQUIRED**: a powered, independently reviewed, frozen held-out comparison with paired quality/resource effects and uncertainty.
**Index Terms—** Large language model routing, inference orchestration, adaptive computation, resource accounting, reproducible evaluation.
# I. INTRODUCTION
Heterogeneous language-model pools create a choice between answer quality and inference expenditure. FrugalGPT demonstrates learned economical cascades \[1\]; RouteLLM learns strong/weak selection from preference data \[2\]. AutoMix uses answer-dependent verification and a partially observable routing policy \[3\], while Cascade Routing unifies pre-generation routing and post-generation escalation \[4\]. These methods establish that neither model routing nor reacting to an intermediate answer is new.
BEST-Route jointly selects a model and sample count \[5\], and adaptive test-time computation allocates effort according to problem difficulty \[6\]. Consequently, selecting multiple compute dimensions is also established. The scientific question for ComputeFlow is narrower: does its particular combination of observation-driven model/token adaptation, explicit action reservations, and independently measured outcomes provide a useful trade-off after accounting for its overhead?
The implementation offers a runnable instrument for this question. It maintains a model registry, a profiler, a reservation ledger, a bounded controller, stored decision traces, and a research pipeline. A dashboard supports inspection but is not itself evidence of inference efficiency.
We distinguish three contributions: (1) an inspectable orchestration implementation and accounting contract; (2) an empirical conditional action policy with explicit uncertainty and independent final scoring; and (3) a reproducible comparison and claim-analysis workflow. **An empirical improvement and an algorithmic novelty claim are pending experiments and further closest-method review.** We do not claim universal superiority, guaranteed provider billing, semantic verification, or optimal control.
# II. RELATED WORK AND VERIFIED COMPARISONS
## A. Model Routing and Cascades
FrugalGPT learns a cascade under cost constraints \[1\]. Its relevant lesson is that a cheap first attempt can be useful when the acceptance score is reliable. RouteLLM instead makes a strong/weak choice using learned preference predictions \[2\]. A fair adaptation must count router or embedding overhead and measure actual recorded dollars; the fraction of strong-model calls alone is not monetary cost.
AutoMix combines few-shot self-verification with routing that accounts for noisy observations \[3\]. Its generate–verify–route sequence directly overlaps answer-dependent escalation. Cascade Routing analyzes routing and cascading in one framework and emphasizes quality estimators \[4\]. Its theoretical conclusions depend on its formulation and assumptions; they do not transfer automatically to ComputeFlow’s API reservations or empirical estimates.
BEST-Route chooses both model identity and the number of generated candidates \[5\]. Candidate selection and repeated input must be included in its cost. Snell et al. study difficulty-dependent allocation between revision and verifier-guided search \[6\]. Their compute comparisons do not imply proportional commercial API-price savings, and their verifier/revision components cannot be assumed present in a generic provider API.
## B. Resource, Length, Workload, and Sequential Decisions
FLARE predicts output length to estimate latency and cost and optimize heterogeneous routing \[7\]. R2-Router makes the output-length budget a decision variable \[8\]. Thus model-plus-token decisions require comparison with an explicit length-aware method rather than a model-only straw baseline.
MTRouter makes turn-level choices using interaction history \[9\]. Zhai et al. formulate allocation under an average compute budget through solve-then-learn policy construction \[10\]. WISERouter studies a workload budget using contextual bandit formulations \[11\], while AgentRouter describes tier selection inside multi-step agent trajectories \[12\]. These are related formulations with different decision units. A workload-average budget, a turn-level decision, and a per-request action cap are not interchangeable guarantees. Recent arXiv sources are cited as preprints; their reported results are not independently reproduced here.
LLMRouterBench evaluates routing methods under unified conditions and warns that sophisticated routers can fail to outperform simple alternatives \[13\]. LLMRouter provides modular routing infrastructure and a sequential formulation \[14\]. These sources motivate strong simple baselines and weaken any broad claim that routing infrastructure or sequential decision framing is new.
## C. Reasoning, Search, Tools, and Feedback
Chain-of-thought prompting changes generation behavior \[15\], self-consistency aggregates multiple reasoning samples \[16\], and Tree of Thoughts searches over intermediate candidates \[17\]. Each consumes additional inference resources. ReAct interleaves reasoning with external actions \[18\]; Toolformer studies learned tool use \[19\]. Self-Refine and Reflexion use feedback to revise outputs or later attempts \[20\], \[21\]. These works establish that verification, feedback, and tools are meaningful alternatives to a single completion. ComputeFlow currently exposes a bounded action framework; it has not been evaluated as a general search or tool-using agent.
## D. Verification and Measurement
GSM8K’s verifier work and process-supervision research distinguish answer selection from semantic correctness assessment \[22\], \[23\]. ComputeFlow’s JSON check is a syntactic signal. Passing it cannot establish that an extracted fact or mathematical answer is correct. Calibration research likewise shows why confidence must be measured rather than assumed \[24\].
HELM motivates multidimensional evaluation \[25\]. LLM-as-a-judge research identifies position, verbosity, and self-preference biases \[26\]; an optional judge therefore needs blinded presentation, order controls, and a human or independently scored validation subset.
MATH, MMLU, and TruthfulQA cover distinct skills \[27\]–\[29\]. HumanEval and MBPP require execution-based code scoring \[30\], \[31\], and EvalPlus demonstrates why weak test suites can overestimate correctness \[32\]. IFEval provides verifiable instruction constraints \[33\]. ROUGE and BERTScore can describe text overlap or semantic similarity but do not certify factual correctness \[34\], \[35\]. These are evaluation options, not implemented benchmark support: the present research scorer handles strict JSON extraction and final numeric math answers only.
Bootstrap resampling provides a foundation for empirical uncertainty estimation \[36\], but task dependence, tiny samples, and post-selection can invalidate naive intervals. SQuAD provides a possible passage-based extraction extension \[37\]; any JSON adaptation must preserve answer aliases and declare whether it reports official EM/F1 or a different metric.
## E. Published Numerical Evidence: Context Only
**TABLE I. Source-reported findings, not a common-harness ranking.** These numbers come from the cited authors’ experiments and retain their original comparator and conditions. They are not ComputeFlow measurements and must not be pooled or used to rank methods across papers.
<table fit-page-width="true" header-row="true">
<tr><td>Method</td><td>Source-reported result</td><td>Condition and comparison limit</td></tr>
<tr><td>FrugalGPT \[1\]</td><td>Up to 98% lower cost while matching the best individual model.</td><td>Maximum reported in the paper’s own cascade experiments; not a general expected saving.</td></tr>
<tr><td>RouteLLM \[2\]</td><td>More than 2× cost reduction in some cases without compromising response quality.</td><td>Its evaluated strong/weak pairs and benchmarks; router costs and new model pairs need remeasurement.</td></tr>
<tr><td>AutoMix \[3\]</td><td>Over 50% lower computational cost for comparable performance.</td><td>Its five-model/five-dataset study and self-verification setup; not the current local cascade.</td></tr>
<tr><td>BEST-Route \[5\]</td><td>Up to 60% lower cost with less than 1% performance drop.</td><td>Its model/sample-selection evaluation; the paper’s performance-drop statement is not our chosen quality margin.</td></tr>
<tr><td>Snell et al. \[6\]</td><td>More than 4× test-time compute efficiency versus best-of-N.</td><td>Compute scaling with specialized search/revision; not a claim about API invoices.</td></tr>
<tr><td>FLARE \[7\]</td><td>Up to 68% latency and 75% cost reduction with competitive accuracy.</td><td>Resource-aware serving experiments; maxima need not belong to one operating point.</td></tr>
<tr><td>R2-Router \[8\]</td><td>4–5× lower cost than compared routers.</td><td>Its evaluated model/length choices and R2-Bench conditions; output limits require explicit adaptation.</td></tr>
<tr><td>MTRouter \[9\]</td><td>58.7% lower cost on ScienceWorld and 43.4% on HLE relative to GPT-5.</td><td>Distinct multi-turn benchmarks; the paper reports different quality statements for them.</td></tr>
<tr><td>ComputeFlow</td><td>Ten-question free-provider pilot, reported separately.</td><td>Exploratory cells only; no matched router baseline, powered claim, or published-method comparison.</td></tr>
</table>
## F. Required Matched-Harness Comparison
**TABLE II. Method overlap and reproduction requirements.** The listed distinctions motivate experiments; they do not demonstrate novelty or superior performance.
<table fit-page-width="true" header-row="true">
<tr><td>Comparator</td><td>Relevant control</td><td>Required fair adaptation</td></tr>
<tr><td>RouteLLM</td><td>Learned model-only routing before generation.</td><td>Pin training/checkpoint, strong/weak pair, router threshold, embedding charges, and development split.</td></tr>
<tr><td>AutoMix</td><td>Answer-dependent verification and escalation.</td><td>Preserve verifier prompts and router; charge verification/meta-verification and all attempts.</td></tr>
<tr><td>Cascade Routing</td><td>Quality-estimated routing plus cascading.</td><td>Pin estimators, thresholds, model pool, assumptions, and adaptation of cost/cap semantics.</td></tr>
<tr><td>BEST-Route / R2-Router</td><td>Joint model/sample or model/length decisions.</td><td>Include a reproducible resource-aware comparator or justify exclusion before study freeze.</td></tr>
<tr><td>Model-only local policy</td><td>Internal control for the richer action set.</td><td>Same data, models, budgets, final scoring, and overhead accounting. Not a named published-method reproduction.</td></tr>
<tr><td>Research-full ComputeFlow</td><td>Conditional one-step model/token adaptation with reservations and local format verification.</td><td>Measure gain versus fixed policies and adapted published comparators, including controller overhead.</td></tr>
</table>
## G. Additional Budget and Drift Literature: October 2026 Refresh
RADAR routes among model–reasoning-budget configurations using item-response estimates and multi-objective scalarization \[38\]. Its methodology, Sections 3.1–3.3, directly overlaps configuration selection. ComputeFlow's output cap does not implement RADAR's separate thinking-token interruption; API output limits and reasoning budgets must not be treated as equivalent controls.
PILOT combines preference-prior embeddings, online bandit feedback, and a multi-choice-knapsack deployment policy \[39\]. Sections 2.1–2.2.3 define cumulative routing budgets; Section 3 distinguishes learning and deployment expense. ComputeFlow must separately account for collection and deployment costs rather than claim that budget-aware adaptation is new.
SeqRoute formulates session-budget routing as a finite-horizon MDP and uses offline conservative Q-learning with hindsight budget relabeling \[40\]. Sections 3–4 model future turns and remaining session resources. ComputeFlow's one-step, within-request controller does not estimate long-horizon session value. Its empirical comparison should retain the narrower request-level question.
Drift-Aware Sparse Routing uses rolling estimates, uncertainty-adjusted surplus, shadow prices, and a hard reservation meter under shared resource budgets \[41\]. Sections 3–5 distinguish prediction assumptions from admission control; Section 6 evaluates a controlled simulator. Uncertainty penalties and conservative admission therefore cannot establish novelty on their own. A model-service implementation must also distinguish a reservable envelope from unknown remote billing.
RADAR is now an ICLR 2026 conference paper [38]. A distinct ICML 2026 method, “What If We Allocate Test-Time Compute Adaptively?”, uses iterative planning, tool/strategy selection and process-reward-model guidance to choose among reasoning trajectories. It directly overlaps adaptive test-time compute and verification; its trajectory search and verifier workload differ from our model/output-allowance API actions. We do not reproduce it or compare its reported MATH/AIME/AMO results with our GSM8K pilot [42]. The token-budget-aware pool-routing preprint focuses on fleet capacity and GPU cost rather than per-request API task success, so its serving results are contextual and not directly comparable [43].
These sources are selectively checked additions, not an exhaustive literature survey. SeqRoute, Drift-Aware Sparse Routing and the pool-routing source are preprints; no reproduction or code-to-paper alignment is claimed. Our defensible current contribution is an inspectable implementation and evaluation instrument. Empirical value and any narrower algorithmic contribution remain open.

# III. PROBLEM FORMULATION
A request x is associated with a resource vector B comprising monetary cost, wall-clock deadline, total tokens, model calls, tool calls, and verification calls. At step t, state s includes observable task features, execution history, permitted signals, and remaining budget. Hidden final labels are not state features.
An action selects an eligible model and output allowance, invokes an allowed local check or supported tool, or stops. Before dispatch, the runtime reserves predicted resource use. Actual usage settles that reservation when available. Unknown usage remains unknown.
The implemented research policy ranks feasible actions using:
$$
\widehat{J}(a\mid s)=\widehat{q}_{L}(a\mid s)-\lambda_{c}\widehat{c}_{\mathrm{reserved}}(a\mid s)-\lambda_{t}\frac{R_{\mathrm{reserved}}(a\mid s)}{1000}.
$$
Here $R_{\mathrm{reserved}}=n_{\mathrm{input}}^{R}+n_{\mathrm{output}}^{R}$ is the locally reserved token envelope. For a live request the input reservation is $n_{\mathrm{input}}^{R}=3\lceil b_{\mathrm{UTF8}}/3\rceil+h$, with byte count $b_{\mathrm{UTF8}}$ and configured chat-template allowance $h$ (256 tokens in the NVIDIA study pool). The output reservation is the minimum of the action allowance and remaining model/context/request caps. This is a best-effort byte-envelope heuristic, not a provider tokenizer or certified universal upper bound. In the NVIDIA development protocol $\lambda_c=0$ because the advertised trial cash rate was locally set to zero, and $\lambda_t=0.1$; therefore that pilot cannot measure or establish dollar savings. This is a one-step rule, not a Bellman solution or optimality theorem. Deadline feasibility and call/token caps filter actions; latency is not directly optimized by the displayed quality–cost score. With uncertainty disabled, an ablation uses the point quality estimate.
Continuing after an intermediate response requires a feasible action with sufficient estimated benefit compared with stopping. The test workload evaluates whether this rule produces an advantageous observed trade-off. API costs, tokens, FLOPs, energy, and carbon are different quantities; we measure only those explicitly supported by the artifacts.
# IV. IMPLEMENTED SYSTEM
## A. Runtime and Persistence
The inspected Python/FastAPI runtime separates model descriptors, task profiles, planning, provider execution, resource ledgers, and persisted traces. The local Next.js dashboard exposes plans, provider configuration, and observations. The current local product uses SQLite; PostgreSQL support is a separate verification item.
Every dispatched model action must have a reservation. Durable admissions track studies and conservatively prevent blind redispatch after uncertain interruption. These safeguards constrain local behavior; current live adapters use best-effort accounting and cannot guarantee final provider invoices or cancellation of remote work.
## B. Conditional Quality Estimation
Training and calibration observations fit cells defined by task family, difficulty bucket, model identity, output allowance, and an observable prior-response signal. Only aggregate parameters enter the runtime. Insufficiently supported cells retain wide uncertainty; the protocol defines minimum independent cell support. The estimator uses smoothed probabilities and Wilson-style calibration bounds.
These cell estimates are not proof of conditional correctness for every request. Rare cells, calibration drift, or policy selection can weaken reliability. Pilot validation must check coverage and false acceptance before freeze.
The source computes the training prior as (training successes + 1)/(training tasks + 2), then the point estimate as (calibration successes + 2 × training prior)/(calibration tasks + 2). Wilson-style bounds use the calibration success count with z = 1.959963984540054. Cells below either minimum-support requirement receive bounds [0, 1]. The bound is not a simultaneous guarantee across selected cells and does not certify the smoothed point estimate's calibration.
For selection, the implemented score is $J(a)=q_L(a)-\lambda_c\widehat C_{
m reserve}(a)-\lambda_tR_{
m reserve}(a)/1000$, where $q_L$ is the supported cell's Wilson lower bound (or the smoothed point estimate with uncertainty disabled), $\widehat C_{
m reserve}$ is the model-price estimate, and $R_{
m reserve}$ is reserved input plus output tokens. The current comparison code uses $\lambda_t=0.1$, $\lambda_c=0$ in the NVIDIA development protocol. For continuation, it compares the candidate objective against the current response's **upper** quality estimate when uncertainty is enabled; disabling uncertainty uses point estimates for both. It proceeds only when this difference exceeds minimum_quality_gain. This asymmetric decision is a conservative heuristic, not an expected-value theorem. Invalid JSON or no answer uses a zero stopping reference. An identical model/output-allowance action is excluded from immediate repetition.
Transition cells pair same-task collection outcomes according to the previous action's observable signal. These outcomes are independently generated candidates, not demonstrations that forwarding an earlier answer improves the next answer. The present provider receives the original prompt; answer-refinement benefits must not be attributed to this implementation.

## C. Verification and Replanning
The implemented selective verifier checks local JSON validity. Its result may alter the action choice or stop decision. It does not validate extracted facts, execute generated code, or assess reasoning semantics. The controller can change model and token allowance in bounded attempts. Tool budgeting exists in the architecture, but general tool-allocation effectiveness is not established by the current research harness.
Replanning records its selected action and calibration identity. All profiler, planner, verification, retry, and failed-call overhead must remain in totals. The external scorer runs after execution and must not be used as an online escalation signal.
## D. Research Artifacts
The runner separates public tasks from private evaluator labels, pins checksums, prevents normalized exact duplicates, and stores protocol/model/source identities. The analysis exporter produces table.csv, comparisons.csv, report.json, PAPER_TABLES.md, and CLAIM_REPORT.md.
A checksum detects modification relative to a manifest; it does not independently authenticate the experiment. Fields declaring freeze, baseline review, verified prices, or power decisions are operator records. They require underlying dated evidence and independent review before a paper claim.
# V. EXPERIMENTAL PROTOCOL
## A. Primary Question and Scope
The primary question is whether research-full has lower recorded cost with non-inferior externally scored task success against a comparator named before test access. Quality–latency analysis is secondary until a latency-specific confirmatory rule is frozen. Generic superiority, semantic verification, and novelty do not follow from this primary test.
The first viable study should use tasks supported by validated scorers. Knowledge QA, code, summarization, instruction following, and tool studies are extensions requiring additional adapters; do not label them complete from architecture descriptions.
## B. Benchmark Preparation
CF-022/023 must pin dataset versions, licences, source hashes, transforms, label versions, and split identities. GSM8K \[22\] is a numeric-math candidate; its official repository publishes an MIT licence. SQuAD \[37\] is a candidate for a declared JSON extraction adaptation; its official site distributes data under CC BY-SA 4.0. Exact release files, attribution obligations, and transformations remain to be frozen. Neither candidate is a completed benchmark in this paper.
Create disjoint train, calibration, pilot, and test sets. Group related source passages/problems before splitting, record seed and hashes, and audit normalized duplicates, semantic near-duplicates, and known contamination risks. Repeated runs are not additional independent tasks. Preserve established source splits where possible; a locally held-out subset is not an official hidden leaderboard test.
Validate numeric normalization and JSON scoring against independently written golden cases. SQuAD needs alias-aware scoring and explicit EM/F1 handling if those official metrics are claimed. The internal JSON checker and final content scorer serve different purposes. Final labels must stay unavailable to routing, fitting, and dashboard tuning.
## C. Baseline Freeze
Retain fixed-small, fixed-medium, fixed-large, static routing, greedy escalation, and model-only local policies as engineering controls. Their current implementations are not RouteLLM, AutoMix, FrugalGPT, or Cascade Routing reproductions.
CF-003/024 must select and integrate at least one strong learned-routing method and a credible post-answer or resource-aware method, or record justified feasibility exclusions before test scores are viewed. Pin paper versions, code SHA, code and checkpoint/data licences, preprocessing, scorer, tuning allowance, prompts, and adaptation differences. Training/calibration budget and total experimental expenditure are reported separately from deployment cost.
## D. Models, Prices, and Spend
CF-004/026 must freeze concrete provider/model versions, context/output limits, official price pages and retrieval dates, billing categories, and availability. Tier labels are operator assignments until benchmarked; price does not establish capability. Include input, output, cache/reasoning where applicable, retries, verification, and controller calls.
The owner authorized an aggregate USD 2 paid-testing cap on 2026-10-13, with Groq and NVIDIA as free-service candidates. This is a development/pilot limit, not a frozen main-study design or assurance of adequate statistical power. Credentials are not configured locally and no live calls have been made. Track all collection, pilot, evaluation and retry spending against the shared cap, retain unknown usage, and distinguish free-tier cash charges from list-price/reference resource cost and quota limits. Operator-entered prices still require official dated evidence.
## E. Pilot and Study Freeze
Collect development observations without examining held-out test outcomes. Fit train/calibration only; use the pilot to assess calibration, feasible action cells, paired outcome variance, cost, failure rate, and runtime overhead.
CF-027/039 must justify the non-inferiority margin as an application-relevant tolerance, not a value chosen to force significance. Estimate the independent task count using pilot-based paired simulation or a suitable power calculation; increasing bootstrap repetitions is not increasing sample size. Freeze the sample-size rule, budget arms, primary comparator, systems, prompts, scorer, repeats, exclusions, multiplicity family, failure scoring, robustness plan, and source/configuration hashes. Archive a dated protocol independently. A free-text power_decision and frozen=true alone are not a power analysis or external preregistration.
## F. Main Studies and Accounting
CF-040 evaluates identical held-out tasks and per-request budget arms across systems with seeded, shuffled execution order. Use repeated timing blocks or appropriate controls for provider/network drift. Keep every failure, abstention, timeout, retry, and infeasible budget in the prespecified analysis.
Required ablations remove replanning, adaptive token allowance, selective verification, and uncertainty; the model-only policy is central. Compare always-verification with selective verification. A no-escalation or tool ablation is required only when the tested implementation includes that action and the corresponding contrast is valid.
Prespecify at least one availability or latency-shift robustness study, and a distribution/family test where feasible. Mark exploratory follow-ups explicitly. Report intervention mechanism, not only an attractive frontier.
# VI. CALCULATIONS AND CLAIM GATES
## A. Paired Estimands
For system A, task i, and repeat r, final score y is zero for failure or abstention and otherwise the validated external score. Average repeats within task before primary comparisons:
$$
\Delta_Q=\frac{1}{N}\sum_{i=1}^{N}\left(\overline{y}_{i,A}-\overline{y}_{i,B}\right),\qquad
\Delta_C=\frac{1}{N}\sum_{i=1}^{N}\left(\overline{c}_{i,A}-\overline{c}_{i,B}\right).
$$
Recorded dollars equal cost_micro_usd divided by 1,000,000. Unknown costs are unavailable, not zero. Overall success, completion coverage, and conditional success are distinct. Descriptive saving is 100 times the difference between comparator and treatment mean costs divided by comparator mean cost; it is undefined at zero or unavailable comparator cost. The current exporter does not provide a ratio confidence interval.
## B. Confidence Intervals and Decision
The implementation resamples independent task clusters with repeats retained together. For K budget arms, its primary quality and cost intervals use alpha = 0.05/(2K), a conservative Bonferroni allocation across the two metrics and budget arms. Other contrasts and subgroup intervals are exploratory. If more comparators or outcomes become confirmatory, update this family before freeze.
For a prespecified tolerance δ, support requires the quality interval lower bound to be at least −δ and the cost interval upper bound to be below zero, with all evidence gates satisfied. If quality is demonstrably below tolerance or cost is demonstrably not lower, the combined claim is unsupported. Overlapping thresholds, inadequate evidence, or unavailable cost yield inconclusive.
This is a **non-inferiority** quality criterion, not two-sided equivalence, despite the legacy field name quality_equivalence_margin. Nominal bootstrap levels do not guarantee finite-sample coverage; tiny or degenerate samples need pilot-driven adequacy checks and suitable sensitivity analysis.
## C. Evidence Gates
The present analysis checks synthetic labels, complete task/system/repeat/budget grids, the declared freeze/margin/power decision, baseline-review records, declared model snapshots, unknown costs, reported violations, supported quality plans, and minimum paired-task count. It rejects duplicate or out-of-protocol observations.
CF-053 remains open for an independent review of those attestations, input-score schema/ranges, manifest identities, dataset/label provenance, scorer correctness, provider evidence, and bootstrap operating characteristics. The analyzer does not independently certify the truth of all operator fields. A test that enters the supported branch does not constitute a supported scientific result.
# VII. CURRENT EVIDENCE AND PENDING MAIN RESULTS
## A. Engineering Verification and Artifact Status
On 2026-10-13, the inspected working tree passed **183 backend tests**, with one existing Starlette/httpx deprecation warning. The test command used the existing locked environment and a temporary pytest cache. This is engineering verification, not a statistical sample or proof of comparative model quality.
The saved demonstration has 42 collection observations and 78 synthetic evaluation observations: three fixture tasks × thirteen systems × two budget arms, with one evaluation repeat. The complete evaluation grid is retained. Two fresh current-version analysis runs produce identical bytes for all five exports: aggregate table, paired comparisons, report, paper tables, and claim report. Success, coverage, mean cost, median/P95 latency, and mean controller time agree with the historical aggregate rows. Historical v1 exports differ in schema and diagnostics from current v2; the original artifacts remain preserved.
Both budget claims remain **inconclusive**. Synthetic prices and outcomes cannot support real-model cost or quality claims. A retained review receipt also records a runner.py source-hash mismatch between the declared historical run and retained archive/current source. Reanalysis verifies calculation consistency; it does not authenticate original execution provenance or resolve that discrepancy.
Prepared GSM8K pools contain 5,224 training, 1,493 calibration, 756 pilot, and 1,319 reserved official public-test tasks under the documented grouping rule. These are preparation counts, not experiment outcomes or approved sample sizes. Existing scorer receipts record zero disagreements on 34 synthetic golden cases and 8,792 source labels against a separate reference implementation by the same assistant. Independent semantic-overlap, licence and scorer review remains pending.
## B. Held-Out Result Table
**TABLE III. Required main-study comparison; all values pending real evaluation.**
<table fit-page-width="true" header-row="true">
<tr><td>System</td><td>N independent tasks / budget</td><td>Success / coverage</td><td>Mean provider-reported tokens</td><td>Median / P95 latency</td><td>Controller overhead / unknown usage / violations</td></tr>
<tr><td>Fixed small / medium / large</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td></tr>
<tr><td>Static router / local cascade</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td></tr>
<tr><td>Pinned published-method adaptations</td><td>BASELINE INTEGRATION REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td></tr>
<tr><td>Model-only / research ablations</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td></tr>
<tr><td>Research-full ComputeFlow</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td><td>RESULTS REQUIRED</td></tr>
</table>
For every prespecified budget, report paired quality and cost effects with their confidence levels, margin, barriers, and claim status. Generate quality–cost and quality–latency figures, allocation and replan summaries, calibration plots, and an error taxonomy from the same saved artifacts. Point-estimate nondominance is descriptive; it is not statistical Pareto dominance.

## C. Live Development Pilots and Collection Interruption
**TABLE IV. NVIDIA-hosted and free-provider development pilot (descriptive only).** Each row evaluates the same 10 distinct pilot questions at one output allowance; task outcomes across rows are paired. The GPT-OSS model was served by the Groq connection in this run. “Complete” is the controller terminal status; success is the independent numeric GSM8K-style exact match. Price estimates use the configured local snapshot and are not verified provider bills.
<table fit-page-width="true" header-row="true">
<tr><td>Hosted model / provider</td><td>Output cap</td><td>Correct / 10</td><td>Completed / 10</td><td>Mean total tokens</td><td>Median / P95 ms</td><td>Reservation violations</td><td>Recorded price estimate</td></tr>
<tr><td>GPT-OSS-20B / Groq</td><td>512</td><td>9</td><td>9</td><td>403.8</td><td>782 / 1,032</td><td>1</td><td>$0.000902</td></tr>
<tr><td>GPT-OSS-20B / Groq</td><td>2,048</td><td>9</td><td>9</td><td>544.2</td><td>718 / 1,980</td><td>1</td><td>$0.001323</td></tr>
<tr><td>Nemotron 3.5 Lightning / NVIDIA</td><td>512</td><td>0</td><td>0</td><td>602.6</td><td>5,327 / 11,315</td><td>1</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3.5 Lightning / NVIDIA</td><td>2,048</td><td>8</td><td>8</td><td>1,085.5</td><td>6,643 / 18,648</td><td>0</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3 Super / NVIDIA</td><td>512</td><td>9</td><td>9</td><td>367.5</td><td>2,824 / 5,654</td><td>0</td><td>$0.000000*</td></tr>
<tr><td>Nemotron 3 Super / NVIDIA</td><td>2,048</td><td>10</td><td>10</td><td>403.6</td><td>2,455 / 12,136</td><td>0</td><td>$0.000000*</td></tr>
</table>
*Zero is the locally entered free-trial cash price, not a verified invoice, unlimited quota, or zero compute cost. This small, single-repeat pilot has no multiplicity-adjusted inferential comparison. The 512-token Lightning arm returned no correct final answers, and its terminal diagnostics include nine unsupported-response stops plus one reservation violation. Longer allowance increased this model's task success in this pilot, but the table cannot establish a causal or general allowance effect. The GPT-OSS/Groq rows are not OpenAI API calls.

The post-fix NVIDIA-only regression evaluated two previously sampled pilot tasks across three NVIDIA-hosted model configurations and two allowances (12/12 settled rows, zero reported reservation violations, known usage on all rows). Exact-match counts were GPT-OSS 2/2 at both allowances, Nemotron 3 Super 2/2 at both, and Nemotron 3.5 Lightning 1/2 at 512 and 1/2 at 2,048. These six paired cells on two tasks are a smoke/regression check, not a model ranking.

The subsequent 100-task response-panel collection was interrupted after 83 settled rows returned `provider_response_or_transport_error`, six requests were cancelled with unknown usage, and three durable admissions had no settled result. All 89 returned rows had unknown usage. No successful-response panel, accuracy estimate, fit, policy selection or evaluation was produced. The nine cancelled/unsettled admissions remain preserved in the interrupted run record; no automatic resume is allowed. The interruption is evidence about the current adapter/service path and must be resolved before another panel attempt; these rows are excluded from the table above.

## D. NVIDIA endpoint diagnosis and proposed confirmatory design

The earlier panel's 83 generic `provider_response_or_transport_error` rows cannot be retrospectively attributed to a particular HTTP status: the old adapter trace did not preserve enough diagnostic detail. The 2026-10-14 checks used the saved NVIDIA connection, a single worker, one short arithmetic prompt per request and no retries. No key, response text or private benchmark label was written to the receipts.

**TABLE V. Low-volume endpoint diagnostic; not benchmark evidence.**

| NVIDIA model | Output cap | HTTP / finish | Usage (input / output / total) | Time | Interpretation |
|---|---:|---|---:|---:|---|
| GPT-OSS-20B | 64 | Read timeout | Unknown | 60,195 ms | Exclude from proposed pool pending a separate stability check; one timeout does not establish persistent failure. |
| Nemotron 3.5 Lightning | 64 | 200 / length; no final text | 32 / 64 / 96 | 15,324 ms | Reasoning exhausted the cap before final content. The first diagnostic harness also misclassified null final content as a local parse error; its corrected form is retained. |
| Nemotron 3.5 Lightning | 512 | 200 / stop; answer matched | 32 / 108 / 140 | 34,789 ms | Successful endpoint/usage smoke only; latency is from one arithmetic request. |
| Nemotron 3 Super | 64 | 200 / stop; answer matched | 32 / 33 / 65 | 892 ms | Successful endpoint/usage smoke only; latency is from one arithmetic request. |

The test supports a limited operational decision: the next NVIDIA-only design excludes GPT-OSS and uses Lightning and Super, with an output allowance large enough to avoid the observed 64-token reasoning truncation. It does **not** prove the earlier panel failed for the same reason or establish accuracy, model ranking, reliability under load, or price. NVIDIA describes hosted free APIs as development services and warns that traffic may be throttled; the proposed collection therefore uses one worker, no automatic retries, recorded HTTP status/request metadata, and a stop-on-rate-limit/unknown-usage rule ([API Catalog](https://build.nvidia.com/models), [API quickstart](https://docs.api.nvidia.com/nim/docs/api-quickstart)).

**Proposed review design, not frozen.** Use the 1,319-task official GSM8K test split only after independent dataset/license and scorer review. The proposed primary question is whether ComputeFlow's adaptive policy is non-inferior in exact-match task success to a fixed Nemotron Super reference within a reviewer-approved margin, while using fewer provider-reported tokens per task. Failed requests score as task failures for quality; unknown usage is reported and blocks a token-efficiency conclusion. Cash-cost savings are not claimed for a free-trial endpoint. Pair systems on the same tasks, randomize run order, pin model IDs/settings, avoid caching and blind the scorer. Include fixed Lightning and Super, model-only and static-cascade baselines; at most one comparison is primary, with remaining comparisons clearly secondary or multiplicity-adjusted. Published-method superiority requires a pinned, fairly adapted implementation and independent review; source-paper numbers alone are not matched baselines.

The ten-task pilot's two discordant Super-versus-Lightning outcomes at the 2,048 cap are too unstable for a power decision. Estimate paired discordance and resource variability on a new, disjoint development set, then have the independent reviewer approve the margin and sample-size analysis before test access. Evaluate every eligible official test task if feasible; if the approved power target cannot be met with the available 1,319 items, add a separately licensed benchmark before unblinding or report the primary result as inconclusive. Define all missing-usage, retry, timeout, truncation, interval and stopping rules in the freeze receipt. The existing 100-task panel is not resumed or pooled.

**Diagnostic limitation.** One arithmetic request per model is an operational smoke test; no task-performance population or comparative effect is inferred.

## E. Figures and Their Evidence Scope
**Figure 1. Implemented controller.** Public input is profiled; a feasible model/output action is chosen, reserved and executed; observable finish/format signals update the next decision. Private final labels enter only post-execution scoring. The source is controller.py and research/quality.py, inspected 2026-10-13.

![Figure 1](figures/01-controller.png)

**Figure 2. Fitting and evaluation boundary.** The prepared numeric dataset pools separate training, calibration, pilot and reserved official test. Pool counts are not a power calculation. Policy fitting excludes pilot and test outcomes.

![Figure 2](figures/02-data-boundary.png)

**Figure 3. Synthetic engineering comparison.** Plot the saved scheduled success against mean mock micro-USD for selected fixed policies, model-only and research-full in each arm. Each point has only three independent fixture tasks; identical points overlap. No population confidence, provider-price realism, or scientific dominance is inferred. Source: the reanalyzed table.csv and report.json with recorded hashes.

![Figure 3](figures/03-synthetic-comparison.png)

**Figure 4. Paired claim rule.** A schematic shows quality non-inferiority, lower cost and evidence gates. It contains no real effect sizes. Unknown costs, incomplete grids and unauthenticated provenance prevent support.

![Figure 4](figures/04-claim-gate.png)

**Figure 5. Development pilot exact-match success.** Points show the six provider/model and output-cap cells; bars are ordinary 95% Wilson intervals over the same ten paired tasks. The interval widths and small sample preclude a stable ranking.

![Figure 5](figures/05-live-pilot-1.png)

**Figure 6. Pilot success against mean recorded tokens.** Latency labels give the cell median. Model/provider configuration and output allowance co-vary; this is a descriptive operating-point plot, not causal evidence or a dollar frontier.

![Figure 6](figures/06-live-pilot-2.png)

**Figure 7. NVIDIA-only post-fix regression.** Correct answers per configuration over two pilot tasks. This checks post-fix execution and usage parsing only.

![Figure 7](figures/07-live-pilot-3.png)

Figures 3–4 retain the earlier synthetic engineering comparison and claim-gate schematic. Figures 5–7 below show the actual development pilot and two-question regression. Figure 5 includes 95% Wilson intervals as descriptive precision only (n=10 per action); Figure 7 is a two-task smoke check with no ranking inference. None is a matched router baseline or a main-study result. A task-clustered policy comparison, calibration plots, and confirmatory ablations remain pending.

# VIII. DISCUSSION, LIMITATIONS, AND ETHICS
A richer controller can spend more on deciding than it saves on generation. Any reported advantage must include profiling, verification, retries, and planning overhead. Ablations may identify a simpler policy; a negative or inconclusive result is a legitimate outcome.
The present system uses a lightweight empirical estimator, bounded attempts, and local format verification. General tool orchestration, semantic reasoning verification, code evaluation, and broad-domain performance are not demonstrated. Training-set contamination, passage overlap, rare-cell calibration, and distribution shift require explicit audits. Commercial models can change despite fixed aliases, and latency varies with network and provider load.
Known price-based estimates and provider-reported usage are not audited invoices. Unknown usage blocks cost support. Per-request reservation admission and a conservative study ledger do not guarantee exact bills or external cancellation. Cost reduction does not prove energy or carbon reduction.
Datasets and derived artifacts require their own permissions, separately from software licences. Protect private evaluator labels, API keys, and user prompts; publish only permitted artifacts. Do not use test outcomes for routing thresholds, policy selection, or retrospective margin choice. Author contributions and affiliations must be factual.
# IX. CONCLUSION
ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and an independent evaluator. The ten-task development pilot, two-task regression, and four one-off NVIDIA endpoint diagnostics establish only limited software/service behavior. The larger panel interruption leaves the learned-policy comparison untested. No empirical superiority, matched-quality savings, calibration or causal benefit from escalation is established. This revision is organized for an independent methods and evidence review, not journal submission. A submission-ready empirical conclusion requires a reviewed scorer and dataset, reviewer-approved margin and power plan, a frozen held-out study, credible matched baselines, and reproducible results from complete run artifacts.
# ACKNOWLEDGMENT
To be completed with factual funding, contributor, and tooling disclosures required by the selected venue.
# REFERENCES
\[1\] L. Chen, M. Zaharia, and J. Zou, “FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance,” arXiv preprint arXiv:2305.05176, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2305.05176).

\[2\] I. Ong et al., “RouteLLM: Learning to Route LLMs with Preference Data,” arXiv preprint arXiv:2406.18665, ver. 4, 2025. [Online]. Available: [Source](https://arxiv.org/abs/2406.18665v4).

\[3\] P. Aggarwal et al., “AutoMix: Automatically Mixing Language Models,” arXiv preprint arXiv:2310.12963, ver. 5, 2025. [Online]. Available: [Source](https://arxiv.org/abs/2310.12963v5).

\[4\] J. Dekoninck, M. Baader, and M. Vechev, “A Unified Approach to Routing and Cascading for LLMs,” arXiv preprint arXiv:2410.10347, ver. 3, 2025. [Online]. Available: [Source](https://arxiv.org/abs/2410.10347v3).

\[5\] D. Ding et al., “BEST-Route: Adaptive LLM Routing with Test-Time Optimal Compute,” in Proc. 42nd Int. Conf. Mach. Learn., PMLR, vol. 267, 2025, pp. 13870–13884. [Online]. Available: [Source](https://proceedings.mlr.press/v267/ding25d.html).

\[6\] C. Snell, J. Lee, K. Xu, and A. Kumar, “Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters,” arXiv preprint arXiv:2408.03314, 2024. [Online]. Available: [Source](https://arxiv.org/abs/2408.03314).

\[7\] Y. Fu, H. Zhong, D. Huang, and Y. Lu, “FLARE: Fine-Grained Length-Aware Routing for Resource-Efficient Heterogeneous LLM Serving,” in Proc. 64th Annu. Meeting Assoc. Comput. Linguistics, vol. 1, 2026, pp. 22249–22266, doi: 10.18653/v1/2026.acl-long.1018. [Online]. Available: [Source](https://aclanthology.org/2026.acl-long.1018/).

\[8\] J. Xue, Q. Lou, J. Xing, and H. Huang, “R2-Router: A New Paradigm for LLM Routing with Reasoning,” in Proc. 43rd Int. Conf. Mach. Learn., PMLR, vol. 306, 2026, pp. 143255–143268. [Online]. Available: [Source](https://proceedings.mlr.press/v306/xue26h.html).

\[9\] Y. Zhang et al., “MTRouter: Cost-Aware Multi-Turn LLM Routing with History–Model Joint Embeddings,” in Proc. 64th Annu. Meeting Assoc. Comput. Linguistics, vol. 1, 2026, pp. 44206–44226, doi: 10.18653/v1/2026.acl-long.2045. [Online]. Available: [Source](https://aclanthology.org/2026.acl-long.2045/).

\[10\] Z. Zhai, B. Li, B. Xiao, M. Li, and X. Wang, “Adaptive Test-Time Compute Allocation for Reasoning LLMs via Constrained Policy Optimization,” arXiv preprint arXiv:2604.14853, 2026. [Online]. Available: [Source](https://arxiv.org/abs/2604.14853).

\[11\] Y. Li, Z. Gao, and L. V. S. Lakshmanan, “WISERouter: LLM Routing with Workload Budget Constraint,” arXiv preprint arXiv:2607.23765, 2026. [Online]. Available: [Source](https://arxiv.org/abs/2607.23765).

\[12\] R. K. Paul and S. Nandy, “AgentRouter: Heterogeneous Model Routing for Cost-Optimal Multi-Step Agentic Workflows,” arXiv preprint arXiv:2609.22951, 2026. [Online]. Available: [Source](https://arxiv.org/abs/2609.22951).

\[13\] H. Li et al., “LLMRouterBench: A Massive Benchmark and Unified Framework for LLM Routing,” in Findings Assoc. Comput. Linguistics: ACL 2026, 2026, pp. 37733–37754, doi: 10.18653/v1/2026.findings-acl.1881. [Online]. Available: [Source](https://aclanthology.org/2026.findings-acl.1881/).

\[14\] T. Feng et al., “LLMRouter: Unified Infrastructure for Developing, Evaluating, and Deploying LLM Routers,” arXiv preprint arXiv:2608.06867, 2026. [Online]. Available: [Source](https://arxiv.org/abs/2608.06867).

\[15\] J. Wei et al., “Chain-of-Thought Prompting Elicits Reasoning in Large Language Models,” arXiv preprint arXiv:2201.11903, ver. 6, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2201.11903v6).

\[16\] X. Wang et al., “Self-Consistency Improves Chain of Thought Reasoning in Language Models,” arXiv preprint arXiv:2203.11171, ver. 4, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2203.11171v4).

\[17\] S. Yao et al., “Tree of Thoughts: Deliberate Problem Solving with Large Language Models,” arXiv preprint arXiv:2305.10601, ver. 2, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2305.10601v2).

\[18\] S. Yao et al., “ReAct: Synergizing Reasoning and Acting in Language Models,” arXiv preprint arXiv:2210.03629, ver. 3, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2210.03629v3).

\[19\] T. Schick et al., “Toolformer: Language Models Can Teach Themselves to Use Tools,” arXiv preprint arXiv:2302.04761, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2302.04761).

\[20\] A. Madaan et al., “Self-Refine: Iterative Refinement with Self-Feedback,” arXiv preprint arXiv:2303.17651, ver. 2, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2303.17651v2).

\[21\] N. Shinn, F. Cassano, E. Berman, A. Gopinath, K. Narasimhan, and S. Yao, “Reflexion: Language Agents with Verbal Reinforcement Learning,” arXiv preprint arXiv:2303.11366, ver. 4, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2303.11366v4).

\[22\] K. Cobbe et al., “Training Verifiers to Solve Math Word Problems,” arXiv preprint arXiv:2110.14168, ver. 2, 2021. [Online]. Available: [Source](https://arxiv.org/abs/2110.14168v2).

\[23\] H. Lightman et al., “Let's Verify Step by Step,” arXiv preprint arXiv:2305.20050, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2305.20050).

\[24\] C. Guo, G. Pleiss, Y. Sun, and K. Q. Weinberger, “On Calibration of Modern Neural Networks,” in Proc. 34th Int. Conf. Mach. Learn., PMLR, vol. 70, 2017, pp. 1321–1330. [Online]. Available: [Source](https://proceedings.mlr.press/v70/guo17a.html).

\[25\] P. Liang et al., “Holistic Evaluation of Language Models,” arXiv preprint arXiv:2211.09110, ver. 2, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2211.09110v2).

\[26\] L. Zheng et al., “Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena,” arXiv preprint arXiv:2306.05685, ver. 4, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2306.05685v4).

\[27\] D. Hendrycks et al., “Measuring Mathematical Problem Solving With the MATH Dataset,” arXiv preprint arXiv:2103.03874, ver. 2, 2021. [Online]. Available: [Source](https://arxiv.org/abs/2103.03874v2).

\[28\] D. Hendrycks et al., “Measuring Massive Multitask Language Understanding,” arXiv preprint arXiv:2009.03300, ver. 3, 2021. [Online]. Available: [Source](https://arxiv.org/abs/2009.03300v3).

\[29\] S. Lin, J. Hilton, and O. Evans, “TruthfulQA: Measuring How Models Mimic Human Falsehoods,” arXiv preprint arXiv:2109.07958, ver. 2, 2022. [Online]. Available: [Source](https://arxiv.org/abs/2109.07958v2).

\[30\] M. Chen et al., “Evaluating Large Language Models Trained on Code,” arXiv preprint arXiv:2107.03374, ver. 2, 2021. [Online]. Available: [Source](https://arxiv.org/abs/2107.03374v2).

\[31\] J. Austin et al., “Program Synthesis with Large Language Models,” arXiv preprint arXiv:2108.07732, 2021. [Online]. Available: [Source](https://arxiv.org/abs/2108.07732).

\[32\] J. Liu, C. S. Xia, Y. Wang, and L. Zhang, “Is Your Code Generated by ChatGPT Really Correct? Rigorous Evaluation of Large Language Models for Code Generation,” arXiv preprint arXiv:2305.01210, ver. 3, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2305.01210v3).

\[33\] J. Zhou et al., “Instruction-Following Evaluation for Large Language Models,” arXiv preprint arXiv:2311.07911, 2023. [Online]. Available: [Source](https://arxiv.org/abs/2311.07911).

\[34\] C.-Y. Lin, “ROUGE: A Package for Automatic Evaluation of Summaries,” in Text Summarization Branches Out, 2004, pp. 74–81. [Online]. Available: [Source](https://aclanthology.org/W04-1013/).

\[35\] T. Zhang, V. Kishore, F. Wu, K. Q. Weinberger, and Y. Artzi, “BERTScore: Evaluating Text Generation with BERT,” arXiv preprint arXiv:1904.09675, ver. 3, 2020. [Online]. Available: [Source](https://arxiv.org/abs/1904.09675v3).

\[36\] B. Efron, “Bootstrap Methods: Another Look at the Jackknife,” Ann. Statist., vol. 7, no. 1, pp. 1–26, 1979, doi: 10.1214/aos/1176344552. [Online]. Available: [Source](https://doi.org/10.1214/aos/1176344552).

\[37\] P. Rajpurkar, J. Zhang, K. Lopyrev, and P. Liang, “SQuAD: 100,000+ Questions for Machine Comprehension of Text,” arXiv preprint arXiv:1606.05250, ver. 3, 2016. [Online]. Available: [Source](https://arxiv.org/abs/1606.05250v3).

\[38\] N. Fernandez, B. Kveton, R. A. Rossi, A. S. Lan, and Z. Wang, “RADAR: Reasoning-Ability and Difficulty-Aware Routing for Reasoning LLMs,” in Proc. Int. Conf. Learn. Representations, 2026. [Online]. Available: [Official proceedings](https://proceedings.iclr.cc/paper_files/paper/2026/hash/b1f7288854d3bd476c17725c2d85967f-Abstract-Conference.html).

\[39\] P. Panda, R. Magazine, C. Devaguptapu, S. Takemori, and V. Sharma, “Adaptive LLM Routing under Budget Constraints,” in Findings of the Association for Computational Linguistics: EMNLP 2025, pp. 23934–23949, doi: 10.18653/v1/2025.findings-emnlp.1301. [Online]. Available: [Official paper](https://aclanthology.org/2025.findings-emnlp.1301/).

\[40\] Z. Xu, S. Zheng, and W. Wang, “SeqRoute: Global Budget-Aware Sequential LLM Routing via Offline Reinforcement Learning,” arXiv:2605.25424v1, May 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2605.25424v1).

\[41\] C. H. Lee and P. Wong, “Drift-Aware LLM Routing with Sparse Contexts and Shared Budgets,” arXiv:2609.00662v1, September 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2609.00662v1).

\[42\] A. Bilal, M. A. Mohsin, M. Umer, A. Subhan, H. Rizwan, A. Mohsin, and D. F. Hougen, “What If We Allocate Test-Time Compute Adaptively?,” in *Proceedings of the 43rd International Conference on Machine Learning*, Proc. Mach. Learn. Res., vol. 306, 2026. [Online]. Available: [Official authors’ repository and paper citation](https://github.com/AhsanBilal7/adaptive-test-time-compute).

\[43\] H. Chen, X. Liu, J. Jiang, B. He, and X. Liu, “Token-Budget-Aware Pool Routing for Cost-Efficient LLM Inference,” arXiv:2604.09613v1, March 2026. [Online]. Available: [Versioned paper](https://arxiv.org/abs/2604.09613v1).

# AUTHOR WORKSPACE — COMPLETION CHECKLIST
The execution checklist is maintained in the linked Notion research record. This workspace note and the draft-status callout must remain for internal review and be removed only after all evidence gates are closed.

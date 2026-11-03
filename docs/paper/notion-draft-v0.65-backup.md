<callout icon="🧪" color="yellow_bg">
	**Draft status:** approximately 65% manuscript-ready as of October 5, 2026.
	**Integrity rule:** no experimental numbers are invented. Every section requiring our actual runs is marked **RESULTS REQUIRED**.
</callout>
## Working title
**ComputeFlow: Dynamic Multi-Dimensional Compute Orchestration for Cost- and Latency-Aware LLM Inference**
**Authors:** \[Add authors and affiliations\]
**Target venue:** \[Choose after main experiments\]
# Abstract
Large language model deployment increasingly involves heterogeneous model pools with substantial differences in capability, monetary cost, latency, output length, and tool support. Existing LLM routing methods primarily decide which model should answer a query, while recent work extends routing to resource awareness, output-length budgets, repeated sampling, multi-turn routing, or adaptive test-time compute. These approaches establish that inference resources should not be allocated uniformly, but they generally optimize a restricted action space. We introduce **ComputeFlow**, a runtime compute orchestration framework that treats LLM inference as a sequential, multi-dimensional resource allocation problem. Given a task and a budget vector over monetary cost, latency, tokens, model calls, tool calls, and verification calls, ComputeFlow constructs an execution plan, evaluates intermediate utility, and dynamically replans by changing model tier, token allocation, verification, or tool usage. The framework explicitly separates task profiling, budget enforcement, planning, execution, utility estimation, and replanning, enabling controlled ablations and reproducible decision traces. We propose an evaluation protocol comparing ComputeFlow against fixed-model inference, static routing, and greedy cascades across matched task and budget conditions. Our primary hypothesis is that joint runtime orchestration can improve the quality-cost and quality-latency frontier relative to model-selection-only strategies. **\[RESULTS REQUIRED: add final quantitative findings.\]**
# 1. Introduction
The rapid expansion of the LLM ecosystem has created a deployment problem that is fundamentally different from choosing a single best model. Model providers expose systems with heterogeneous reasoning capability, context limits, output behavior, latency, pricing, and tool support. Sending every request to the strongest available model is economically inefficient, while sending every request to a small model sacrifices quality on difficult tasks. This tension has motivated a growing body of work on LLM routing.
RouteLLM demonstrated learned strong/weak routing using preference data. More recent work widens the routing decision: BEST-Route jointly considers model choice and repeated sampling; FLARE incorporates fine-grained cost and latency awareness; R2-Router jointly chooses model and output-length budget; and MTRouter studies sequential model routing under fixed cost constraints. Adaptive test-time compute work separately asks which inputs deserve additional inference compute under a finite budget.
These results suggest a broader interpretation: the model is only one resource decision. A runtime may also decide how many tokens to allocate, whether to invoke a verifier, whether a tool call is worthwhile, whether a lower-cost answer is already sufficient, or whether an initial plan should be revised after an intermediate result.
We introduce **ComputeFlow**, a dynamic compute orchestration runtime. ComputeFlow receives a resource budget, profiles a task, constructs an initial plan, executes it, estimates intermediate utility, and either stops or replans. A replan can alter model tier, token allocation, verification, or tool usage while respecting remaining budget.
The central distinction is therefore:
> A router maps a request to a model/configuration. **ComputeFlow maps a request plus evolving execution state to a resource plan that can change during execution.**
### Contributions
1. **Multi-dimensional formulation:** LLM inference as constrained sequential allocation over model choice, token allocation, model/tool/verification calls, monetary cost, and latency.
2. **Dynamic execution architecture:** profiler, budget engine, planner, executor, utility estimator, and runtime replanner.
3. **Research-grade observability:** traces capturing planning/replanning decisions, utility estimates, actual resource use, and remaining budget.
4. **Evaluation protocol:** matched-budget baselines and ablations isolating profiling, escalation, token allocation, verification, and replanning.
5. **\[RESULTS REQUIRED\] Empirical contribution:** insert final effect sizes and confidence intervals after main runs.
# 2. Related Work
## 2.1 Learned LLM Routing
RouteLLM (Ong et al., 2024) learns routers using preference data to choose between stronger and weaker LLMs, establishing that substantial savings may be possible without always invoking the strongest model.
LLMRouterBench (Li et al., 2026) provides a unified benchmark with more than 400K instances, 21 datasets, and 33 models. Its unified re-evaluation finds that many routing methods are similar under common conditions and that some sophisticated/commercial routers do not reliably beat a simple baseline. This motivates strong simple baselines in our evaluation.
## 2.2 Resource-Aware Routing
FLARE (Fu et al., 2026) estimates per-query length, latency, and cost and formulates resource-aware routing as multi-objective optimization. ComputeFlow shares the resource-aware motivation, but expands the controllable action space and permits state-dependent replanning.
R2-Router (Xue et al., 2026) jointly selects model and output-length budget. Its key observation—that model identity and allowed output budget interact—is foundational to our multi-dimensional view. ComputeFlow treats output budget as one resource among several.
## 2.3 Test-Time Compute
BEST-Route (Ding et al., 2025) chooses a model and number of samples based on query difficulty and a target quality threshold, showing that repeated cheap sampling can sometimes dominate a single expensive response.
Zhai et al. (2026) formulate adaptive test-time compute allocation as constrained optimization and learn which inputs deserve additional compute. ComputeFlow shares the goal of non-uniform inference allocation but focuses on a heterogeneous online action space and replanning.
## 2.4 Multi-Turn Routing
MTRouter (Zhang et al., 2026) chooses models at each turn under a fixed cost budget using history-model representations. ComputeFlow is also sequential, but may modify multiple resource dimensions within a request/task trajectory rather than only model identity at each conversational turn.
## 2.5 Positioning
<table fit-page-width="true" header-row="true">
<tr>
<td>System</td>
<td>Model</td>
<td>Tokens/length</td>
<td>Sampling</td>
<td>Cost/latency</td>
<td>Sequential</td>
<td>Verify/tools</td>
<td>Cross-dimension replan</td>
</tr>
<tr>
<td>RouteLLM</td>
<td>✓</td>
<td>—</td>
<td>—</td>
<td>cost</td>
<td>—</td>
<td>—</td>
<td>—</td>
</tr>
<tr>
<td>BEST-Route</td>
<td>✓</td>
<td>indirect</td>
<td>✓</td>
<td>cost</td>
<td>limited</td>
<td>—</td>
<td>limited</td>
</tr>
<tr>
<td>FLARE</td>
<td>✓</td>
<td>predicted</td>
<td>—</td>
<td>✓</td>
<td>limited</td>
<td>—</td>
<td>limited</td>
</tr>
<tr>
<td>R2-Router</td>
<td>✓</td>
<td>✓</td>
<td>—</td>
<td>cost</td>
<td>limited</td>
<td>—</td>
<td>limited</td>
</tr>
<tr>
<td>MTRouter</td>
<td>✓</td>
<td>—</td>
<td>—</td>
<td>cost</td>
<td>✓</td>
<td>—</td>
<td>model-focused</td>
</tr>
<tr>
<td>ComputeFlow</td>
<td>✓</td>
<td>✓</td>
<td>optional</td>
<td>✓</td>
<td>✓</td>
<td>✓</td>
<td>**✓**</td>
</tr>
</table>
Our novelty claim is intentionally narrow: **joint runtime orchestration and replanning across multiple compute dimensions under explicit resource budgets.**
# 3. Problem Formulation
Let (x) be an inference task and (mathcal\{M\}) the model pool. Tools and verifiers are available sets (mathcal\{U\}) and (mathcal\{V\}).
## Budget vector
`B = (b_cost, b_latency, b_tokens, b_model_calls, b_tool_calls, b_verification_calls)`.
## Execution state
At step (s):
`z_s = (task, task_profile, remaining_budget, history)`.
## Actions
An action can:
- invoke a model with an output budget,
- call a tool,
- invoke a verifier,
- alter configuration,
- stop.
The execution plan is a trajectory `P = (a1, ..., aT)`.
## Objective
We seek a policy that maximizes expected quality while respecting budgets. One scalar form is:
```plain text
J = E[quality]
    - λ_cost * cost
    - λ_latency * latency
    - λ_overhead * planner_overhead
```
subject to hard resource ceilings.
Because scalar weights reflect deployment preferences, the primary empirical analysis will emphasize Pareto frontiers.
## Marginal value of compute
`MCV(action | state) = expected quality gain / expected additional compute cost`.
This may drive stop/continue decisions, but the framework does not require one specific estimator.
# 4. ComputeFlow
## 4.1 Task Profiler
Maps each request into:
- difficulty
- reasoning demand
- factuality requirement
- context complexity
- expected output length
- tool need
- verification need
- latency sensitivity
The first controller should use an interpretable lightweight profiler to minimize overhead.
## 4.2 Budget Engine
Normalizes and enforces resource constraints. Every action is checked against remaining monetary, latency, token, and call budgets. Both predicted and actual resource use are recorded.
## 4.3 Compute Planner
The planner emits:
- model tier/model identity
- token allowance
- verification state
- tool allowance
- estimated quality
- estimated cost
- estimated latency
The first planner should be deterministic and interpretable; a learned controller can be studied later.
## 4.4 Executor
Records provider/model version, tokens, wall-clock latency, price, retries, tool activity, and completion status.
## 4.5 Utility Estimator
After an intermediate output, estimate quality/confidence and failure modes using some combination of:
- task-specific metrics
- code/test execution
- structured validation
- independent judge
- self-consistency
- verifier score
- tool consistency
The final external evaluator should not be identical to the internal stop signal wherever possible.
## 4.6 Dynamic Replanning
If the current output is insufficient, the planner can:
- move to a larger/specialized model
- expand/reduce output budget
- enable verification
- add a tool call
- retry with a different configuration
- stop because further compute is not worthwhile
Each replan emits a PlanDiff and its reason.
## 4.7 Stop condition
Stop if:
1. estimated quality crosses target;
2. no valid additional action fits the budget; or
3. marginal value of more compute is below threshold.
## 4.8 Research Trace
Persist task profile, starting budget, every plan, every intermediate output/evaluation, consumed resources, replans, and final result.
# 5. Experimental Design
## Research questions
- **RQ1:** Does ComputeFlow improve quality-cost Pareto efficiency?
- **RQ2:** Does it improve quality-latency Pareto efficiency?
- **RQ3:** Does replanning add value beyond one-shot model/token selection?
- **RQ4:** Which resource dimensions matter most?
- **RQ5:** What controller overhead is introduced?
- **RQ6:** Is behavior robust under tight budgets, model unavailability, and latency shifts?
## Baselines
1. Always-small
2. Always-medium
3. Always-large
4. Static difficulty router
5. Greedy escalation
6. Model-only ComputeFlow
7. Closest reproducible prior routing baseline
8. Full ComputeFlow
## Task families
Freeze final datasets before the benchmark:
- factual/knowledge QA
- mathematical reasoning
- code/debugging
- summarization/structured transformation
- instruction following
- optional controlled tool tasks
## Model pool
At least three capability/cost tiers: small, medium, large. Report exact model/provider/version and price at experiment time.
## Budget conditions
At least low, medium, high budgets. Evaluate systems under matched conditions and plot frontiers rather than only one budget.
## Primary metrics
- task quality/accuracy
- monetary cost
- end-to-end latency
- total tokens
- model calls
- tool/verification calls
## Controller metrics
- large-model utilization
- escalation rate
- escalation precision
- missed escalation
- budget violations
- planner latency/cost
## Statistical analysis
- bootstrap confidence intervals
- paired per-task comparisons where valid
- effect sizes
- per-task raw outputs
- additional evaluator/human subset if judge-model evaluation is used
## Reproducibility
Each run stores:
- commit
- config hash
- provider/model/version
- dataset/version
- prompt version
- seed
- budget
- timestamps
- raw artifact path
- evaluator version
# 6. Main Results
**\[RESULTS REQUIRED\]**
<table fit-page-width="true" header-row="true">
<tr>
<td>System</td>
<td>Quality ↑</td>
<td>Cost/task ↓</td>
<td>Median latency ↓</td>
<td>Tokens ↓</td>
<td>Large-tier use ↓</td>
<td>Violations ↓</td>
</tr>
<tr>
<td>Always-Small</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>0%</td>
<td>TBD</td>
</tr>
<tr>
<td>Always-Medium</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>0%</td>
<td>TBD</td>
</tr>
<tr>
<td>Always-Large</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>100%</td>
<td>TBD</td>
</tr>
<tr>
<td>Static Router</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
</tr>
<tr>
<td>Greedy Cascade</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
</tr>
<tr>
<td>Model-Only ComputeFlow</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
<td>TBD</td>
</tr>
<tr>
<td>**ComputeFlow**</td>
<td>**TBD**</td>
<td>**TBD**</td>
<td>**TBD**</td>
<td>**TBD**</td>
<td>**TBD**</td>
<td>**TBD**</td>
</tr>
</table>
Required figures:
- quality-cost frontier
- quality-latency frontier
- model-tier allocation by task difficulty
- verification and escalation frequency
- number of replans
# 7. Ablations
**\[RESULTS REQUIRED\]**
## No dynamic escalation
Measure quality, cost, under-computation, and large-tier use.
## No replanning
Freeze the initial plan. This directly tests the sequential orchestration claim.
## Fixed token allocation
Remove task-adaptive token budget.
## No selective verification
Compare no verification or always-verify policy.
## Model-only planner
Allow dynamic model selection while fixing tokens and disabling verification/tool allocation. This is the most direct test of the paper's core innovation.
# 8. Robustness and Error Analysis
**\[RESULTS REQUIRED\]**
Stress:
- low/medium/high budgets
- preferred model unavailable
- latency perturbation
Failure classes:
- difficulty under/overestimate
- insufficient tokens
- unnecessary escalation
- missed escalation
- verifier false positive/negative
- provider/tool failure
- infeasible budget
- planner overhead
- evaluator uncertainty
# 9. Discussion
ComputeFlow represents a shift from model selection toward inference orchestration. The scientific question is whether a controller can exploit a richer action space selectively enough to beat simpler routing strategies **after accounting for its own overhead**.
Three outcomes are informative:
1. Better Pareto efficiency supports multi-dimensional orchestration.
2. If only one/two dimensions matter, ablations identify a simpler practical policy.
3. If controller overhead dominates, this is a useful negative result and motivates lighter orchestration.
The trace layer also enables explanation of *where compute went*: whether the initial request was under-provisioned, whether verification changed the action, and whether escalation generated sufficient marginal benefit.
# 10. Limitations
- Utility-estimator calibration can cause early stopping or over-escalation.
- Provider latency/pricing are non-stationary.
- Benchmarks cannot cover every production distribution.
- Joint control expands the action space and can increase planner overhead.
- Tool evaluation may be environment-dependent.
- ComputeFlow is inference-time orchestration, not a new foundation model/training algorithm.
- No universal optimality is claimed; deployment preferences differ.
# 11. Ethical and Operational Considerations
Cost savings do not automatically imply energy savings; energy claims require explicit measurement. Provider routing may also create privacy/data-residency constraints, which a production system should treat as hard eligibility rules. Experimental logs must not contain API secrets or sensitive user data.
# 12. Conclusion
We propose ComputeFlow, a runtime framework treating LLM inference as dynamic multi-dimensional compute orchestration rather than one-shot model routing. The system constructs an execution plan under explicit budgets, observes intermediate outcomes, and can reallocate model tier, token budget, verification, and tool usage before stopping. The final experiments will determine whether this flexibility improves quality-cost and quality-latency frontiers after accounting for orchestration overhead.
**\[RESULTS REQUIRED: replace with final quantitative conclusion.\]**
# References
1. Ong et al. (2024). **RouteLLM: Learning to Route LLMs with Preference Data.** [https://arxiv.org/abs/2406.18665](https://arxiv.org/abs/2406.18665)
2. Ding et al. (2025). **BEST-Route: Adaptive LLM Routing with Test-Time Optimal Compute.** [https://proceedings.mlr.press/v267/ding25d.html](https://proceedings.mlr.press/v267/ding25d.html)
3. Fu et al. (2026). **FLARE: Fine-Grained Length-Aware Routing for Resource-Efficient Heterogeneous LLM Serving.** [https://aclanthology.org/2026.acl-long.1018/](https://aclanthology.org/2026.acl-long.1018/)
4. Xue et al. (2026). **R2-Router: A New Paradigm for LLM Routing with Reasoning.** [https://proceedings.mlr.press/v306/xue26h.html](https://proceedings.mlr.press/v306/xue26h.html)
5. Zhang et al. (2026). **MTRouter: Cost-Aware Multi-Turn LLM Routing with History–Model Joint Embeddings.** [https://aclanthology.org/2026.acl-long.2045/](https://aclanthology.org/2026.acl-long.2045/)
6. Zhai et al. (2026). **Adaptive Test-Time Compute Allocation for Reasoning LLMs via Constrained Policy Optimization.** [https://arxiv.org/abs/2604.14853](https://arxiv.org/abs/2604.14853)
7. Li et al. (2026). **LLMRouterBench: A Massive Benchmark and Unified Framework for LLM Routing.** [https://aclanthology.org/2026.findings-acl.1881/](https://aclanthology.org/2026.findings-acl.1881/)
8. Feng et al. (2026). **LLMRouter: Unified Infrastructure for Developing, Evaluating, and Deploying LLM Routers.** [https://arxiv.org/abs/2608.06867](https://arxiv.org/abs/2608.06867)
# Result Completion Checklist
- [ ] Freeze datasets/licenses
- [ ] Freeze model/provider versions
- [ ] Complete baseline runs
- [ ] Complete final ComputeFlow runs
- [ ] ≥3 major ablations
- [ ] ≥1 robustness test
- [ ] Measure planner overhead
- [ ] Bootstrap confidence intervals
- [ ] Quality-cost frontier
- [ ] Quality-latency frontier
- [ ] Error taxonomy
- [ ] Replace every RESULTS REQUIRED marker
- [ ] Put exact results into Abstract and Contributions
- [ ] Verify references
- [ ] Add authors/affiliations
- [ ] Format for target venue
<callout icon="📎" color="gray_bg">
	The complete Markdown manuscript is also available in the chat artifact: **COMPUTEFLOW_RESEARCH_PAPER_**[**DRAFT.md**](http://DRAFT.md).
</callout>

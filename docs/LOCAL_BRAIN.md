# How the local routing brain works

The brain runs in Python on the local API server. It currently uses deterministic rules, arithmetic and stored state; no separate LLM or learned policy makes routing decisions. Provider models generate the answer. Routing quality has not been calibrated or demonstrated on held-out tasks.

```mermaid
flowchart LR
    A[Prompt and budget] --> B[Local task profile]
    B --> C[Feasible model and output plan]
    C --> D[Durable budget reservation]
    D --> E[Selected provider API]
    E --> F[Usage and format observations]
    F --> G[Settle ledger]
    G --> H{Stop or replan?}
    H -->|remaining allowance| C
    H -->|finished or unsafe| I[Answer and saved trace]
```

1. `planner.profile` assigns a task family using keywords, estimates input tokens as `ceil(UTF-8 bytes / 3)`, and computes a difficulty score from length/code/math cues. This is an uncalibrated heuristic; it can misclassify a task or underestimate real tokens.
2. The immutable policy's difficulty thresholds select a preferred small/medium/large tier in balanced mode. The request can instead prioritize lowest estimated cost, historical speed, or the highest user-assigned tier. Tiers for connected models are assigned by the user, not measured automatically. Cost mode chooses the lowest estimated feasible model. Speed mode uses the median of the last 500 successful settled calls, but only after at least three observations for a model; the selected estimate and sample count are shown in plan details. On cold start it explicitly falls back to cost. Quality mode is currently an **unverified tier proxy**, not a measured quality predictor. Balanced mode preserves the difficulty-tier behavior and cost tie-break. Every plan stores and displays its selection basis. A request can constrain its model pool. Mock and live pools never mix automatically.
3. The cost estimate uses input/output prices from that model's snapshot. Internally the units are integer micro-USD per 1,000 tokens, with each charge rounded upward. Conceptually, `estimated USD = input tokens × input USD per million / 1,000,000 + allowed output tokens × output USD per million / 1,000,000`. These are reservation estimates, not measured final quality or guaranteed invoices.
4. The database ledger atomically reserves money, tokens and a model call before dispatch. It rejects duplicate action IDs and allowances exceeding the request cap. Local JSON verification has its own call counter. Current code tools are disabled.
5. The controller sends the chosen prompt and output cap to the adapter. Known token usage releases unused allowances and adds recorded costs; unknown usage retains the allowance. Known reasoning tokens are an output subset and are not added a second time. Provider-reported cost and user-price-derived cost have different labels.
6. Every settled call stores adapter round-trip latency in its trace; speed priority can use these local observations without claiming a forward latency guarantee. Truncation can increase output allowance on the same tier. A failed local JSON parse or recoverable error can escalate to the next tier when the policy permits and a new reservation fits. In live mode unknown usage stops further dispatch. Deadline, cancellation, overspend, call/step caps or infeasibility also stop the loop.

Every plan, reservation, observation, replan and stop is visible in the saved trace without credentials or hidden final-evaluation labels. JSON validity is a runtime signal; correctness and research quality belong to the independent evaluator. No task-specific performance model or measured quality predictor exists yet. Future learned routing must be evaluated against this rules baseline, not simply labeled more intelligent.

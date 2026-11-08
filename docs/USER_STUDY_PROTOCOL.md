# Proposed user acceptance study — not run

This protocol is a preparation artifact, not evidence of adoption or satisfaction. It must be reviewed and frozen after real providers and product security gates pass. Obtain any required institutional ethics approval and participant consent before recruiting or collecting data.

## Questions and design to freeze

- Can representative intended users configure a provider, complete an ordinary AI task, understand a budget stop and recover from a failure without assistance?
- What task completion, time, error and satisfaction outcomes do users report compared with the selected existing workflow?
- Define the target audience, recruitment method, sample-size rationale, comparator, randomized/counterbalanced task order and exclusion/missing-data rules before observation. Record the product commit and provider/model/price snapshots. Do not select thresholds after seeing outcomes.

## Proposed task sequence

1. Configure the selected provider without exposing credentials; submit an ordinary text task.
2. Set a resource budget, preview the plan, execute, and explain the cost/usage display.
3. Run a structured-output task and identify the distinction between JSON validity and factual correctness.
4. Encounter an injected provider failure or budget stop; explain the displayed cause and recovery action.
5. Cancel a delayed request and explain why remote usage may remain unknown.
6. Find the saved result and inspect/export only consented, nonsensitive data.

The mock build can support formative usability feedback about interface tasks only. It cannot establish satisfaction with real AI answers or real savings.

## Data and reporting

Collect pseudonymous participant/task IDs, unaided completion, assistance, elapsed time, observed errors, prespecified satisfaction ratings and optional comments. Explain collection and retention; permit withdrawal under the consent protocol. Do not collect provider credentials, private prompts or raw answers by default. No tracking is enabled by this document.

Report recruited and analyzed counts, recruitment context, missing data, negative feedback, uncertainty and limitations alongside outcomes. Retain original observations and the scoring rules. A paper statement should name the studied sample and tasks (for example, “N of M participants completed task T unaided”), using actual values only after the study. Do not present proposed tasks or empty templates as completed studies.

## Execution materials — 2026-11-04

Blank session observations, facilitator tasks/completion criteria and a consent explanation draft are in `docs/user-study/`. These are prepared materials only. Sample size, comparator/order, timing/assistance rules, retention and applicable institutional requirements still need decisions before collection. Current buffered chat and synthetic lab have managed desktop/mobile browser acceptance; no participant data or real-answer satisfaction is inferred.

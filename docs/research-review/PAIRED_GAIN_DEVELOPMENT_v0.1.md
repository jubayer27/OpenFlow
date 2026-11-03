# CF-050 — Paired gain development protocol v0.1

Recorded 2026-11-03, before implementing the new estimator or inspecting any real replay outcomes. Status: exploratory engineering protocol, not confirmatory freeze. Source review: `../CF050_METHOD_REVIEW_2026-11-03.md`.

## Scope and fixed choices

Implement an isolated research prototype; leave production controller, existing quality artifact schema, studies, dependency locks and provider configuration unchanged. No hosted execution. Use synthetic panels for acceptance; real development reuse requires a separate provenance/split mapping receipt. Never accept official-test rows. No hyperparameter choice from replay outcomes.

Each task must have one independently evaluated outcome per declared (model, allowance) action, with one task per independent group. Each outcome explicitly records whether a visible final answer exists; missing final answers score zero. Require a complete action panel and disjoint train/calibration/replay task and group IDs. No repeats, silent missing-pair deletion, mixed synthetic/live evidence, inconsistent task features, unknown models or undeclared actions. Preserve source usage as nullable normalized usage, independently of correctness. A provider error scores zero; unknown usage stays unknown. Truncated answers use the fixed external scorer; no inferred correctness from finish signal.

Features: family, fixed existing difficulty bucket, previous model/allowance and public signal (stop, length, error, json_valid, json_invalid). Destination outcome/signal and hidden source correctness never enter selection. Fit on train/calibration only; artifact contains aggregate parameters and source hashes, no raw task IDs, answers or row-level labels; opaque task/group hashes are retained solely to reject replay overlap (hashing is not anonymization). The complete action grid is fixed before fitting. Train-only keys determine the hypothesis family.

## Estimation, support and stopping

For each ordered distinct action pair and source feature cell, count four paired events (both wrong, rescue, harm, both correct). Training uses symmetric Dirichlet-one smoothing. Point probabilities use calibration counts plus two training-prior pseudo-observations. Signed mean is rescue minus harm.

Default minimum support: 20 independent tasks in each split per cell; alpha=0.05. For K training-defined cells, bound each calibration rescue/harm frequency by two-sided Hoeffding radius sqrt(log(4K/alpha)/(2n)); subtract harm upper from rescue lower for gain lower, and conversely for upper. Use raw calibration counts for bounds, not pseudo-counts. Unsupported/unseen cells cannot trigger continuation. These simultaneous bounds assume independent groups and a prespecified stationary cell family; they do not guarantee validity under drift, adaptive refitting or repeated study selection. Small samples may cause universal stopping.

Choose an exact feasible model/allowance using current reservation planner and remaining ledger budget; score gain lower minus policy cost/token penalties, strictly above minimum_quality_gain. Deterministic ties favor lower reserved cost, then model ID/allowance. Stop on unknown source usage or source provider error. No identical-action retry. Prototype is one continuation after a shared fixed source action; it does not establish multi-step policy optimality or activate automatic retry.

## Matched replay design

Arms: keep source, existing conditional-success planner, paired mean-gain ablation, paired bounded-gain planner. Every arm uses the same source model/allowance, complete development panel, model snapshot and budget. Reserve and settle every replayed action through BudgetLedger; unknown usage retains reservation and terminates continuation. This is simulated accounting, never a claim that an historical action was originally reserved by the new policy. Evaluate final correctness only after selection. Same-prompt destination generations approximate independent replacement, not answer-conditioned editing.

Report all-task success and visible-final coverage, escalation, rescues/harms, known-token subtotal with unknown-action count (total null if any unknown), reservation violations and controller selection time separately. Report supported-cell fraction and rescue/harm Brier scores on replay features without tuning. Compare task-paired score/token differences with deterministic task bootstrap intervals (2000 draws, seed 42); token intervals are unavailable when either arm has unknown usage. Include every failure/abstention. No latency savings or USD claims from saved responses. Synthetic acceptance numbers are not model evidence.

Acceptance: signed rescue/harm arithmetic, conservative small-support stop, source-only features, no split/group overlap, complete grid, exact action caps, remaining-call/token budgets, unknown-usage retention, artifact roundtrip/identity and deterministic replay. No real data evaluation until independent source/split/usage validation; official-test and publication gates remain unchanged.

# CF-055 — Feasible-action routing and planner overhead

Verified 2026-11-03 (Asia/Kuala_Lumpur). Scope: offline CF-015/050 engineering improvements and a targeted CF-003 source refresh. No model training, provider inference, new dataset, price selection or study refreeze.

## Delivered behavior

`planner.plan` now computes context/token-bounded output allowances and integer reservations before comparing models. Cost ranking uses precisely those reservations. Previously a hypothetical 100-token action costing 200 micro-USD could lose to a 100 micro-USD action even when its feasible allowance was only ten tokens and its actual reservation was 20 micro-USD. These figures are synthetic regression fixtures, not provider prices. Different allowances can have different quality; this fix only makes the declared cost objective internally consistent.

Speed routing without historical observations now uses the declared cost fallback. Previously it silently used difficulty/tier preference. With observations, historical median priority remains; observed latency is not a deadline guarantee. Fixed-tier restrictions, enabled filtering and reservation admission remain in place. Rejection diagnostics now include all infeasible eligible candidates, sorted by model ID, rather than only candidates preceding the winner.

Calibrated action selection computes the full fitted-artifact digest only for the winner, instead of for each scored action. For K eligible actions and S serialized artifact size this removes K full artifact serializations and performs one (zero when no action is feasible); scoring and hashing remain otherwise unchanged. The four-action regression asserts one digest computation and the same selected action/quality/hash. This is operation-count evidence, not measured wall-clock or model-quality improvement.

## Current source and release review

Exact latest observed revisions, license links, package release dates, existing locked versions, official origins and snapshot SHA-256 values are in `CF055_SOURCE_REFRESH_2026-11-03.json`. Public snapshots are retained locally under ignored `experiments/model-snapshots/source-refresh-2026-11-03/`. Publication/upload dates differ from verification date. Existing dependency locks and research artifacts are preserved. This is a targeted review, not an exhaustive literature search or a dependency compatibility audit; no newer release was selected for installation.

- [WISERouter v1](https://arxiv.org/abs/2607.23765v1), published July 26, 2026: the official abstract describes workload-budget contextual bandits, overlapping generic budget-aware routing. Its paper license is CC BY-NC-ND 4.0; code/data licenses require separate verification.
- [Signed Rescue Routing v1](https://arxiv.org/abs/2609.07786v1), published September 7, 2026: distinguishes correcting a small-model error from replacing a correct answer with a wrong one. The official abstract still contains TBD empirical values; do not cite those as established results. CC BY 4.0.
- [SCRouter v2](https://arxiv.org/abs/2610.18566v2), revised October 15, 2026: the official abstract explicitly describes model-budget actions and completion probability, so neither joint selection nor truncation awareness alone establishes novelty. CC BY 4.0.

Review depth is abstracts, version histories and license metadata only. No upstream algorithm was copied, imported or reproduced. Treat these as preprints; their claimed results are not ComputeFlow results.

## Candidate research direction and exact next task

CF-050 next: design a new, explicitly versioned **paired incremental-gain estimator** on development-only model/allowance outcomes. Estimate both rescue and harm, include truncation/provider failure as observable states, and compare against current conditional-success selection with identical conservative reservations. Report unknown usage independently rather than imputing failure cost. SRR already studies signed gain; SCRouter already studies completion-aware budget selection. A defensible potential distinction must therefore be narrowed to uncertainty-aware sequential replanning under per-request reservations and incomplete provider accounting, then checked against full methods/code.

Before implementing that research revision, review the full closest methods and licenses, specify fitting/calibration/support and abstention rules, and register a development-only replay comparison. Evaluate calibration, task success/coverage, known tokens, unknown-usage rate, reservation violations and planner overhead with paired uncertainty intervals. No novelty, savings, speedup percentage or quality superiority is established by this engineering change. Do not reopen official-test tasks or modify retained fits/runs. CF-054 product context/history work remains separate.

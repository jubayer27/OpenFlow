# Closest-method review — CF-003

Reviewed 2026-10-06 using primary full-text method and evaluation sections.
This is a scoped comparison, not an exhaustive systematic review, independent
replication, or a completed baseline freeze. Numerical results from these papers
are not ComputeFlow results. Code revisions, licenses, dataset permissions and
adaptation configurations still need verification before reuse.

| Primary source and sections inspected | Decision and budget unit | Relevance and required comparison |
| --- | --- | --- |
| [FrugalGPT](https://arxiv.org/pdf/2305.05176), §§2–4 | Sequential model cascade with learned answer scores and thresholds; objective bounds average query cost | Post-answer escalation already exists. Compare a learned fixed cascade with the same model pool, scorer accounting and caps; the current synthetic cascade is an engineering fixture, not a reproduction. |
| [RouteLLM](https://arxiv.org/pdf/2406.18665), §§3–5, ICLR 2025 text retrieved | Pre-generation strong/weak model selection from preference win predictions and a cost threshold; reports strong-model call fraction and quality | Required model-only comparator. Count embedding/router overhead and actual dollars rather than equating call fraction with cost. Freeze training/validation/test separation and model adaptation. |
| [Snell et al., test-time compute](https://arxiv.org/html/2408.03314v1), §§2–6 | Prompt-dependent allocation between revision, sampling and verifier-guided search; compute/FLOPs comparisons | More tokens alone do not establish effective compute allocation. Compare adaptive vs fixed allocation; distinguish deployable difficulty estimates from ground-truth oracle analyses. Its specialized revision/verifier models cannot be silently assumed available through a generic API. |
| [BEST-Route](https://arxiv.org/html/2506.22716v1), §§3–5, Algorithm 1 | Joint model and best-of-n choice using learned match probabilities and estimated costs; proxy reward scoring selects a candidate | A direct overlap with joint routing/compute allocation. Its plan selects one model and sample count before generation. Test whether observation-driven replanning improves a matched quality/cost frontier, including scoring and repeated-input charges. |
| [Adaptive allocation via constrained policy optimization](https://arxiv.org/html/2604.14853v1), §§2–5 | Lagrangian oracle for an average compute budget, then classifier imitation of discrete sample allocations | Compare against uniform allocation and an independently trained allocation policy; identify the different constraint unit. Count its single-pass entropy feature call. Oracle labels and evaluation answers must never become runtime input features. |
| [WISERouter](https://arxiv.org/html/2607.23765v1), §§3–6, Algorithms 1–2 | Shared workload budget; context clustering and repeatedly solved linear programs; offline or exploration-based reward/cost estimation | Re-solving budgets is established prior work. Keep workload-level allocation separate from per-request reservation enforcement. Its offline budget update uses estimated mean costs, so compare semantics explicitly rather than transferring its guarantees to provider bills. |
| [AgentRouter](https://arxiv.org/pdf/2609.22951), §3 and Algorithm 1 | Step-level tier classification using task/context features; trajectory evaluation and frontier fallback | Step-aware model switching also overlaps. ComputeFlow currently has bounded request replanning, not a general agent trajectory engine. Any comparison must count fallback attempts and keep final hidden scoring outside runtime fallback decisions. |

## Positioning decision

The candidate research contribution is **observation-driven joint replanning
under per-request action reservations, with unknown usage retained and independent
quality evaluation**. This is a hypothesis about a system and its measured
behavior. It is not yet a proven algorithmic novelty or quality/cost improvement.

Generic routing, cheap-to-strong cascades, difficulty-aware compute, joint model
and sampling allocation, and workload budget adaptation are already represented
in the reviewed literature. The dashboard and provider credential management
are product features, not the research contribution.

## Remaining CF-003 acceptance

1. Review AutoMix and Cascade Routing directly; they are identified as relevant
   by RouteLLM's related-work section and WISERouter's comparison section. Do not
   describe them as reviewed or reproduced from those secondary descriptions.
2. Pin exact paper versions and official code commits; verify licenses and
   runnable artifacts separately from a paper's publication status.
3. Record a baseline adaptation manifest: shared provider/model snapshots,
   available action set, training/calibration split, thresholds, scorer,
   embedding overhead, repeated input, failure charges and cap semantics.
4. Lock which closest methods are reproduced, adapted or excluded with reasons
   before CF-027/039. No held-out test scores may choose policy thresholds.
5. Extend the search before publication; the seven original references do not
   constitute evidence of exhaustive novelty coverage.

## 2026-10-07 source preparation follow-up

Latest official code HEADs and Apache-2.0 notices for RouteLLM, AutoMix and Cascade Routing were checked and 24 selected files retained with hashes. Latest paper revisions verified: RouteLLM v4, AutoMix v5 and Cascade Routing v3. See `docs/baselines/README.md`, SOURCE_RECEIPT.json and ADAPTATIONS_DRAFT.json for interface findings, fair-accounting requirements and unresolved paper/code/environment/checkpoint/model-specific fit decisions. Source preparation is not reproduction or a frozen comparison. No paid calls; no upstream imports/execution.


## 2026-11-03 targeted refresh (CF-003 / CF-055)

Official arXiv latest observed versions: WISERouter 2607.23765v1 (2026-07-26, CC BY-NC-ND 4.0), Signed Rescue Routing 2609.07786v1 (2026-09-07, CC BY 4.0), SCRouter 2610.18566v2 (2026-10-15, CC BY 4.0). Abstracts/version histories/license links reviewed only; full methods, code and reproducibility pending. SRR explicitly distinguishes rescue from harm but has TBD empirical values in its abstract. SCRouter overlaps joint model/token selection and completion-aware prediction. No results adopted or reproduction claimed. See `CF055_SOURCE_REFRESH_2026-11-03.json` for official URLs and hashes and `CF055_ROUTING_IMPROVEMENTS.md` for the narrowed candidate direction. Existing frozen inputs remain unchanged.


## 2026-11-03 CF-050 method review follow-up

Read SRR v1 and SCRouter v2 official versioned HTML formulation/method/setup/results/limitations, superseding the earlier abstract-only review depth for these two works. SRR establishes signed rescue/harm prediction; SCRouter establishes completion-aware model/token selection. No reproduction, author-code verification or novelty clearance. SRR abstract/HTML empirical fields and author metadata disagree. Exact reviewed sections, explicit prototype deviations, license/source hashes and pending work: `CF050_METHOD_REVIEW_2026-11-03.md` and `CF050_METHOD_SOURCES_2026-11-03.json`. Broader closest-method review and real matched evaluation remain open.

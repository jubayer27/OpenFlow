# CF-053 review packet — 2026-10-07

This packet advances the four remaining review items. It is a local self-review by the implementation assistant, not independent sign-off. No paid model calls. CF-053, CF-027 and CF-039 remain open.

## 1. Retained artifact findings

Read `retained-artifact-receipt.json`. Sixteen consistency checks pass: retained protocol, public/private dataset checksums and task identities, model/quality identities, disjoint fitting/test IDs, quality refit, score replay and source-map identity. All 78 outcomes replay exactly and the fitted quality artifact is reproduced. No prompts, labels or answers are exported in the receipt.

One check fails: `computeflow/research/runner.py` in the run's source map does not match the saved research-preparation archive. The current runner also does not match the run's hash. The archive's own SHA-256 matches its retained sidecar, but that does not fix the run/source discrepancy. Preserve the original run, hash map and archive. Obtain the original matching source snapshot from its custodian or label the historical demonstration's source provenance unresolved. Do not rewrite the original hashes or reconstruct a guessed source and call it authenticated.

The fitted refit and score replay use current local implementations. A second reviewer must compare those implementations with authenticated originals and an independently validated scorer. This demonstrates reproducible local consistency, not source authenticity, license compliance or scientific validity.

Reproduce without dispatching models:

```bash
cd /Users/jubayer/Documents/Project/OpenFlow
.venv/bin/python -m computeflow.research.retained \
  experiments/runs/paper-demo-v1/evaluation \
  experiments/runs/paper-demo-v1/protocol.json \
  experiments/runs/paper-demo-v1/quality.json \
  experiments/runs/paper-demo-v1/collection \
  releases/computeflow-research-preparation-2026-10-06.tar.gz
```

Authentication handoff: for each original protocol, source snapshot, dataset release/license, private labels, model snapshot, fitted artifact and scorer, retain origin URL/revision or custodian, acquisition date, file hash, reviewer identity/date, and the evidence they used. The reviewer should have access to independent originals, not just this receipt. Private labels stay private.

## 2. Statistical self-review for independent assessment

The synthetic dataset has 3 train, 3 calibration, 1 pilot and 3 test tasks. Distinct IDs and exact prompt strings do not prove independent tasks; these extraction prompts vary a record marker over the same content. No real benchmark independence, semantic-overlap audit or population coverage is established.

Primary rule: paired quality lower bound ≥ −delta plus paired cost upper bound < 0. This is non-inferiority and cost reduction, not two-sided quality equivalence. Failures and abstentions remain in the denominator; unknown costs suppress cost claims. Missing pairs, unresolved admissions and incomplete grids block support.

Two budget arms × two metric intervals give four primary intervals, alpha 0.0125 each and 98.75% two-sided confidence. The operative one-sided tail is 0.00625. Bonferroni is conservative here; keep the recorded rule unless a reviewer approves and freezes a new rule before test access. Simultaneous-coverage logic assumes the underlying intervals have appropriate coverage; the correction does not repair a poor bootstrap interval.

`synthetic-bootstrap-sensitivity.json` compares seeds 42/43/44 and 200/2,000/10,000 draws in each arm, against exhaustive enumeration of all 27 resamples of the three task differences. Expected draws per tail are 1.25/12.5/62.5. This checks Monte Carlo behavior relative to the empirical distribution only. Constant differences can remain degenerate regardless of draw count; increasing draws cannot create population information. No synthetic sensitivity result selects a real margin, sample size or test design.

Independent reviewer must address:

- Definition of independent units and grouping of passages, variants, repeated tasks and families; group-level splits and resampling if dependence remains.
- Percentile interval coverage for paired binary success differences and skewed/nonnegative costs at plausible pilot distributions and planned sample sizes. Validate chosen sensitivity methods; BCa/basic alternatives are not automatic solutions for degenerate data.
- Monte Carlo stability around decision boundaries; draw count chosen before test, multiple seeds as an engineering diagnostic, and any simulation coverage study with its assumptions and MC uncertainty.
- Constant/small samples, failed provider actions, noncompletion/censored latency, unknown usage, tail outliers and subgroup treatment.
- Whether strict non-inferiority boundary handling should use `>` instead of the current `>=`; settle and regression-test the decision before freeze. Exact equality is currently accepted by implementation, not claimed as reviewer approval.
- Domain justification for an acceptable quality loss, independently of noisy pilot estimates. Pilot can inform variance, feasibility and power; it cannot alone justify what loss users consider acceptable.

Primary source for bootstrap implementation/method comparison: [SciPy bootstrap documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.bootstrap.html), accessed 2026-10-07. It documents paired resampling, percentile/basic/BCa methods, one-sided bounds and degenerate BCa limitations. No SciPy dependency or alternative method was installed or silently substituted.

Reproduce both receipts into a new directory (the exact-enumeration diagnostic is intentionally limited to 2–6 synthetic tasks):

```bash
.venv/bin/python -m computeflow.research.review_receipts \
  experiments/runs/paper-demo-v1 \
  releases/computeflow-research-preparation-2026-10-06.tar.gz \
  experiments/runs/cf053-review-reproduction
```

## 3. Primary comparison family — draft, not frozen

Complete `PRIMARY_FAMILY_DRAFT.json` only after datasets, baselines, model pool and pilot decisions are available. The current local comparator `model-only-v0` is an engineering ablation, not a published-method reproduction. The two saved low/high demo budgets are synthetic examples, not approved main-study budgets.

Choose all confirmatory comparator × budget × metric contrasts explicitly. Either retain one primary comparator and make published baselines exploratory with a documented rationale, or implement multiplicity adjustment for the expanded family and have it reviewed before test. The current analyzer supports one primary comparator; a larger confirmatory family requires code changes and tests, not just names in a document.

Freeze receipt must identify immutable protocol/source/dataset/scorer/model/quality/baseline artifacts; pilot receipt; independent-unit definition; margin and power justification; final sample sizes and repeats; budgets; failed/missing data policy; randomization/caching/provider conditions; CI and correction method; owner and reviewer/date; and held-out test-access history. No real test labels/results have been inspected here. Synthetic demonstration inspection must not be represented as preregistration of that demonstration.

## 4. Reviewed assertion artifacts

`EVIDENCE_REGISTER.json` records missing real-study evidence. Obtain official model IDs/versions, provider prices and effective date, units, cache/reasoning/retry/verification fees and terms. Pin executable published-baseline code/license/checkpoint/adaptation/tuning receipts. Preserve a real pilot manifest and accounting/variance report before power and budget decisions. The pilot requires an explicit owner spend cap; none is provided or inferred.

Reviewer sign-off fields are deliberately empty. A checkbox, free-text power statement or Boolean verification flag cannot populate them. Keep all four Notion exit items unchecked until their actual receipts and decisions exist.

## Next handoff

Give this packet and private retained-artifact access to a named colleague/supervisor qualified to review the code and statistics. Their written review should identify unresolved issues, accept/revise the design and state their role and date. Meanwhile CF-022/023 licensed disjoint benchmark/scorer preparation and CF-003/024 baseline implementation can proceed without paid calls. Official price snapshots and owner spending authorization precede the real pilot; the completed reviewed freeze precedes the main test study.

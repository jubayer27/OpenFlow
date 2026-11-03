# CF-053 offline analysis audit — 2026-10-07

Status: IN PROGRESS. Local implementation review by Codex is complete for the scope below; independent scientific/statistical and provenance review is pending. No paid model calls, benchmark generation, database changes, commit, push or deployment occurred.

## Issues fixed

1. Saved JSON could contain nonbinary/Boolean scores, negative or fractional costs, nonfinite timing/probabilities, invalid call counts and nonterminal statuses. Analysis now rejects these before arithmetic. Failures/abstentions must score zero; task identities must agree across observations.
2. Incomplete groups previously reported success and coverage over available rows. The v2 report records scheduled/observed rows and completeness; incomplete success, coverage and mean cost are unavailable. Observed-only success remains a labelled diagnostic. Missing controller timing is unavailable, never invented as zero.
3. A false manifest synthetic flag could hide synthetic rows, runtime flags, mock execution, synthetic models or prices. All indicators now block real-model support; declared live evidence is explicitly subject to provenance review.
4. Heuristic plans and mismatched calibration revisions could pass the quality gate. Full-system plans must declare held-out cell calibration and reference the bundle calibration identity. Missing source provenance, unresolved admissions and unrecognized live cost bases also block support. Source-file mapping digests must match both provenance and manifest identities.
5. Bootstrap sampling depended on JSON row insertion order. Task and repeat ordering is now canonical, making permuted inputs reproduce intervals.
6. Analysis could overwrite earlier reports or its raw input directory. It now requires a separate new/empty destination. Self-comparison is rejected in the protocol and paired-comparison helper.
7. Reports now expose bootstrap draw counts, expected draws per tail and constant-difference diagnostics. These are review aids, not coverage or power guarantees.

## Verification receipts

- Focused command: `.venv/bin/python -m pytest -q tests/test_research.py tests/test_claim_audit.py` — 67 passed.
- Full backend command: `.venv/bin/python -m pytest -q` — 117 passed. One existing Starlette/httpx deprecation warning; no test failure.
- `.venv/bin/ruff check computeflow/research tests/test_claim_audit.py tests/test_research.py` and `git diff --check` passed.
- Five v2 exports from the unchanged, checksummed `experiments/runs/paper-demo-v1/evaluation` bundle reproduced byte-for-byte in two temporary destinations. Independent arithmetic checked success and mean USD for all 26 system/budget groups (78 synthetic observations). The original bundle and v1 reports remain untouched.
- Hand-computed regression examples: Brier 0.125 and ECE 0 for predictions/outcomes `(0,0), (0.5,1), (1,1), (0.5,0)`; interpolated P95 38.5 for `[10,20,30,40]`; 100 versus 200 micro-USD gives −0.0001 USD paired difference and 50% descriptive saving. Unknown costs suppress paired cost and intervals; zero baseline cost has undefined saving.
- Branch/boundary receipts cover supported/unsupported/inconclusive, exact quality-margin equality, zero cost difference, crossing intervals, one-task intervals unavailable, constant empirical differences, missing repeats, repeat clustering, row permutation and five independent synthetic indicators.

The isolated branch fixtures mock protocol loading and bundle checksum verification and deliberately exercise live-shaped declarations without making provider calls. They are not real evidence. Existing runner tests and the sealed saved synthetic demonstration exercise actual protocol/checksum handling. Full-suite validation covers the backend; this audit changes no frontend code and makes no new browser/build acceptance claim.

## Statistical gate review and limits

The primary rule is non-inferiority, not two-sided equivalence: quality lower bound ≥ −prespecified margin and cost upper bound < 0. Primary percentile intervals use alpha = 0.05/(2 × budget-arm count); secondary/subgroup intervals remain exploratory. Repeats are averaged within each task before independent task-cluster resampling. Unknown paired costs suppress the entire paired cost estimate. Every claim is inconclusive when an evidence barrier exists. A failed contrast may be recorded as unsupported; a zero cost difference is unsupported.

Minimum task counts and frozen flags do not establish statistical validity. Constant differences generate degenerate empirical intervals; small samples, few tail draws, cross-task dependence and bootstrap coverage require independent review and sensitivity analyses. Brier/ECE describe rows with final estimates and are conditional, not universal calibration proof. Savings ratios are descriptive and have no confidence interval. Latency/conditional-success diagnostics in incomplete groups describe observed rows only.

Checksums detect inconsistency, not authenticity. This bundle does not independently authenticate original private labels, model/price sources, scorer correctness, source-code contents, baseline reproduction or the fitted-quality artifact against independently retained originals. Source manifest and calibration revision checks establish internal identity only. Operator Boolean/free-text declarations remain unresolved scientific evidence requirements.

## Exact next actions

Obtain a second code/statistical reviewer and preserve their dated review, artifact checks and sensitivity decisions before closing CF-053. In parallel, begin CF-022/023: select licensed benchmark files, preserve source revisions and licenses, create disjoint train/calibration/pilot/test manifests and validate independent scorers. Finalize published-method adapters under CF-003/024. No pilot dispatch until official model/price snapshots and an explicit total spending cap are recorded; then justify/freeze design before accessing held-out results.

Notion CF-053 checklist was updated with checked local work and unchecked independent requirements. The manuscript's experimental-results sections remain RESULTS REQUIRED.

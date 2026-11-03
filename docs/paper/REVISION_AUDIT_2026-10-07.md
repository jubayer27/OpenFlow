# ComputeFlow manuscript revision audit — 2026-10-07

Requested outcome: update the existing Notion paper using the actual programme, add verified literature comparisons and at least 30 IEEE references, and provide the remaining research checklist. No live experiment or spending was authorized by this revision.

## Saved pages and local copies

- Notion manuscript: https://app.notion.com/p/3f0d183535148116b12bfa6f10516f86
- Notion checklist: https://app.notion.com/p/3f2d18353514815eb975ed3bc0ff194c
- Local manuscript: `COMPUTEFLOW_PAPER_v0.70.md`
- Local checklist: `RESEARCH_COMPLETION_CHECKLIST.md`
- Original fetched manuscript preserved in `notion-draft-v0.65-backup.md` before editing.

Read back both Notion pages after editing: all 37 references appear in sequence, no unknown blocks appear, all seven remaining task stages are present, and 58 unchecked completion items remain. References were checked against primary arXiv/publisher records. ArXiv references identify the cited version rather than inventing conference metadata. This is IEEE citation/section structure, not the final venue two-column typesetting.

## Programme inspection

Inspected `research/analysis.py`, `contracts.py`, `quality.py`, `data.py`, `runner.py`, `paper.py`, existing research tests, task/state/session documents and saved demonstration artifacts. The manuscript now describes a conditional empirical one-step controller and local JSON-format verifier. Supported final scoring is numeric maths and strict JSON extraction. Semantic verification, general tools, code scoring and broad task-family claims are not established.

The published-result table attributes maxima/trade-offs to original sources and states that they are not common-harness measurements or ComputeFlow results. New held-out values remain RESULTS REQUIRED. Fixed-model call shares previously shown without observations were removed. The novelty claim is narrowed to a candidate implementation/evaluation contribution.

## Local checks performed

Command: `.venv/bin/python -m pytest -q tests/test_claim_audit.py tests/test_research.py`

Result: **31 passed in 3.42s**: 12 existing research tests and 19 added isolated claim-analysis checks. Ruff passed for the new test file.

The new file mocks protocol loading and bundle verification to isolate branch logic. It is NOT a real-provider fixture, full provenance audit, power validation, or evidence that the supported scientific branch has been reached. It covers supported lower-cost/tied-quality behavior, quality/cost rejection, crossing quality intervals, thirteen individual barriers and duplicate/out-of-protocol grids. Boundary and input-validation cases remain on the checklist.

Reanalyzed `experiments/runs/paper-demo-v1/evaluation` into a temporary destination. All five outputs were byte-identical to the existing saved paper directory. Independently recomputed exported mean success and USD mean cost for every system/budget row: no differences. The bundle remains synthetic: 78 evaluation observations = 3 fixture tasks × 13 systems × 2 budget arms; 42 collection observations are also synthetic. Both primary claims remain inconclusive with synthetic, baseline-freeze and snapshot barriers. Source artifacts were not modified or relabeled.

No full backend suite, new dashboard build, live inference, licensed benchmark run, independent scorer validation, pilot, power calculation, baseline reproduction, or held-out main study was performed in this revision. Existing runtime/database and unrelated working-tree changes were preserved.

## Candidate baseline source evidence

Public GitHub metadata and licence files retrieved for these candidate revisions:

| Repository | Candidate commit | Repository code licence |
| --- | --- | --- |
| lm-sys/RouteLLM | 0b64fdafe049e596a3f5657c219329f24af24198 | Apache-2.0 |
| automix-llm/automix | 531af3ee3c4e4f4a53da1ffbc91dec4d6bb73781 | Apache-2.0 |
| eth-sri/cascade-routing | 1788b904a42aa586d555784be240b344868480d2 | Apache-2.0 |

These snapshots are not integrated baseline adapters or proof that the repository revision reproduces the cited paper. Checkpoints, training data, embedding models, model terms and adaptation details require separate review. The current runner system allowlist contains only local policies and research ablations; filling a baseline manifest does not add a published implementation.

GSM8K’s official repository licence is MIT; SQuAD’s official site lists CC BY-SA 4.0. They are candidate data sources, not prepared/frozen benchmark packages. No dataset was downloaded, transformed or evaluated for this revision. A public repository commit query for GSM8K returned 404, so no exact dataset revision is asserted.

## Statistical review observations and remaining gates

- Current quality gate is one-sided non-inferiority, not equivalence. The legacy field name is documented accurately.
- Primary interval alpha is 0.05/(2 × number of budget arms). More confirmatory comparisons need a revised multiplicity family.
- Task repeats remain clustered; they do not increase independent N. Tiny/degenerate samples and finite bootstrap coverage need pilot-informed review.
- Unknown cost is unavailable, never zero. Descriptive savings have no implemented ratio interval.
- Freeze, power, baseline-review and snapshot fields are operator assertions. Require underlying independently retained evidence.
- Verify input score/range/schema and manifest/quality/scorer identity independently; checksums alone do not authenticate experiments.
- Strong published baselines, independent licensed scorers, official model snapshots, owner spending authorization, pilot-based N/margin and protocol freeze remain required.

Exact next work: CF-053 independent gate/input/statistics review alongside CF-022/023 licensed task/scorer preparation and CF-003/024 executable baseline adapters. CF-004/026 pilot dispatch waits for official snapshots and a recorded finite owner cap. Freeze CF-027/039 before CF-040 test results, then generate CF-041/042/043 paper evidence.

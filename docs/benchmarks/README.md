# CF-022/023 numeric benchmark preparation — 2026-10-07

Active local package: `experiments/datasets/gsm8k-v2`. This is real public source data prepared for later research, not model results. No provider calls or spending occurred. CF-022/023 remain IN_PROGRESS for the independent review and broader workload decisions below.

## Source and license

Latest official HEAD verified on 2026-10-07: `3101c7d5072418e28b9008a6636bde82a006892c` from [OpenAI grade-school-math](https://github.com/openai/grade-school-math). The repository is archived; this is its latest available official revision, not newly published data. Downloaded only the pinned LICENSE, README and original train/test JSONL files, without executing upstream code. Preserved their hashes and the MIT copyright/license notice. Retain notice and cite Cobbe et al., *Training Verifiers to Solve Math Word Problems*, arXiv:2110.14168, 2021. Supervisor license/redistribution confirmation remains pending; no redistribution performed.

Source counts: 7,473 train and 1,319 official test records. Prepared pools: 5,224 train, 1,493 calibration, 756 pilot and 1,319 test. Pool size is not a pilot/main study sample-size decision. Training-side groups are assigned approximately 70/20/10 using seed 42 and a deterministic hash; official test stays reserved. Masked-number normalized templates stay within one split; development variants of official test groups would be excluded. Exact duplicate questions are collapsed with provenance, conflicting labels rejected. This snapshot has zero group overlap and no exclusions under those rules.

Grouping is conservative preprocessing, not proof of semantic independence. Manual near-duplicate/passage/variant grouping and pretraining contamination review remain. Official GSM8K test answers are publicly available; call this reserved public benchmark data, not an unseen/hidden test. Preparation parses labels for validation; no test model responses were generated, inspected or tuned against.

## Files and privacy

Raw snapshot is under `source/`, with SOURCE.json holding acquisition revision/date/hashes. `prepared/` holds public.json, labels.private.json, dataset.json, split_mapping.json, PREPARATION.json and LICENSE. Prepared JSON files use mode 0600, package directories mode 0700. Dataset folders are Git-ignored. All solutions/labels stay in raw/private inputs; public task prompts contain questions and the declared decimal-only response instruction. Never pass evaluator labels or full source solution records into the controller or publish them in traces. A real-live protocol/model pool is deliberately absent until evidence and spending are approved.

Receipts under this docs directory expose hashes, counts and synthetic golden cases only. The earlier local gsm8k-v1 draft is preserved, superseded before any execution by v2's explicit response convention and verification command. Do not silently update a selected/frozen revision.

## Scorer validation

Runtime scorer uses exact Decimal equality after a final `####` marker or a plain numeric answer. The marker's last occurrence wins. Supports signed decimal values and valid thousands separators. Rejects malformed separators, ambiguous prose/multiple numbers, fractions, units, scientific notation, NaN/infinity and non-ASCII digit forms. All systems receive a prompt explicitly requesting a decimal-only answer. This is a declared adaptation, not an exact reproduction of the official GSM8K scorer.

Found and fixed a separator bug: `1,2` previously became `12`; it is now rejected. An independently implemented manual parser with Fraction arithmetic agrees on 34 synthetic golden cases and all 8,792 source final labels. Regression tests include incorrect answers, fractions/units deliberately rejected, format boundaries, grouping, reproducible preparation, conflicts, tampering and no-overwrite behavior. Separate code by the same assistant is not independent reviewer sign-off. See NUMERIC_SCORER_VALIDATION.json; verify scope/fairness before freezing baselines.

## Commands

From `/Users/jubayer/Documents/Project/OpenFlow`:

```bash
.venv/bin/python -m pytest -q tests/test_benchmark_preparation.py
.venv/bin/python -m computeflow.research.benchmarks experiments/datasets/gsm8k-v2 --check-only
```

Expected: 41 tests pass; checker reports prepared_artifacts_reproduce=true, source_hashes_match=true, group_overlap_count=0 and provider_calls=0. The checker uses retained data and temporary refitting/preparation only. A code/scorer change deliberately causes version checks to fail; preserve originals and prepare a new reviewed revision.

To acquire the latest official source into a **new** package later (replace the example verification date with the actual date):

```bash
.venv/bin/python -m computeflow.research.benchmarks experiments/datasets/my-gsm8k-review --verified-on 2026-10-07
```

This resolves official HEAD and downloads pinned files. It refuses to overwrite existing packages and never calls models. Do not auto-refresh frozen study inputs.

## Remaining acceptance

Independent source/license/scorer sign-off, semantic/group contamination audit and source split review; select pilot/main subsets without touching test model results; justify workload scope and a second extraction family if retained by the study; complete published baseline adaptations, model/price snapshots and owner spend authorization before a real pilot. Pilot-derived feasibility/variance and domain-justified margin precede signed design freeze. No real pilot/main results, power or scientific advantages are claimed here.

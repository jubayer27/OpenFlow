# CF-003/024 baseline preparation — 2026-10-07

Status: SOURCES PINNED; ADAPTERS PENDING. This step prepares official source evidence and draft adaptation decisions. Zero published-method reproductions have run. No provider calls, embeddings, weights download, upstream installation/import/execution or paid spending occurred.

## Verified sources

Official Git HEADs were checked on 2026-10-07 and selected source/license/dependency files downloaded by exact commit. All three code licenses are Apache-2.0; originals and hashes are retained. Only 24 selected files were acquired for review, not complete installable repositories. Code license alone does not establish checkpoint, dataset or embedding-model permissions.

| Method | Latest repository HEAD verified | Latest paper version verified |
|---|---|---|
| [RouteLLM](https://github.com/lm-sys/RouteLLM) | 0b64fdafe049e596a3f5657c219329f24af24198 | [2406.18665v4](https://arxiv.org/abs/2406.18665v4) |
| [AutoMix](https://github.com/automix-llm/automix) | 531af3ee3c4e4f4a53da1ffbc91dec4d6bb73781 | [2310.12963v5](https://arxiv.org/abs/2310.12963v5) |
| [Cascade Routing](https://github.com/eth-sri/cascade-routing) | 1788b904a42aa586d555784be240b344868480d2 | [2410.10347v3](https://arxiv.org/abs/2410.10347v3) |

These match earlier candidate pins. Latest publication/repository dates do not automatically align: review method changes before claiming reproduction. Historical model IDs or prices in README examples are not the current study's verified model/price snapshots.

Retained package: `experiments/baseline-sources/published-v1`, Git-ignored. `SOURCE_RECEIPT.json` here records hashes and latest paper links; `ADAPTATIONS_DRAFT.json` records required algorithm components, artifacts, pending changes and fairness rules. All model mappings, fitted policies, thresholds, checkpoints and independent sign-off fields remain unset. No executable baseline entry was added to the study allowlist; naming a method in a manifest cannot make the runner execute it.

## Interface findings and adaptation requirements

- RouteLLM's `Router.route` selects the strong served model when its score is >= threshold. `MatrixFactorizationRouter` has an explicit scoring model pair, learned checkpoint and prompt embeddings, distinct from the served pair. Official MF code invokes remote embeddings; do not run its router as an allegedly free smoke test. Changing embeddings/checkpoint or using a heuristic score is an adaptation that needs validation. Select the real pair and authorize/account for every required call before integration; fit thresholds on development only.
- AutoMix source includes threshold and POMDP methods operating on verifier/development statistics. Full AutoMix needs its answer-verification/meta-verification policy, fitted observation/category distributions and specified prompts; our JSON-format check or a simple threshold is not a reproduction. Training/evaluation columns must be separated so held-out correctness is never a routing feature.
- CascadeRouter takes quality/cost estimators and expected-cost tradeoff strategies, with fitted lambda/gamma behavior, conditional model answers and answer selection. Expected average cost differs from our per-request reservation caps. Preserve the objective or explicitly document and test the bounded adaptation; do not silently grant extra provider calls or use a static cascade as the published method.

These are source-interface inspection findings. Full method/code/paper alignment, runnable environment locking, model-specific fit and independent review remain pending. Same public tasks, declared decimal-only scorer, permitted served pool, budget constraints and complete cost/latency accounting are required. Embeddings, verifiers, meta-verifiers, failures and retries count; development collection/training expense is reported separately.

## Verify offline

```bash
cd /Users/jubayer/Documents/Project/OpenFlow
.venv/bin/python -m pytest -q tests/test_baseline_sources.py
.venv/bin/python -m computeflow.research.baseline_sources experiments/baseline-sources/published-v1 --check-only
```

Expected: 8 tests pass, sources_verified=true, method_count=3, provider_calls=0, reproductions_completed=0 and SOURCES_PINNED_ADAPTERS_PENDING. The checker verifies fixed method identities, retained file/license hashes and accurate reproduction status without importing upstream code. Consistency is not independent authentication.

To acquire a new source revision later, use a new destination and the actual verification date:

```bash
.venv/bin/python -m computeflow.research.baseline_sources experiments/baseline-sources/my-source-review --verified-on 2026-10-07
```

Do not refresh a frozen study silently. Do not install upstream requirements over the application's existing lock; integrations need an isolated, reviewed environment or compatible locked optional dependency approach.

## Exact next work

After these source checks, select the real served model pair/pool under CF-004 and decide the checkpoint/embedding/verifier approach. Implement RouteLLM's reservation-backed adapter first with fake score/provider boundary tests; add AutoMix or Cascade Routing as the post-answer/resource-aware comparator after reviewed fit/artifact choices. Keep published methods distinct from local heuristics and enforce development-only tuning. Approve/pin code/paper/licenses/adaptations and the complete primary family before held-out main tests. No model spending is authorized by this source package.

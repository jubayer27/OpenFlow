# ComputeFlow confirmatory protocol candidate v0.2

Prepared 2026-10-15. **Unfrozen; no official-test inference is authorized by this draft.** Version 0.1 and its receipts remain historical records. This revision documents explicit non-thinking generation and repairs the degenerate static-router specification before development-policy or official-test outcomes are used to select its threshold.

## Models and generation

Use `nvidia/nemotron-3.5-lightning-30b-a3b` (medium slot) and `nvidia/nemotron-3-super-120b-a12b` (large slot), from the same configured NVIDIA connection. Pin `temperature=1.0`, `top_p=0.95`, `chat_template_kwargs.enable_thinking=false`, `stream=false`, output cap, exact model-ID equality, no tools/cache/seed/SDK retry, and 120-second HTTP timeout. Non-thinking is a new configuration, not a repaired continuation of v4/v5. Hosted aliases expose no immutable served-weight revision; preserve the dated model cards and returned ID, and disclose possible alias drift.

Official NVIDIA sources verified 2026-10-15: [Lightning build example](https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/build), [Super build example](https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b/build), and [NIM Lightning configuration guide](https://docs.nvidia.com/nim/large-language-models/2.0.10/get-started/advanced/get-started-nemotron-3.5-lightning.html). The four-call setting diagnostic completed with known usage and no reservation violations; it is service evidence only. It does not establish general reliability or benchmark accuracy.

Lightning's card identifies the checkpoint as `1.0-preview` (released 2026-08-11), under OpenMDW License Agreement v1.1. It remains a provisional research choice because the owner requested an accessible smaller/larger NVIDIA pair; availability and tier labels do not establish capability or stability. Super uses the NVIDIA Nemotron Open Model License. Preserve both dated cards and review their governing hosted-service/model terms before a confirmatory freeze. Do not describe the preview alias as a verified stable production model.

The owner confirmed on 2026-10-15 that free NVIDIA quota is available and the requests cannot incur paid charges. Preserve that attestation with zero USD authorization. It is not an audited bill or unlimited-quota guarantee. No OpenAI/Groq calls, monetary-savings claim, or energy claim.

## Disjoint development and policy selection

V6 allocates previously unused tasks exclusively from original GSM8K train: 40 fitting tasks, 40 calibration tasks, and 100 held-out development-policy tasks. Train/calibration each include 30 easy and 10 medium feature-bucket tasks; no hard feature-bucket tasks exist in the inspected train pool. Sample the 100 policy-evaluation tasks without replacement from the remaining unallocated source-train pool, using seed 20261015. Store exact IDs, allocation and prompt/label/scorer hashes. Do not combine interrupted panels or use official-test outcomes.

Collect the 80 fitting/calibration tasks at two models × caps `{512,2048}` (320 requests). Fit the existing empirical-conditional estimator only on those observations. Freeze its exact hash before evaluating the 100 development tasks. The initial per-cell support minimum is 10 train and 10 calibration tasks; report unsupported conditional cells and the policy's abstentions. Do not choose models/caps/margin after inspecting official-test outcomes.

Estimate paired discordance with **new independent provider calls for each development policy**, ComputeFlow and the static router. Replaying the same factorial-panel response for both policies can underestimate discordance when the policies choose the same action; it is not accepted for sample-size planning. The development selection lock is explicitly separate from a confirmatory freeze. Development evidence cannot pass the main-result claim analyzer.

## Matched confirmatory systems

All arms use identical question/instruction text, provider/account, sampling settings, parser, randomized task/system ordering, no tools/cache, and the same 8,192-token reservation envelope. Set a 300-second per-task wall deadline to permit at most two 120-second HTTP attempts plus local overhead. One worker; at least four seconds between action starts. Record the source, exact executable policy configurations and their hashes.

1. Fixed Lightning: medium model only, cap 2,048, one call.
2. Fixed Super: large model only, cap 2,048, one call.
3. Static feature router: `small_threshold=0`, `large_threshold=0.2415`; choose medium below the threshold and large at/above it, cap 2,048, one call. The threshold is the median training-prompt difficulty, selected without outcomes. The previous threshold 0.7 produced no large-model routes in the inspected source-train pool and is excluded as a degenerate primary control.
4. Simple cascade: Lightning cap 512, escalate once to Super cap 2,048 after truncation only. A provider error stops the study rather than initiating another call; this reconciles the cascade with the global error-stop rule. No correctness-label access or learned verifier.
5. ComputeFlow: two models × caps `{512,2048}`, frozen conditional quality artifact, lower-quality estimate minus `0.1 × reserved_tokens/1000`, minimum predicted gain 0.01, at most two calls, no external tools. Report unsupported estimates separately and do not call them calibrated evidence.

Fixed/static policies get one-call constraints even though the common resource envelope permits up to two for adaptive/cascade arms. Baseline implementations are local controls, not reproductions of RouteLLM, AutoMix, FrugalGPT, or Cascade Routing. A publication's novelty/strong-baseline scope still requires review and either reproducible adaptations or a documented, justified scope restriction before official-test evaluation.

## Confirmatory data and power

Reserve all 1,319 official public GSM8K test tasks at source revision `3101c7d5072418e28b9008a6636bde82a006892c`:

- Sorted test-ID digest: `84165ea91d24d823494439eb40a22d09de045941a4a6a824d5d673423d4b6909`.
- Prepared public-file SHA256: `2b5c217d5e2f85c907ae0859b8e14bb5523a84765a54960a4658e9bd94b2fdd1`.
- Evaluator-label SHA256: `e6c061e3cfe11407fd4fa3cf30fe4fd0ee9650a9f7f20f93e1c24cf3c83ad0d7`.
- Manifest SHA256: `85e4fc522390cf6ef9f05f0f7abf5a21e9ccc66e4f1d3cf5df89ada909f59991`.

Labels are publicly available source answers, kept outside runtime/controller inputs. Do not describe the benchmark as hidden or guarantee absence of pretraining contamination. Independent split/semantic-overlap, licence and scorer review remains required.

Primary contrast: ComputeFlow minus static-router binary task success. Provisional non-inferiority margin δ=0.05, one-sided alpha=0.025, target power=0.90, planning alternative true mean difference zero. Let q be the fresh paired development discordance rate and q_U its one-sided 95% Wilson upper bound. Approximate required sample size:

`N = ceil((z_0.975 + z_0.90)^2 × q_U / δ^2)`.

GSM8K meets this approximation only if `N <= 1319` (roughly q_U <=0.314). The approximation and the application relevance of a five-point margin need independent methods review. An unfavorable development mean effect must be reported; a planning alternative of zero does not establish it. Close the gate only after complete paired development data and a documented review. If N is larger, select/license-check/scorer-validate a second suitable benchmark and freeze its IDs, mixture weights and stratified analysis before any official-test call; otherwise report the main evaluation as underpowered and do not claim the approved target was met.

## Analysis and failures

Use strict declared decimal final-answer equality after execution. Failed/truncated/timed-out/abstained/unparsable outputs and unknown-usage calls score zero in the scheduled-task denominator. Preserve raw finish/error categories. Report success, completion coverage, provider input/output/reasoning/total tokens (never double-count reasoning), unknown-usage count/fraction, p50/p95 end-to-end latency, dispatch time including start pacing, controller overhead, calls and reservation violations.

For the primary quality contrast, use a two-sided 95% task-paired percentile bootstrap interval, 20,000 seeded task resamples keeping repeats together. Its lower endpoint is the one-sided 97.5% bound; non-inferiority requires it strictly above -0.05. Only after this passes assess the paired token difference with a two-sided 95% interval, requiring the upper endpoint below zero. The sequence is the prespecified confirmatory family; fixed-model/cascade comparisons are descriptive. Resolve interval operating characteristics and any extra budget-arm multiplicity with the methods reviewer before freeze.

Unknown provider usage is never zero or imputed. Any unknown usage in a primary arm suppresses its token effect estimate/claim. Stop the entire collection immediately on any provider error, timeout, malformed response, model substitution, unknown usage, or reservation violation. No automatic retry or uncertain-action redispatch. Preserve all settled and unresolved admissions. An interrupted grid is not a completed matched evaluation; do not restart a revised study after reviewing partial official-test effects without documenting the selection risk and a new design.

## Freeze receipt and open gates

Before dispatching official tests, the executable receipt must bind: complete development manifests and paired results; fitted artifact; power decision; exact model/settings and baseline configs; source/analysis/scorer and orchestration-script hashes; dependency locks; task/prompt/label hashes; dated official model-card snapshots; redacted connection metadata; and named independent review decisions for scorer/licence/method/statistics. A textual `power_decision`, boolean `frozen=true`, or this candidate's own hash does not close those gates.

As of preparation, collection v6 is in progress. Fit, paired variability, sample-size closure, immutable alias revisions, published-method scope, and independent review remain unresolved. The owner account attestation is now recorded. No official-test calls have been made. The chat UI is the next product phase and does not change this study's scientific readiness.

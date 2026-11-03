# ComputeFlow confirmatory study protocol — candidate lock

**Status: protocol specification prepared; confirmatory freeze is blocked. No live official-test inference has been run.** This file fixes the planned analysis and execution rules before model outcomes on the official GSM8K test split. It is not evidence of independent review, and it cannot authorize test dispatch until the development/power gate below is closed and the frozen receipt is sealed.

## Research question and systems

On each of the same public GSM8K test questions, does the calibrated ComputeFlow policy preserve task success within a five-percentage-point non-inferiority margin against the prespecified static difficulty router, while reducing NVIDIA-provider-reported total tokens per scheduled task? The margin is a provisional author decision requiring independent methods review before submission. No dollar-savings or energy claim is allowed.

The model IDs are `nvidia/nemotron-3.5-lightning-30b-a3b` (Lightning, medium tier) and `nvidia/nemotron-3-super-120b-a12b` (Super, large tier). NVIDIA's current official model cards recommend `temperature=1.0` and `top_p=0.95`; the adapter pins both, uses nonstreaming chat, and leaves the models' default reasoning mode enabled. No generation seed is exposed, and NVIDIA does not provide an immutable served-weight revision in this configuration. Record the returned model ID for every response; a mismatch stops collection. The exact hosted alias and model-card URLs are pinned, but silent weight changes under an unchanged alias remain a limitation.

The matched systems are:

1. **Fixed Lightning:** Lightning, output cap 2,048, one call.
2. **Fixed Super:** Super, output cap 2,048, one call.
3. **Static router:** the frozen rules-v0 task profile and 0.7 large-tier threshold; Lightning below the threshold and Super at/above it, cap 2,048, one call, no result-based replanning.
4. **Simple cascade:** Lightning at cap 512; escalate once to Super at cap 2,048 only after provider error or output truncation. It cannot inspect correctness labels or use a learned verifier.
5. **ComputeFlow:** frozen empirical-conditional quality artifact fitted only on disjoint train/calibration observations; actions are the two model IDs × caps `{512, 2048}`; selection maximizes the calibrated lower quality estimate minus `0.1 × reserved_tokens/1000`; minimum predicted gain is `0.01`; at most two model calls and 8,192 reserved total tokens per task; no external tools. The final answer is independently scored after execution.

All arms use the same input prompt, task order randomization, provider, account, adapter, response parser, no cache, no tools, per-task 120-second wall deadline, and no automatic retry. The declared output cap is an upper bound, not a promise that every model returns a final answer.

## Data and power gate

The confirmatory set is all 1,319 records in the prepared official GSM8K test split at source revision `3101c7d5072418e28b9008a6636bde82a006892c`. Its task-ID list digest is `84165ea91d24d823494439eb40a22d09de045941a4a6a824d5d673423d4b6909`; public source file digest is `2b5c217d5e2f85c907ae0859b8e14bb5523a84765a54960a4658e9bd94b2fdd1`; evaluator-label file digest is `e6c061e3cfe11407fd4fa3cf30fe4fd0ee9650a9f7f20f93e1c24cf3c83ad0d7`; manifest digest is `85e4fc522390cf6ef9f05f0f7abf5a21e9ccc66e4f1d3cf5df89ada909f59991`. The labels are public benchmark answers; they must remain outside prompts and controller traces. The test-set source/license/scorer still need independent review.

The primary outcome is binary exact-match success under the declared decimal-only answer format. Failed, timed-out, truncated, abstained, or unparsable scheduled outputs score zero. The primary contrast is paired ComputeFlow minus static-router task success. Set one-sided `alpha=0.025`, target power `0.90`, and non-inferiority margin `delta=0.05`. Estimate the paired discordance probability `q=P(Y_CF != Y_static)` only on the untouched-in-confirmatory-test development split. Use the one-sided 95% Wilson upper bound `q_U` for planning and the conservative matched-binary approximation

\[
n = \left\lceil \frac{(z_{0.975}+z_{0.90})^2 q_U}{\delta^2} \right\rceil.
\]

For these constants, GSM8K's 1,319 tasks meet the target only if `q_U ≤ 0.314` (rounded). If the threshold is exceeded, **do not evaluate GSM8K**: select, license-check, scorer-validate, hash, and add a second suitable benchmark, then issue a new frozen protocol with all task IDs and a stratified analysis before any confirmatory call. If a suitable second benchmark cannot be reviewed and frozen, the main result is explicitly underpowered/inconclusive. This planning approximation is not a substitute for independent statistical review. The planned NVIDIA development panel v4/v5 stopped after endpoint failures and cannot estimate `q_U`; therefore the gate is currently open.

## Scoring, outcomes, intervals, and reporting

The evaluator runs only after a task execution terminates. It scores the final decimal number using exact `Decimal` equality against the prepared label. Reasoning text, provider validity signals, controller quality estimates, and final answers are never given the hidden label. A separately verified scorer version and hash must be included in the eventual freeze receipt.

For the primary non-inferiority contrast, use a two-sided 95% task-paired percentile bootstrap interval; its lower endpoint is the one-sided 97.5% bound. Resample task IDs and all arm observations together with 20,000 fixed-seed draws. Non-inferiority requires the lower bound to exceed `-0.05`. The resource claim is tested only after non-inferiority passes; use the paired two-sided 95% bootstrap interval for ComputeFlow minus static-router provider-reported total tokens, requiring the upper endpoint below zero. Report the full point estimates and intervals even when the gate fails. Secondary contrasts against fixed Lightning, fixed Super, and the simple cascade are paired and descriptive; no inferential claims are made from those intervals and no source-paper headline numbers are treated as matched baselines.

Report per system: scheduled task success, completed coverage, conditional success, exact failures by category, provider-reported input/output/total/reasoning tokens, count and fraction with unknown usage, p50/p95 end-to-end latency, p50/p95 dispatch duration (including fixed inter-start pacing), controller overhead, action/model-call count, reservation violations, and model-ID mismatches. Report provider cash cost only if a dated auditable invoice/price record is available; otherwise show `not measured`. Unknown token usage is never zero. The all-task success analysis retains unknown-usage requests as failures. If any task has unknown usage in either primary arm, report the token analysis as incomplete and make no token-efficiency claim; do not impute missing tokens. If unknown usage occurs in any arm, retain the failure and unknown resource record and stop all remaining collection; no automatic retry and no re-dispatch of an uncertain admission.

## Dispatch, stop, and version rules

Before test dispatch, seal hashes for this protocol, development dataset/labels/scorer, fitted quality artifact, model descriptors, official model-card snapshots, source files, lockfiles, baseline policy configs, official-test task IDs/public data/labels, analysis code, and endpoint connection metadata with all credential fields excluded. Use one worker and at least four seconds between starts. One HTTP attempt is allowed per scheduled action. Stop immediately on any provider error, timeout, unknown usage, model substitution, malformed provider response, or a local reservation violation. Keep the request in the denominator, record unresolved usage as unknown, and do not resume that task. An incomplete confirmatory grid is not a result; any new attempt requires a new protocol version and review before test outcomes are accessed.

No official-test responses are currently present in the project evidence. Existing 78 test-split rows are synthetic pipeline checks only. The exact API compatibility adapter source digest at preparation is recorded in the sealed protocol receipt; it must be regenerated after any implementation or analysis change.

## Unresolved prerequisites (freeze blocked)

- A complete disjoint development collection and fitted/calibrated two-model artifact.
- Paired development outcomes and a closed power gate; the current v4 and v5 attempts each stopped after two calls, with one Lightning timeout and unknown usage.
- Independent scorer, split/contamination, license, model-settings, and statistical review.
- Confirmation in the NVIDIA account that remaining trial quota and billing behavior are bounded; the hosted service is a limited trial and may be throttled or have account-specific limits.
- Final exact development artifact hash and its direct linkage in the executable `ResearchProtocol`.

Until these are resolved, `frozen=false`, the protocol is reviewable but not executable, and no official-test model call is permitted.

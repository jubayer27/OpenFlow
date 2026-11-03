# Independent review request — ComputeFlow protocol v0.2

Prepared 2026-10-15. No reviewer has signed this packet. This document does not grant permission for external messages or official-test dispatch.

Please review the exact SHA256-identified revision of `CONFIRMATORY_PROTOCOL_v0.2.md`, the subsequent completed development receipts (when available), the source archive and scorer. The author is Md Jubayer Islam, a Software Engineering student at Universiti Teknologi Malaysia. No journal has been selected.

## Decisions requiring review

1. **Benchmark/scorer:** Is the declared decimal-only final-answer task appropriate? Verify independent golden cases, the external evaluator boundary, source-train development allocation, public official-test labels, licence/attribution, exact/template overlap and semantic/pretraining-contamination limitations. A format failure scores zero; do not quietly repair model outputs after scoring.
2. **Method/controls:** Check exact Lightning/Super mapping, requested non-thinking mode and generation limits. Verify the static threshold was selected using training features before outcomes, the cascade really uses 512 then 2,048 tokens, and the global provider-error stop is consistent across arms. Decide whether local controls support the intended contribution or require published-method adapters before final evaluation. No reproduction is currently claimed.
3. **Quality support:** Inspect calibration-cell counts, uncertainty assumptions, unsupported cells, confidence-bound use, routing decisions and held-out calibration. The cell intervals are not simultaneous guarantees and selection can affect their interpretation.
4. **Statistics/power:** Is a five-percentage-point non-inferiority margin practically defensible? Review the fresh independently sampled paired development discordance and variance. Assess the one-sided Wilson planning bound, zero-difference planning alternative, power approximation, task independence, bootstrap coverage and sequential quality/token claim rule. Choose the final sample size/benchmark mixture before official-test inference.
5. **Failures/resources:** Verify all admissions and terminal failures remain in accounting, no uncertain request was redispatched, unknown usage is suppressed rather than imputed, and reservations/latency/controller overhead are measured consistently. Token use is not dollars, energy or GPU compute. Review repeated failed development attempts as disclosed feasibility history.
6. **Reproducibility:** Check source and orchestration-script hashes, dependency locks, exact task IDs/prompts/label/scorer hashes, fitted artifact, model-card snapshots, immutable policy configs and connection metadata with credential fields excluded. Hosted aliases can silently change; no immutable served-weight claim is available.

## Signed decision record

Each reviewer should supply name, affiliation, review date, relevant scope/expertise, conflicts, exact protocol/paper/source/data/artifact hashes reviewed, decision for each applicable item (`approve`, `revise`, `reject`), and conditions. An approval with requested changes must be resolved against a new exact revision before the freeze receipt is sealed. The author/assistant's own checks do not count as independent reviewer approval.

Keep the main results unavailable until these decisions, the complete development/power gate, and the final executable protocol are fixed. If the reviewer changes the margin, models, scorer, primary comparator, data mixture or analysis, issue a new protocol revision and repeat affected development work rather than treating the old receipt as a freeze.

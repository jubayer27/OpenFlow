# CF-050 — Paired gain research prototype

Verified 2026-11-03 (Asia/Kuala_Lumpur). Exact versioned official sources, publication dates, licenses and SHA-256 receipts: `CF050_METHOD_SOURCES_2026-11-03.json`. Public snapshots remain under ignored `experiments/model-snapshots/cf050-method-review-2026-11-03/`. This is a focused review of two preprints, not exhaustive novelty clearance.

## Closest methods and overlap

**[Signed Rescue Routing v1](https://arxiv.org/html/2609.07786v1)** (2026-09-07, CC BY 4.0). Reviewed formulation/proof, Sections 5–8, experimental setup and failure discussion. Sections 5.1–5.4 learn rescue and harm with two weighted-loss classifiers, using source-side features, then subtract predictions. Its fixed-budget top-k result assumes uniform escalation cost; a cost-sensitive extension is discussed. The reported multiple-choice experiment uses small-model logits and paired outcomes. Our hosted generative path lacks that feature interface; empirical feature cells, separate train/calibration support and remaining-reservation penalties are explicit adaptations. Signed gain itself is established. Official abstract and HTML disagree: the abstract retains TBD empirical values and differing author metadata, while HTML has numeric results. Preserve both; no results are treated as independently verified. No author implementation link was found in the reviewed official pages or targeted search; absence elsewhere is not established. No code or weights reused.

**[SCRouter v2](https://arxiv.org/html/2610.18566v2)** (2026-10-15, CC BY 4.0). Reviewed Sections 3–6 and benchmark appendix. It predicts a completion distribution with censored observations, mixes completed/truncated quality surfaces, and scores model-budget actions with query-specific utility/security weights and expected cost. The setup uses a complete action grid, grouped splits and a shared price table. This overlaps joint model/token selection and truncation awareness; these are not new contributions here. Our prototype uses a public previous-action signal and a conservative incremental reservation objective, rather than implementing its neural surfaces/security probe. The review does not establish an absence of related sequential work. No author implementation link found in reviewed official sources/search; upstream code/data/checkpoint licenses remain unverified. Paper license does not authorize reuse of every underlying dataset/model. No claimed performance adopted or reproduction attempted.

## Protocol and delivered implementation

`research-review/PAIRED_GAIN_DEVELOPMENT_v0.1.md` records development-only decisions before fitting/replay of any real data. Visible-final handling and opaque overlap hashes were clarified during synthetic harness construction; this is not a confirmatory registration or external sign-off.

- `computeflow/research/paired_gain.py`: typed complete-panel observations; strict split/group/action validation; aggregate four-outcome cells; coherent smoothed rescue/harm means; simultaneous calibration-frequency bounds under the stated assumptions; exact feasible-action selection. Gain stays separate from absolute correctness fields. Unknown source usage, provider errors, missing support and insufficient budgets stop continuation.
- `computeflow/research/gain_replay.py`: provider-free, one-continuation replay against keep-source, existing conditional-success and mean-gain arms. Every simulated action is reserved/settled through the existing ledger before consuming its saved observation. Reports paired bootstrap intervals, Brier diagnostics, coverage, all-task success, escalation, rescue/harm, known-token subtotals, null unknown totals, retained uncertain reservations and violations. No historical reservation or causal claim.
- Production controller, default routing, model pool, fitted artifacts, original study bundles and dependency locks are unchanged. This prototype has no provider execution API. It has been exercised only on synthetic fixtures; it is not a learned general-chat router.

Fitting rejects incomplete panels rather than silently dropping unavailable destinations. This makes sparse real collections unusable until their missingness/provenance is resolved. Source/destination responses must be independent same-prompt replacements; answer-conditioned editing requires a different collection. Stop-state cells are not shared with length/error cells. Conservative bounds can stop all actions on small calibration sets; this is intentional and must be reported rather than tuned away on replay data. Hashes reject exact task/group identity overlap but do not prove semantic independence or anonymize data.

## Reproduce offline acceptance

From the repository root:

```sh
PYTHONPATH=. .venv/bin/pytest -q tests/test_paired_gain.py
PYTHONPATH=. .venv/bin/python -m computeflow.research.gain_replay --synthetic-demo /tmp/cf050-new-replay.json
```

The demo destination must not already exist. The final synthetic acceptance report is `CF050_SYNTHETIC_REPLAY_2026-11-03_v2.json`; the first harness report is preserved separately. The synthetic continuation arms make identical decisions in that fixture, so it establishes no advantage over the comparator. Synthetic fixtures are locally authored for engineering acceptance, with no third-party dataset copied. No inference, embedding, judge or provider metadata requests occur. Public source downloads are distinct from provider inference. Do not treat fixture counts, narrow synthetic bootstrap intervals or selection timings as research performance evidence.

## Exact next task

CF-050: independently review this estimator/protocol and inspect **metadata only** for a provenance-verified, complete development panel; explicitly map its split/group/score/usage semantics into this stricter schema in a new receipt. Resolve unknown-usage admissions before any new hosted collection. Predeclare any real replay revision before evaluating it, include missing-support/unknown-usage denominators, and retain the conditional-success comparator. No official-test access or production activation until separate evaluation/review gates pass. CF-003 full broader overlap review and published-baseline reproduction remain open; novelty is unestablished.

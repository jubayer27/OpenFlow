"""Build the v0.74 paper and protocol evidence package without test results."""
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.73")
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.74")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    if OUT.exists():
        raise FileExistsError(f"Preserve existing paper package: {OUT}")
    shutil.copytree(BASE, OUT)
    paper = BASE / "COMPUTEFLOW_PAPER_v0.73.md"
    source = paper.read_text()
    old_callout = "**Revision v0.73 — prepared for independent methods/evidence review (not journal-submission ready).** Updated 2026-10-14. Venue-neutral Q2-journal draft; indexing system, category, journal and author contact details remain unselected. This revision preserves the ten-task pilot and interrupted panel, adds a low-volume NVIDIA endpoint diagnostic, and proposes a narrower NVIDIA-only evaluation using Nemotron 3.5 Lightning and Nemotron 3 Super. The diagnostic found one GPT-OSS timeout, one Lightning output-cap exhaustion, one successful Lightning response at a larger cap, and one correct Super response. These arithmetic checks are not benchmark results. No paid OpenAI or Groq calls were made. The independent reviewer must approve the benchmark/scorer, comparator, quality margin, power analysis, endpoint protocol and baseline scope before any confirmatory collection is frozen. Main results remain pending."
    new_callout = "**Revision v0.74 — protocol and development failure update (not journal-submission ready).** Updated 2026-10-14. Venue-neutral Q2-journal draft; the indexing system, journal, department, and corresponding-author details remain unselected. This revision adds two clean, disjoint NVIDIA development attempts and a hashed confirmatory-protocol candidate. Both attempts stopped after the first Lightning timeout with unknown usage; Super returned two responses with known usage. The 720-call development matrix did not complete, so no two-model calibration, paired variability estimate, or power decision is available. No official-test inference or paid API call was made. The protocol remains explicitly unfrozen and non-executable pending provider viability, development data, the power gate, account quota review, and independent methods/scorer review."
    if source.count(old_callout) != 1:
        raise ValueError("v0.73 revision callout changed; inspect before building v0.74")
    source = source.replace(old_callout, new_callout, 1)

    old_abstract = ("A completed ten-task provider pilot and a two-task NVIDIA model-pool regression now provide descriptive task-success, token and latency observations. They are too small and were not preceded by a confirmatory freeze. A later 100-task response-panel attempt stopped after repeated provider response/transport errors and several unsettled admissions; it contributes no quality result. The manuscript therefore reports pilot values separately and retains **MAIN RESULTS REQUIRED**: a powered, independently reviewed, frozen held-out comparison with paired quality/resource effects and uncertainty.")
    new_abstract = ("The earlier ten-task pilot and two-task regression remain descriptive and underpowered. A new 720-call NVIDIA development matrix was prepared on disjoint GSM8K training tasks but both collection attempts stopped after a Lightning timeout with usage unknown; each yielded only one Super response with known usage. These attempts cannot fit or calibrate the controller, estimate paired variability, or support a power decision. A confirmatory protocol candidate now pins the test-task hash, models, settings, matched fixed/router/cascade baselines, outcomes, intervals, failure handling, and a conditional sample-size gate. It is deliberately not frozen or executable because development, account-quota, and independent-review prerequisites remain open. No official-test model response was generated. The paper makes no empirical superiority, token-efficiency, or cash-savings claim and retains **MAIN RESULTS REQUIRED**.")
    if source.count(old_abstract) != 1:
        raise ValueError("v0.73 abstract evidence paragraph changed; inspect before building")
    source = source.replace(old_abstract, new_abstract, 1)

    start = source.index("## D. NVIDIA endpoint diagnosis and proposed confirmatory design")
    end = source.index("## E. Figures and Their Evidence Scope", start)
    section = r'''## D. NVIDIA service diagnosis, clean development attempts, and protocol status

The earlier 100-task panel remains interrupted and excluded. Its generic transport errors are not retrospectively attributable to a specific HTTP status. The four one-off arithmetic diagnostics from 2026-10-14 remain service smokes, not task-performance evidence (Table V). Current NVIDIA model cards still list free hosted endpoints and recommend `temperature=1.0`, `top_p=0.95`; these settings are now explicit in the adapter. NVIDIA describes the hosted catalog as trial access with variable request limits and possible extended wait under load ([NIM FAQ](https://docs.api.nvidia.com/nim/docs/product), [API trial terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf)). Account-specific remaining credits and post-trial billing status were not verified.

**TABLE VI. Clean development collection attempts; incomplete and not inferential.** Each attempt selected a new, disjoint allocation from the GSM8K training partition, outside all prior task allocations and outside the official test split. The planned matrix was 40 train + 40 calibration + 100 held-out development tasks × two NVIDIA models × two output caps (512 and 2,048), totaling 720 calls per version. The no-retry collector halted on the first unknown-usage result.

| Version | Calls admitted | Super responses | Lightning responses | Result |
|---|---:|---|---|---|
| v4, 30-s HTTP timeout | 2 | 1 completed; usage known | 1 provider timeout; usage unknown | Halted; no fit, calibration, or paired development estimate. |
| v5, 90-s HTTP timeout | 2 | 1 completed; usage known | 1 provider timeout; usage unknown | Halted; no fit, calibration, or paired development estimate. |

The Super responses reported 203 and 214 total provider tokens. Neither response is included as a model-quality estimate. The Lightning timeouts are failures with unknown resource usage, not zero-token observations. v4 and v5 use different task IDs; no uncertain action was retried. No API key or benchmark answer is included in the public failure receipt. The planned 720-action matrix remains incomplete, and these four observations cannot support fitted quality cells or sample-size inference.

**Confirmatory protocol candidate.** The prepared official GSM8K test split has 1,319 tasks, source revision `3101c7d5072418e28b9008a6636bde82a006892c`, and sorted test-task-ID digest `84165ea91d24d823494439eb40a22d09de045941a4a6a824d5d673423d4b6909`. Its labels are public benchmark answers and remain evaluator-only. The candidate fixes five matched systems: fixed Lightning (2,048 cap); fixed Super (2,048); the rules-v0 static difficulty router (2,048); a Lightning-512-to-Super-2,048 cascade triggered only by provider error/truncation; and ComputeFlow using a development-fitted conditional quality artifact over both models and `{512, 2048}` actions. The common per-task envelope allows at most two calls, 8,192 reserved tokens, and a 120-s deadline. NVIDIA sampling is pinned to temperature 1.0, top-p 0.95, nonstreaming, provider-default reasoning mode, no seed, tools, cache, or automatic retry. The hosted model aliases do not expose immutable weight revisions.

The primary contrast is paired task success for ComputeFlow versus the static router. A provisional author-set non-inferiority margin is 5 percentage points, with one-sided alpha 0.025 and 90% power. From the complete, untouched-in-confirmatory-test development set, estimate discordance `q=P(Y_CF != Y_static)` and its one-sided 95% Wilson upper bound `q_U`; plan with `n = ceil(((1.96 + 1.282)^2 × q_U) / 0.05^2)`.

At these settings, 1,319 tasks meet the approximation only when `q_U ≤ 0.314`. If it is larger, a second licensed and scorer-validated benchmark must be added and hashed in a new protocol before any evaluation call. The dev attempt failed, so `q_U` and required sample size are unavailable. The five-percentage-point margin and approximation need independent methods approval.

Task success uses strict decimal exact match; provider errors, timeout, truncation, abstention, and parse failure score zero in the scheduled-task denominator. Unknown provider usage remains unknown and cannot be presented as zero. The primary quality interval is a two-sided 95% task-paired bootstrap interval (20,000 fixed-seed resamples); its lower endpoint is the one-sided 97.5% bound and must exceed `-0.05`. Only if quality is non-inferior is resource efficiency tested using the paired two-sided 95% interval for provider-reported total tokens, whose upper endpoint must be below zero. Unknown-usage calls are retained as quality failures; if any task in either primary arm has unknown usage, token efficiency is inconclusive and no values are imputed. Fixed-model and cascade contrasts are descriptive only. Report coverage, failures, tokens, latency, dispatch duration including start pacing, controller overhead, calls, reservation violations, and unknown usage. Cash cost is `not measured` absent an auditable bill. Stop on any provider error, timeout, unknown usage, model substitution, malformed response, or reservation violation; no retries or uncertain redispatch.

**Status: not frozen and not executable.** The exact public test-task digest and rule set are recorded in `docs/research-review/CONFIRMATORY_PROTOCOL_v0.1.md`, but the fitted artifact hash, completed development estimate, closed power branch, account quota/billing evidence, and independent dataset/scorer/statistical review are missing. No live official-test outcome has been collected. All 78 test-split observations elsewhere in the repository are synthetic pipeline fixtures only. The candidate lock is therefore not a confirmatory preregistration or evidence of submission readiness.

**Diagnostic limitation.** The NVIDIA diagnostics and development interruptions document current endpoint behavior only. They do not establish persistent provider unavailability, model quality, relative accuracy, routing benefit, token savings, or price.

'''
    source = source[:start] + section + source[end:]

    old_figure = "**Figure 4. Paired claim rule.** A schematic shows quality non-inferiority, lower cost and evidence gates. It contains no real effect sizes. Unknown costs, incomplete grids and unauthenticated provenance prevent support.\n\n![Figure 4](figures/04-claim-gate.png)"
    new_figure = "**Figure 4. Paired claim rule.** A schematic shows quality non-inferiority, lower provider-token use, and evidence gates. It contains no test-set effects. The incomplete development grid makes the current study inconclusive.\n\n![Figure 4](figures/04-token-claim-gate-v074.png)"
    if source.count(old_figure) != 1:
        raise ValueError("v0.73 claim-gate caption changed; inspect before building v0.74")
    source = source.replace(old_figure, new_figure, 1)
    source = source.replace(
        "In the NVIDIA development protocol \\(\\lambda_c=0\\) because the advertised trial cash rate was locally set to zero, and \\(\\lambda_t=0.1\\); therefore that pilot cannot measure or establish dollar savings.",
        "For the NVIDIA candidate, the controller's declared objective is conditional quality minus a provider-token reservation penalty; the locally configured zero trial price is not evidence of zero billing or savings.")
    source = source.replace("quality–cost score", "quality–token score")
    source = source.replace("paired quality and cost effects", "paired quality and provider-token effects")
    source = source.replace("Generate quality–cost and quality–latency figures", "Generate quality–token and quality–latency figures")

    old_conclusion = "ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and an independent evaluator. The ten-task development pilot, two-task regression, and four one-off NVIDIA endpoint diagnostics establish only limited software/service behavior. The larger panel interruption leaves the learned-policy comparison untested. No empirical superiority, matched-quality savings, calibration or causal benefit from escalation is established. This revision is organized for an independent methods and evidence review, not journal submission. A submission-ready empirical conclusion requires a reviewed scorer and dataset, reviewer-approved margin and power plan, a frozen held-out study, credible matched baselines, and reproducible results from complete run artifacts."
    new_conclusion = "ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and a separate evaluator. The ten-task pilot, two-task regression, four one-off service diagnostics, and four calls across two interrupted development attempts establish only limited feasibility and service behavior. They do not fit the policy or estimate paired variability. No official test responses were generated, and no empirical superiority, calibration, causal benefit, token efficiency, or cash savings are established. The confirmatory protocol candidate is useful for review but remains unfrozen and cannot be executed until a complete disjoint development study, power gate, account usage/billing check, and independent scorer/method review are complete. This manuscript is not journal-submission ready."
    if source.count(old_conclusion) != 1:
        raise ValueError("v0.73 conclusion evidence paragraph changed; inspect before building")
    source = source.replace(old_conclusion, new_conclusion, 1)

    paper_out = OUT / "COMPUTEFLOW_PAPER_v0.74.md"
    paper_out.write_text(source)
    (ROOT / "docs/paper/COMPUTEFLOW_PAPER_v0.74.md").write_text(source)
    shutil.copy2(ROOT / "docs/paper/figures/04-token-claim-gate-v074.png",
                 OUT / "figures/04-token-claim-gate-v074.png")
    protocol = ROOT / "docs/research-review/CONFIRMATORY_PROTOCOL_v0.1.md"
    evidence = OUT / "evidence/confirmatory"
    evidence.mkdir(parents=True)
    shutil.copy2(protocol, evidence / protocol.name)
    dev = OUT / "evidence/development-stop"
    dev.mkdir(parents=True)
    receipt = {
        "version": "nvidia-development-stop-v4-v5",
        "prepared_on": "2026-10-14",
        "planned_calls_per_version": 720,
        "versions": {
            "v4": {"http_timeout_seconds": 30, "calls": 2, "super_known_usage": 1,
                   "lightning_timeout_unknown_usage": 1, "status": "halted"},
            "v5": {"http_timeout_seconds": 90, "calls": 2, "super_known_usage": 1,
                   "lightning_timeout_unknown_usage": 1, "status": "halted"}},
        "task_ids_disjoint_between_attempts": True,
        "official_test_calls": 0,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "nvidia_invoice_or_remaining_trial_quota_verified": False,
        "inferential_results": False,
        "policy_fit_or_calibration": False,
        "notice": "Service availability observations only. Unknown usage is not zero; no automatic retry.",
    }
    (dev / "DEVELOPMENT_STOP_RECEIPT.json").write_text(json.dumps(receipt, indent=2) + "\n")
    review = """# ComputeFlow v0.74 — independent review packet

**Status: prepared for independent review; not frozen and not submission-ready.**

The current development attempt stopped because NVIDIA Nemotron 3.5 Lightning returned an unknown-usage timeout at both 30 seconds and 90 seconds, while Nemotron 3 Super returned two small responses with known usage. Each attempt used new GSM8K training tasks and stopped on first unknown usage. This is not enough data to fit the controller or calculate power. The official test was not run. More attempts against the hosted service require the owner to confirm NVIDIA account trial quota/billing status; the local price snapshot alone is not a cash-spend cap.

Please review `evidence/confirmatory/CONFIRMATORY_PROTOCOL_v0.1.md` and report:

1. Whether the GSM8K source split, public-label treatment, license, grouping, and decimal scorer are appropriate.
2. Whether the fixed/static/cascade baselines and model settings are fair and fully reproducible.
3. Whether the 5-point non-inferiority margin, paired-discordance planning approximation, bootstrap intervals, and multiplicity handling are statistically acceptable.
4. Whether NVIDIA hosted trial usage can safely support this study, or whether local/self-hosted inference or a different preapproved provider is needed.
5. Whether the paper narrows its contribution sufficiently relative to published adaptive-compute and routing work.

The paper retains all prior pilot results with their limits. The new attempt receipt contains no benchmark prompt, answer, label, API key, or result text. Do not represent this review packet as independent review until a named reviewer signs the exact hashed revision.
"""
    review_path = OUT / "INDEPENDENT_REVIEW_PLAN_v0.74.md"
    review_path.write_text(review)
    metadata = {
        "revision": "0.74", "prepared_on": "2026-10-14",
        "status": "independent_review_candidate_protocol_not_frozen",
        "paper_sha256": sha(paper_out), "protocol_sha256": sha(evidence / protocol.name),
        "review_plan_sha256": sha(review_path), "references": len(re.findall(r"(?m)^\\\[\d+\\\]", source)),
        "development_calls": 4, "development_complete": False,
        "power_decision": None, "official_test_calls": 0,
        "paid_openai_calls": 0, "paid_groq_calls": 0,
    }
    (OUT / "PACKAGE_RECEIPT.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"paper": str(paper_out), "review": str(review_path), **metadata}, indent=2))


if __name__ == "__main__":
    main()

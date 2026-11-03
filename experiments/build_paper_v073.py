"""Build v0.73 independent-review draft and preserve the v0.72 package."""
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.72")
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.73")
SOURCE = BASE / "COMPUTEFLOW_PAPER_v0.72.md"
REVIEW = OUT / "INDEPENDENT_REVIEW_PLAN_v0.73.md"


def replace_once(text: str, old: str, new: str) -> str:
    count = text.count(old)
    if count != 1:
        raise ValueError(f"Expected one manuscript match, found {count}: {old[:90]}")
    return text.replace(old, new, 1)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    if OUT.exists():
        raise FileExistsError(f"Preserve existing review package: {OUT}")
    shutil.copytree(BASE, OUT)
    source = SOURCE.read_text()
    source = replace_once(
        source,
        "**Revision v0.72 — development evidence refresh (not submission-ready).** Updated 2026-10-13. Venue-neutral manuscript; the target is a Q2 journal, but the indexing system, category, journal and author contact details are unselected. This revision adds the verified ICML 2026 adaptive-compute comparison, corrects the RADAR author metadata, records live free-endpoint development pilot evidence, and reports a failed larger collection as a protocol interruption. The 10-task study and two-task regression are descriptive pilots, not confirmatory comparisons. No paid OpenAI calls were made. The main held-out evaluation, independent scorer and dataset review, published-baseline reproductions, power decision and submission template remain incomplete.",
        "**Revision v0.73 — prepared for independent methods/evidence review (not journal-submission ready).** Updated 2026-10-14. Venue-neutral Q2-journal draft; indexing system, category, journal and author contact details remain unselected. This revision preserves the ten-task pilot and interrupted panel, adds a low-volume NVIDIA endpoint diagnostic, and proposes a narrower NVIDIA-only evaluation using Nemotron 3.5 Lightning and Nemotron 3 Super. The diagnostic found one GPT-OSS timeout, one Lightning output-cap exhaustion, one successful Lightning response at a larger cap, and one correct Super response. These arithmetic checks are not benchmark results. No paid OpenAI or Groq calls were made. The independent reviewer must approve the benchmark/scorer, comparator, quality margin, power analysis, endpoint protocol and baseline scope before any confirmatory collection is frozen. Main results remain pending.",
    )
    source = replace_once(
        source,
        "We define a paired evaluation protocol for testing lower recorded cost at non-inferior externally scored task success against a prespecified comparator.",
        "We propose a paired evaluation protocol for testing lower provider-reported token use at non-inferior externally scored task success against a prespecified comparator; the free NVIDIA trial does not establish monetary savings.",
    )
    source = replace_once(
        source,
        "## D. Figures and Their Evidence Scope",
        """## D. NVIDIA endpoint diagnosis and proposed confirmatory design

The earlier panel's 83 generic `provider_response_or_transport_error` rows cannot be retrospectively attributed to a particular HTTP status: the old adapter trace did not preserve enough diagnostic detail. The 2026-10-14 checks used the saved NVIDIA connection, a single worker, one short arithmetic prompt per request and no retries. No key, response text or private benchmark label was written to the receipts.

**TABLE V. Low-volume endpoint diagnostic; not benchmark evidence.**

| NVIDIA model | Output cap | HTTP / finish | Usage (input / output / total) | Time | Interpretation |
|---|---:|---|---:|---:|---|
| GPT-OSS-20B | 64 | Read timeout | Unknown | 60,195 ms | Exclude from proposed pool pending a separate stability check; one timeout does not establish persistent failure. |
| Nemotron 3.5 Lightning | 64 | 200 / length; no final text | 32 / 64 / 96 | 15,324 ms | Reasoning exhausted the cap before final content. The first diagnostic harness also misclassified null final content as a local parse error; its corrected form is retained. |
| Nemotron 3.5 Lightning | 512 | 200 / stop; answer matched | 32 / 108 / 140 | 34,789 ms | Successful endpoint/usage smoke only; latency is from one arithmetic request. |
| Nemotron 3 Super | 64 | 200 / stop; answer matched | 32 / 33 / 65 | 892 ms | Successful endpoint/usage smoke only; latency is from one arithmetic request. |

The test supports a limited operational decision: the next NVIDIA-only design excludes GPT-OSS and uses Lightning and Super, with an output allowance large enough to avoid the observed 64-token reasoning truncation. It does **not** prove the earlier panel failed for the same reason or establish accuracy, model ranking, reliability under load, or price. NVIDIA describes hosted free APIs as development services and warns that traffic may be throttled; the proposed collection therefore uses one worker, no automatic retries, recorded HTTP status/request metadata, and a stop-on-rate-limit/unknown-usage rule ([API Catalog](https://build.nvidia.com/models), [API quickstart](https://docs.api.nvidia.com/nim/docs/api-quickstart)).

**Proposed review design, not frozen.** Use the 1,319-task official GSM8K test split only after independent dataset/license and scorer review. The proposed primary question is whether ComputeFlow's adaptive policy is non-inferior in exact-match task success to a fixed Nemotron Super reference within a reviewer-approved margin, while using fewer provider-reported tokens per task. Failed requests score as task failures for quality; unknown usage is reported and blocks a token-efficiency conclusion. Cash-cost savings are not claimed for a free-trial endpoint. Pair systems on the same tasks, randomize run order, pin model IDs/settings, avoid caching and blind the scorer. Include fixed Lightning and Super, model-only and static-cascade baselines; at most one comparison is primary, with remaining comparisons clearly secondary or multiplicity-adjusted. Published-method superiority requires a pinned, fairly adapted implementation and independent review; source-paper numbers alone are not matched baselines.

The ten-task pilot's two discordant Super-versus-Lightning outcomes at the 2,048 cap are too unstable for a power decision. Estimate paired discordance and resource variability on a new, disjoint development set, then have the independent reviewer approve the margin and sample-size analysis before test access. Evaluate every eligible official test task if feasible; if the approved power target cannot be met with the available 1,319 items, add a separately licensed benchmark before unblinding or report the primary result as inconclusive. Define all missing-usage, retry, timeout, truncation, interval and stopping rules in the freeze receipt. The existing 100-task panel is not resumed or pooled.

**Diagnostic limitation.** One arithmetic request per model is an operational smoke test; no task-performance population or comparative effect is inferred.

## E. Figures and Their Evidence Scope""",
    )
    source = replace_once(
        source,
        "ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and an independent evaluator. On a 10-question development pilot, outcomes varied by provider/model and output allowance, and reservation violations were observed. A separate two-question NVIDIA-only regression completed with known usage. These observations validate feasibility and reveal limitations; they do not establish routing superiority, matched-quality savings, calibration, causal benefit from escalation, or a Q2-level empirical contribution. The larger panel interruption leaves the controller's learned-policy comparison untested. A submission-ready empirical conclusion requires an independently reviewed scorer, a locked adequate evaluation, closest-method baselines, and reproducible figures and tables from the resulting complete run.",
        "ComputeFlow provides a local implementation for studying observation-driven model and token allocation with action reservations, stored traces and an independent evaluator. The ten-task development pilot, two-task regression, and four one-off NVIDIA endpoint diagnostics establish only limited software/service behavior. The larger panel interruption leaves the learned-policy comparison untested. No empirical superiority, matched-quality savings, calibration or causal benefit from escalation is established. This revision is organized for an independent methods and evidence review, not journal submission. A submission-ready empirical conclusion requires a reviewed scorer and dataset, reviewer-approved margin and power plan, a frozen held-out study, credible matched baselines, and reproducible results from complete run artifacts.",
    )
    # Ensure the main results table no longer promises a USD endpoint cost metric.
    source = replace_once(source, "<td>Mean recorded USD</td>", "<td>Mean provider-reported tokens</td>")
    paper = OUT / "COMPUTEFLOW_PAPER_v0.73.md"
    paper.write_text(source)
    (ROOT / "docs/paper/COMPUTEFLOW_PAPER_v0.73.md").write_text(source)

    diagnostic_dir = OUT / "evidence/diagnostics"
    diagnostic_dir.mkdir(parents=True, exist_ok=True)
    for name in (
        "nvidia-diagnostic-2026-10-14.json",
        "nvidia-diagnostic-2026-10-14-lightning-medium-512.json",
    ):
        shutil.copy2(ROOT / "experiments/runs" / name, diagnostic_dir / name)
    shutil.copy2(ROOT / "experiments/diagnose_nvidia_provider.py", diagnostic_dir / "diagnose_nvidia_provider.py")

    review = """# ComputeFlow v0.73 — independent review plan

**Status: draft for independent methods/evidence review. Not preregistered, not frozen, and not a claim of journal readiness.** No test labels have been inspected for this proposed study. The review packet must go to a qualified statistician/methods reviewer and a benchmark/scorer reviewer; do not represent this self-preparation as independent sign-off.

## Decision requested from reviewers

1. Is the paper's narrowed research question meaningful given overlap with existing routing/cascade methods? Identify at least one fair published-method adaptation or recommend narrowing the claim to a systems/evaluation contribution.
2. Verify the exact GSM8K revision, license, task grouping, official-test separation, and decimal exact-match scorer against an independent reference implementation.
3. Approve or revise the primary comparator and quality non-inferiority margin based on an application rationale, not the ten-task pilot.
4. Recompute sample size/power from a new disjoint development sample, with paired binary discordance and missing/failed-call sensitivity. If the target is not met within the 1,319-item test set, specify an additional benchmark before test access or accept an inconclusive result.
5. Verify the analysis plan, including task-paired quality and token differences, interval coverage under plausible distributions, unknown-usage handling, failure scoring, latency/controller overhead, and multiplicity for secondary comparisons.
6. Approve NVIDIA trial terms, exact model IDs/settings, rate schedule, no-retry policy, and endpoint stop rules. The four endpoint checks in the package are smoke tests only; one GPT-OSS read timeout and one Lightning 64-token truncation remain visible.

## Proposed experiment (for review, not execution approval)

- **Dataset/test set:** all 1,319 tasks in the already-prepared official GSM8K test split, only after scorer/license review. All tuning and pilot analysis must use disjoint training/calibration/development data.
- **NVIDIA candidate pool:** `nvidia/nemotron-3.5-lightning-30b-a3b` and `nvidia/nemotron-3-super-120b-a12b`; exclude `openai/gpt-oss-20b` from the confirmatory pool after its one 60-second timeout. Treat this as a design choice, not a claim that the model is generally unavailable.
- **Primary comparison:** ComputeFlow adaptive policy versus a precisely implemented fixed Nemotron Super reference under the same per-task request/token envelope. Confirm exact implementation feasibility before freeze. Fixed Lightning, model-only, and a static cascade are secondary baselines. A published-method adaptation is required for any claim of superiority over published routers.
- **Primary outcomes:** exact-match task success and provider-reported input/output/total tokens per task. Primary quality criterion: lower confidence bound for paired success difference exceeds `-delta`, where `delta` remains unset pending reviewer/application justification. Resource criterion: upper confidence bound for paired token difference is below zero. Both conditions must pass for the joint claim. No NVIDIA free-endpoint monetary savings claim.
- **Sample size:** no arbitrary minimum. Use new disjoint development outcomes to estimate paired discordance/resource variance, select `delta` independently, and calculate power before test access. Run all 1,319 eligible test tasks if feasible; otherwise add a second benchmark before opening any test labels. If power/evidence gates fail, report inconclusive.
- **Execution:** save model IDs and model-list snapshot, endpoint, generation settings, dataset/scorer/source hashes and UTC times. One worker and at least 10 seconds between request starts initially; no automatic retry. Stop on 401/403/429, repeated timeout/transport errors, unexpected model substitution, or unknown usage; preserve admissions, HTTP status, safe request ID, usage and error class. Resume only as a newly versioned run after review, never by redispatching uncertain requests.
- **Analysis:** score failed/incomplete outputs as incorrect for the quality intention-to-test denominator. Keep unknown usage explicit; it blocks a token-efficiency conclusion unless an independently approved missing-data method supports one. Use paired task-level intervals and an approved bootstrap/sensitivity method; report all task counts, all failures, p50/p95 latency, controller time, calls/tokens and known/unknown usage. No post-hoc margin, policy, threshold or sample change based on official test outcomes.

## Current diagnostics (14 October 2026)

| Model | Result | Usage | Meaning |
|---|---|---|---|
| NVIDIA-hosted GPT-OSS-20B | Read timeout at 60 s | Unknown | One request only; not evidence of persistent unavailability. |
| Nemotron 3.5 Lightning, cap 64 | HTTP 200, finish `length`, no final text | 32/64/96 tokens | Output allowance was too short for reasoning plus answer. A local diagnostic harness also initially mishandled null content; it has been corrected. |
| Lightning, cap 512 | HTTP 200, finish `stop`, arithmetic answer correct | 32/108/140 tokens | Endpoint smoke success; latency 34.8 s. |
| Nemotron 3 Super, cap 64 | HTTP 200, finish `stop`, arithmetic answer correct | 32/33/65 tokens | Endpoint smoke success; latency 0.9 s. |

The earlier response panel's generic 83 transport-error labels cannot be diagnosed retrospectively from the available records. Do not claim that this smoke test explains all prior failures.

## Review record

Reviewer names, expertise, conflicts, date, comments, decisions, signature, and the hash of the reviewed packet must be recorded by the human project owner. All remain blank. The manuscript's main held-out results table remains pending.
"""
    REVIEW.write_text(review)
    metadata = {
        "revision": "0.73",
        "prepared_on": "2026-10-14",
        "status": "independent_review_draft_not_frozen",
        "paper_sha256": sha256(paper),
        "review_plan_sha256": sha256(REVIEW),
        "references": len(re.findall(r"(?m)^\\\[\d+\\\]", source)),
        "diagnostic_calls": 4,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "main_study_results": "pending",
    }
    (OUT / "PACKAGE_RECEIPT.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps({"paper": str(paper), "review_plan": str(REVIEW), **metadata}, indent=2))


if __name__ == "__main__":
    main()

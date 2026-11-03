"""Update the review manuscript only from complete v6 development artifacts."""
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-development-v6"
OUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.75")
BASE = ROOT / "docs/paper/COMPUTEFLOW_PAPER_v0.74.md"


def main():
    metrics = json.loads((RUN / "DEVELOPMENT_METRICS.json").read_text())
    power = metrics["power_planning"]
    if power["independent_tasks"] != 100 or power["official_test_calls"]:
        raise ValueError("Expected complete development only")
    if (OUT / "COMPUTEFLOW_PAPER_v0.75.md").exists():
        raise ValueError("Preserve the existing manuscript revision")
    OUT.mkdir(parents=True, exist_ok=True)
    prior = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.74")
    shutil.copytree(prior / "figures", OUT / "figures", dirs_exist_ok=True)
    comparison = metrics["paired_development_contrast"]
    q, tokens = comparison["quality"], comparison["provider_tokens"]
    q_text = f"{100*q['delta']:+.1f} percentage points (exploratory 95% paired interval {100*q['ci'][0]:+.1f} to {100*q['ci'][1]:+.1f})"
    token_text = f"{tokens['delta']:+.1f} tokens/task (exploratory 95% paired interval {tokens['ci'][0]:+.1f} to {tokens['ci'][1]:+.1f})"
    source = BASE.read_text()
    callout = ("**Revision v0.75 - complete development study; confirmatory review pending.** Updated 2026-10-15. "
        "The new NVIDIA configuration completed 320 train/calibration actions and fresh independently sampled "
        "policy calls on 100 separate development tasks. The fitted artifact and paired planning results are "
        "recorded below. These are development results; no official-test inference or publication-readiness claim. "
        "The five-system confirmatory protocol remains unfrozen pending named independent review and final hash sealing.")
    source = re.sub(r"(?m)^\s*\*\*Revision v0\.74.*$", callout, source, count=1)
    start, end = source.index("# Abstract\n"), source.index("**Index Terms")
    abstract = ("# Abstract\nLanguage-model inference systems must choose a model, output allowance and stopping rule under finite resource budgets. "
        "We present ComputeFlow, a local orchestration implementation with per-action reservations, conditional empirical quality estimates, "
        "durable traces and an external final evaluator. Its controller uses a one-step quality-minus-resource objective; it does not solve "
        "a globally optimal routing problem. A new NVIDIA-only development study collected two models at two output caps on 40 fitting and "
        "40 calibration tasks, then compared the fitted policy with a static feature router using fresh independent calls on 100 separate "
        f"GSM8K-source-training tasks. The paired quality difference was {q_text}; the provider-token difference was {token_text}. "
        f"A provisional non-inferiority planning approximation requires {power['required_tasks_approximation']} independent tasks under its "
        "declared assumptions. These exploratory development results do not establish official-test performance, general-chat routing, "
        "monetary savings or superiority to published methods. The reserved 1,319-task public GSM8K test split has not been evaluated. "
        "A dated confirmatory candidate specifies matched fixed-model/router/cascade controls, requested generation settings, failure handling "
        "and paired analysis, but remains unfrozen pending independent scorer, method and statistical review.\n")
    source = source[:start] + abstract + source[end:]
    # Repair the inherited malformed inline equation without altering the implemented objective.
    start, end = source.index("For selection, the implemented score is"), source.index("Transition cells pair")
    source = source[:start] + (r"For selection, $J(a)=q_L(a)-\lambda_c C_{\mathrm{reserved}}(a)-\lambda_t R_{\mathrm{reserved}}(a)/1000$. "
        r"The NVIDIA study pins $\lambda_c=0$ and $\lambda_t=0.1$. The controller compares a candidate's lower-bound objective with "
        "the current response's upper quality estimate and proceeds only when the gain exceeds 0.01. Cells below the declared support "
        "minimum retain uncertainty [0,1]; their estimates are not labelled calibrated evidence. This is a conservative heuristic, not "
        "an expected-value or optimality theorem. An identical model/cap action is excluded from immediate repetition.\n") + source[end:]
    start = source.index("## D. NVIDIA service diagnosis, clean development attempts, and protocol status")
    end = source.index("## E. Figures and Their Evidence Scope", start)
    lines = ["## D. NVIDIA recovery, complete development study, and confirmatory status", "",
        ("The v4/v5 panels remain interrupted and excluded; each stopped after one Lightning timeout with unknown usage. "
        "On 2026-10-15 the owner confirmed available free NVIDIA quota and no paid charges. We introduced an explicit, separately versioned "
        "configuration: temperature 1.0, top-p 0.95, requested thinking disabled, nonstreaming, 120-second HTTP timeout, no retry, one worker "
        "and at least four seconds between action starts. Four reservation-backed arithmetic diagnostics completed with known usage and no "
        "reservation violations; three met the strict numeric scorer. This documents service behavior and does not establish why earlier "
        "requests timed out. Official model/configuration pages were rechecked and hashed on 2026-10-15. Lightning remains a preview "
        "hosted alias and neither endpoint exposes an immutable served-weight revision."), "",
        ("The v6 allocation uses 180 previously unallocated original-GSM8K-train task IDs: 40 fitting, 40 calibration, and 100 held-out "
        "development-policy tasks. Fitting/calibration each contain 30 easy and 10 medium feature-bucket tasks. The policy-evaluation tasks "
        "are sampled without replacement from the remaining unallocated source-train pool. All fitting actions completed before the quality "
        "artifact was frozen for development-policy evaluation. No pilot/interrupted-panel outcomes were pooled into the fit."), "",
        "**TABLE VI. Complete train/calibration action panel (descriptive fitting data, not held-out model rankings).**", "",
        "| NVIDIA model | Output cap | Independent fitting/calibration tasks | Success | Mean provider tokens | P50/P95 latency ms |",
        "|---|---:|---:|---:|---:|---:|"]
    for r in metrics["train_calibration_action_table"]:
        name = "Lightning" if "lightning" in r["system"] else "Super"
        lines.append(f"| {name} | {r['output_cap']} | {r['tasks']} | {r['success']:.3f} | "
            f"{r['mean_provider_total_tokens']:.1f} | {r['latency_p50_ms']:.0f}/{r['latency_p95_ms']:.0f} |")
    lines += ["", ("**TABLE VII. Fresh paired policy evaluation on 100 separate development tasks.** "
        "Each policy makes its own provider call; shared panel draws are not reused for paired variance."), "",
        "| Policy | Tasks | Success / coverage | Mean provider tokens | P50/P95 latency ms | P50/P95 controller ms | Unknown usage |",
        "|---|---:|---:|---:|---:|---:|---:|"]
    for r in metrics["heldout_development_policy_table"]:
        name = "ComputeFlow" if r["system"] == "research-full" else "Static feature router"
        lines.append(f"| {name} | {r['tasks']} | {r['success']:.3f}/{r['coverage']:.3f} | "
            f"{r['mean_provider_total_tokens']:.1f} | {r['latency_p50_ms']:.0f}/{r['latency_p95_ms']:.0f} | "
            f"{r['controller_p50_ms']:.1f}/{r['controller_p95_ms']:.1f} | {r['unknown_usage']} |")
    lines += ["", (f"ComputeFlow minus static-router quality: {q_text}. Provider tokens: {token_text}. "
        "Intervals use 20,000 task-paired resamples and are exploratory development summaries. Strict decimal-format failures, "
        "terminal failures, unsupported estimates, tokens and all calls are retained in the accompanying metrics receipt. These "
        "observations do not pass the confirmatory analyzer and cannot establish the prespecified main claim."), "",
        (f"The fresh paired discordance is {power['discordant_tasks']}/100, with one-sided 95% Wilson upper bound "
        f"{power['discordance_upper_one_sided_95_wilson']:.4f}; the sample variance of task-score differences is "
        f"{power['paired_score_sample_variance']:.5f}. With provisional margin 0.05, one-sided alpha 0.025, target power 0.90, "
        "and a true-zero-difference planning alternative, the normal matched-binary approximation is:"), "",
        "`N = ceil((1.959964 + 1.281552)^2 × q_U / 0.05^2)`.", "",
        (f"This gives N={power['required_tasks_approximation']}; the 1,319-task GSM8K set meets this approximation: "
        f"{power['gsm8k_1319_meets_approximation']}. This is not an independently approved power result. The observed development "
        "quality effect, practical margin, approximation, task independence, interval behavior and final analysis family require review. "
        "If the approved requirement exceeds 1,319, add a licensed, scorer-validated, independently grouped second benchmark and freeze "
        "the stratified mixture before official-test inference."), "",
        ("The static baseline now uses small-threshold 0 and large-threshold 0.2415, the training-feature median chosen without outcomes. "
        "The previous 0.7 threshold was degenerate on the inspected training pool. The confirmatory candidate matches fixed Lightning-2048, "
        "fixed Super-2048, static-2048, Lightning-512-to-Super-2048 truncation cascade, and calibrated ComputeFlow. Provider errors stop "
        "the study; no retry or uncertain redispatch is permitted. Unknown usage is never zero. Model settings, source and orchestration "
        "scripts, fitted artifact, tasks/scorer and baseline policy hashes must be sealed in the final receipt. Local controls are not "
        "published-method reproductions; the baseline/novelty scope remains a review decision."), "",
        ("**Status: confirmatory protocol v0.2 remains unfrozen.** No official-test calls or results exist. Named independent dataset/scorer, "
        "method/baseline and statistical decisions are absent. Cash cost is not measured by an audited bill; no dollar-savings claim is made. "
        "The routed-chat feature is a separate next product phase and will require evaluation beyond this math workload."), "", ""]
    source = source[:start] + "\n".join(lines) + source[end:]
    source = source.replace("Unknown costs, reported violations", "Unknown provider-token usage, reported violations")
    source = source.replace("unknown costs, reported violations", "unknown provider-token usage, reported violations")
    source = source.replace("A task-clustered policy comparison, calibration plots, and confirmatory ablations remain pending.",
        "The complete v6 development policy comparison is reported in Section VII-D; official-test comparisons and confirmatory ablations remain pending.")
    source = source.replace("The incomplete development grid makes the current study inconclusive.",
        "The official-test grid is unrun and no confirmatory claim is established.")
    source = source.replace("04-token-claim-gate-v074.png", "04-token-claim-gate-v075.png")
    source = source.replace("Latency labels give the cell median. ", "Latency is reported separately in the pilot table. ")
    source = source.replace("# VIII. DISCUSSION", "**Figure 8. Fresh paired development effects.** "
        "ComputeFlow minus static feature router on 100 independent source-train tasks; intervals are exploratory "
        "95% task-paired bootstrap summaries, not official-test effects.\n\n"
        "![Figure 8](figures/08-paired-development.png)\n\n# VIII. DISCUSSION", 1)
    start, end = source.index("# IX. CONCLUSION\n"), source.index("# ACKNOWLEDGMENT")
    source = source[:start] + ("# IX. CONCLUSION\nComputeFlow is an inspectable local implementation of conditional model/token allocation "
        "with per-action reservations and independent final scoring. The v6 study completes disjoint train/calibration collection and a "
        "fresh 100-task paired development-policy evaluation, providing a fitted artifact and explicit variance/power-planning evidence. "
        "These are development results. The official GSM8K test set remains unevaluated, and no confirmatory superiority, token-efficiency, "
        "dollar-savings, or general-chat-quality claim is established. Independent review and an exact executable freeze remain required "
        "before matched official-test comparison and journal submission.\n") + source[end:]
    if "# AUTHOR WORKSPACE" in source:
        source = source[:source.index("# AUTHOR WORKSPACE")] + ("# AUTHOR WORKSPACE - REMAINING GATES\n"
            "Complete named independent scorer/dataset, method/baseline and statistical review; close the approved power/second-benchmark branch; "
            "seal the final executable protocol; run all five matched test arms; report negative/inconclusive results and all failures; "
            "then adapt to the selected journal and complete corresponding-author, contribution, funding and disclosure details. "
            "Routed chat follows as a separate validated product phase.\n")
    paper = OUT / "COMPUTEFLOW_PAPER_v0.75.md"
    paper.write_text(source)
    (ROOT / "docs/paper/COMPUTEFLOW_PAPER_v0.75.md").write_text(source)
    evidence = OUT / "evidence"
    evidence.mkdir(exist_ok=True)
    copies = [RUN / "DEVELOPMENT_RESULTS.json", RUN / "DEVELOPMENT_METRICS.json",
              RUN / "DEVELOPMENT_REPORT.md", RUN / "DEVELOPMENT_ACTIONS.csv", RUN / "DEVELOPMENT_POLICIES.csv",
              RUN / "COLLECTION_VERIFICATION.json", RUN / "SOURCE_ARCHIVE_RECEIPT.json", RUN / "quality.json",
              ROOT / "docs/research-review/CONFIRMATORY_PROTOCOL_v0.2.md",
              ROOT / "docs/research-review/REVIEW_REQUEST_v0.2.md",
              ROOT / "docs/models/NVIDIA_SOURCE_REFRESH_2026-10-15.json",
              ROOT / "docs/models/NVIDIA_ACCOUNT_ATTESTATION_2026-10-15.json",
              ROOT / "docs/CHAT_INTERFACE_PLAN.md"]
    for path in copies:
        shutil.copy2(path, evidence / path.name)
    public_receipt = {"revision": "0.75", "date": "2026-10-15", "development_complete": True,
        "train_tasks": 40, "calibration_tasks": 40, "development_policy_tasks": 100,
        "official_test_calls": 0, "confirmatory_frozen": False, "journal_submission_ready": False,
        "paper_sha256": hashlib.sha256(paper.read_bytes()).hexdigest(),
        "notice": "Complete development study only; no fabricated test results or dollar savings."}
    (OUT / "PACKAGE_RECEIPT.json").write_text(json.dumps(public_receipt, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"paper": str(paper), **public_receipt}, indent=2))


if __name__ == "__main__":
    main()

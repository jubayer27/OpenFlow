"""Build a draft executable protocol and evidence-based readiness report; no calls."""
import json
import os
from pathlib import Path

from computeflow.contracts import PolicyConfig
from computeflow.research.contracts import ResearchProtocol
from computeflow.research.data import file_hash
from computeflow.research.quality import cell_key, load_quality
from computeflow.research.runner import provenance, write_json

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "experiments/runs/nvidia-development-v6"
OUT = ROOT / "experiments/runs/confirmatory-v0.2-candidate"
DOC = ROOT / "docs/research-review/CONFIRMATORY_PROTOCOL_v0.2.md"
REVIEW = ROOT / "docs/research-review/INDEPENDENT_DECISIONS_v0.2.json"


def read(path):
    return json.loads(path.read_text()) if path.is_file() else None


def main():
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    allocation = read(DEV / "allocation.json")
    training = ResearchProtocol.model_validate_json((DEV / "development/0/protocol.json").read_text())
    quota = read(ROOT / "docs/models/NVIDIA_ACCOUNT_ATTESTATION_2026-10-15.json")
    verified = read(DEV / "COLLECTION_VERIFICATION.json")
    development = read(DEV / "DEVELOPMENT_RESULTS.json")
    metrics = read(DEV / "DEVELOPMENT_METRICS.json")
    source = read(DEV / "development/0/collection/provenance.json")
    snapshots = read(ROOT / "docs/models/NVIDIA_SOURCE_REFRESH_2026-10-15.json")
    reviews = read(REVIEW)
    artifact = load_quality(DEV / "quality.json") if (DEV / "quality.json").is_file() else None
    initial_support = bool(artifact) and all(
        (cell := artifact.action_cells.get(cell_key("math", difficulty, model.id, cap, "initial")))
        is not None and cell.supported
        for difficulty in (.2, .4) for model in training.model_snapshot for cap in (512, 2048))
    protocol_sha = file_hash(DOC)
    current_source_sha = provenance()["source_sha256"]
    development_metrics_sha = file_hash(DEV / "DEVELOPMENT_METRICS.json") if metrics else None
    decisions = reviews.get("decisions", []) if isinstance(reviews, dict) else []
    approved_scopes = set()
    for decision in decisions:
        if (decision.get("decision") == "approve" and decision.get("protocol_sha256") == protocol_sha
                and decision.get("source_sha256") == current_source_sha
                and development_metrics_sha is not None
                and decision.get("development_report_sha256") == development_metrics_sha
                and decision.get("reviewed_on")
                and decision.get("reviewer_name") and decision.get("reviewer_affiliation")
                and decision.get("independent_of_author_and_assistant") is True
                and decision.get("reviewer_name", "").casefold() not in {
                    "md jubayer islam", "codex", "assistant", "openai"}):
            approved_scopes.add(decision.get("scope"))
    checks = {
        "owner_confirms_free_quota_zero_paid_scope": bool(quota and quota["maximum_authorized_paid_usd"] == "0"),
        "complete_verified_train_calibration": bool(verified and verified["all_pass"]),
        "fitted_artifact_eight_supported_initial_cells": bool(initial_support),
        "complete_fresh_paired_development": bool(development and metrics
            and development["independent_tasks"] == 100 and development["independently_sampled_policy_calls"]),
        "gsm8k_meets_provisional_power_approximation": bool(development
            and development["required_tasks_approximation"] <= 1319),
        "dated_official_model_sources_retained": bool(snapshots and len(snapshots["sources"]) == 5
            and all(file_hash(ROOT / "experiments/model-snapshots/nvidia-2026-10-15" / (s["name"] + ".html")) == s["sha256"]
                    for s in snapshots["sources"])),
        "core_source_matches_development": bool(source and source["source_sha256"] == provenance()["source_sha256"]),
        "independent_dataset_scorer_review": "dataset_scorer" in approved_scopes,
        "independent_method_baseline_scope_review": "methods_baselines" in approved_scopes,
        "independent_statistical_margin_power_review": "statistics" in approved_scopes,
    }
    threshold = allocation["static_large_threshold"]
    baseline_policies = {
        "always-medium-v0": PolicyConfig(name="Fixed Lightning 2048", routing_mode="always_medium",
            max_steps=1, adaptive_tokens=False, verification_enabled=False),
        "always-large-v0": PolicyConfig(name="Fixed Super 2048", routing_mode="always_large",
            max_steps=1, adaptive_tokens=False, verification_enabled=False),
        "static-router-v0": PolicyConfig(name="Static feature median router", routing_mode="static",
            small_threshold=0, large_threshold=threshold, max_steps=1,
            adaptive_tokens=False, verification_enabled=False),
        "cascade-v0": PolicyConfig(name="Lightning 512 to Super 2048", routing_mode="cascade",
            max_steps=2, adaptive_tokens=False, escalation_output_allowance=2048, verification_enabled=False),
    }
    systems = [*baseline_policies, "research-full"]
    candidate = training.model_copy(update={
        "name": "ComputeFlow matched official GSM8K candidate v0.2",
        "study_phase": "confirmatory", "frozen": False,
        "dataset_manifest": os.path.relpath(ROOT / "experiments/datasets/gsm8k-v2/prepared/dataset.json", OUT),
        "development_dataset_sha256": file_hash(DEV / "development/0/dataset.json"),
        "systems": systems, "system_policies": baseline_policies,
        "system_output_allowances": {"always-medium-v0": 2048, "always-large-v0": 2048,
                                      "static-router-v0": 2048, "cascade-v0": 512},
        "primary_comparator": "static-router-v0", "bootstrap_samples": 20000,
        "minimum_test_tasks": 1319, "quality_equivalence_margin": .05,
        "power_decision": json.dumps(development, sort_keys=True) if development else None,
        "budgets": [training.budgets[0].model_copy(update={"constraints":
            training.budgets[0].constraints.model_copy(update={"max_model_calls": 2, "max_latency_ms": 300000})})],
        "authorization_record": os.path.relpath(DEV / "authorization.json", OUT),
    })
    candidate = ResearchProtocol.model_validate(candidate.model_dump())
    write_json(OUT / "protocol.draft.json", candidate.model_dump(mode="json"))
    all_ready = all(checks.values())
    report = {"checked_on": "2026-10-15", "status": "review_required" if not all_ready else "ready_for_exact_freeze_review",
        "frozen": False, "dispatch_permitted": False, "official_test_calls": 0,
        "checks": checks, "open_gates": [k for k, v in checks.items() if not v],
        "protocol_document_sha256": protocol_sha, "executable_draft_sha256": file_hash(OUT / "protocol.draft.json"),
        "quality_sha256": artifact.sha256 if artifact else None,
        "source_sha256": provenance()["source_sha256"],
        "planned_tasks": 1319, "planned_systems": 5, "scheduled_task_system_items": 6595,
        "secondary_benchmark_needed": development["second_benchmark_required"] if development else None,
        "notice": "No provider calls. Internal checks do not authenticate an external reviewer. A draft plus booleans is not a freeze receipt."}
    write_json(OUT / "READINESS.json", report)
    lines = ["# Confirmatory readiness v0.2", "", "**Unfrozen; official-test dispatch is blocked.**", "",
             "| Gate | State |", "|---|---|"]
    lines += [f"| {name} | {'passed internal check' if passed else 'open'} |" for name, passed in checks.items()]
    lines += ["", "The executable draft specifies 1,319 tasks and five matched systems (6,595 task/system items).",
              "A suitable second benchmark and stratified plan are required if the independent review accepts a sample size above 1,319.",
              "Named independent review, final source/artifact/analysis hashes and exact freeze remain prerequisites. No main-study results exist."]
    (OUT / "READINESS.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

"""Write a key-safe integrity receipt for the unfrozen confirmatory candidate."""
import hashlib
import json
import shutil
from pathlib import Path

from computeflow.research.runner import provenance

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.74")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    protocol = ROOT / "docs/research-review/CONFIRMATORY_PROTOCOL_v0.1.md"
    dataset = ROOT / "experiments/datasets/gsm8k-v2/prepared"
    evidence = OUTPUT / "evidence/confirmatory"
    evidence.mkdir(parents=True, exist_ok=True)
    shutil.copy2(protocol, evidence / protocol.name)
    source = provenance()
    receipt = {
        "status": "candidate_not_frozen_not_executable",
        "prepared_on": "2026-10-14",
        "test_outcomes_seen": False,
        "official_test_calls": 0,
        "test_task_count": 1319,
        "test_task_ids_sha256": "84165ea91d24d823494439eb40a22d09de045941a4a6a824d5d673423d4b6909",
        "dataset_files_sha256": {
            name: sha(dataset / name) for name in (
                "dataset.json", "public.json", "labels.private.json", "PREPARATION.json",
                "LICENSE", "SOURCE.json") if (dataset / name).is_file()
        },
        "protocol_sha256": sha(protocol),
        "source_sha256_at_receipt": source["source_sha256"],
        "git_sha_at_receipt": source["git_sha"],
        "working_tree_dirty": source["dirty"],
        "development_attempts": {
            name: {
                "planned_calls": 720,
                "actual_calls": 2,
                "nvidia_super_known_usage": 1,
                "nvidia_lightning_timeout_unknown_usage": 1,
                "complete": False,
                "inferential_results": False,
            } for name in ("nvidia-panel-v4", "nvidia-panel-v5")
        },
        "fitted_quality_artifact_sha256": None,
        "paired_variance_estimate": None,
        "power_decision": None,
        "nvidia_account_quota_billing_verified": False,
        "independent_review_signed": False,
        "notice": "Integrity receipt only; not a preregistration, authentication of provider responses, or authorization to dispatch test calls.",
    }
    (evidence / "PROTOCOL_CANDIDATE_RECEIPT.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    )
    stop = OUTPUT / "evidence/development-stop/DEVELOPMENT_STOP_RECEIPT.json"
    stop.parent.mkdir(parents=True, exist_ok=True)
    stop.write_text(json.dumps({
        "status": "stopped_incomplete",
        "prepared_on": "2026-10-14",
        "attempts": receipt["development_attempts"],
        "official_test_calls": 0,
        "paid_openai_calls": 0,
        "paid_groq_calls": 0,
        "nvidia_account_quota_billing_verified": False,
        "inferential_results": False,
        "policy_fit_or_calibration": False,
        "reason": "Both clean attempts halted on the first Lightning timeout with unknown usage; no automatic retries.",
    }, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

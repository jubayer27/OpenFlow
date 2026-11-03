"""Validate the exact development grid before fitting; archive credential-free code."""
import json
import shutil
from pathlib import Path

from computeflow.research.data import digest, file_hash
from computeflow.research.runner import verify_bundle, write_json

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-development-v6"


def main():
    collection = RUN / "development/0/collection"
    verify_bundle(collection)
    manifest = json.loads((collection / "manifest.json").read_text())
    protocol = json.loads((collection / "protocol.json").read_text())
    provenance = json.loads((collection / "provenance.json").read_text())
    allocation = json.loads((RUN / "allocation.json").read_text())
    rows = json.loads((collection / "observations.json").read_text())
    public = json.loads((RUN / "development/0/public.json").read_text())
    prompt_hashes = {t["id"]: digest(t["prompt"]) for t in public}
    train, calibration = set(allocation["train"]), set(allocation["calibration"])
    held_out = set(allocation["heldout_development"])
    expected = {(key, m["id"], cap) for key in train | calibration
                for m in protocol["model_snapshot"] for cap in protocol["output_allowances"]}
    actual = [(r["task_id"], r["model_id"], r["allowance"]) for r in rows]
    checks = {
        "completed_sealed_collection": manifest["status"] == "completed" and not manifest["unresolved_admissions"],
        "exact_320_action_grid": len(actual) == 320 and len(actual) == len(set(actual)) and set(actual) == expected,
        "disjoint_40_40_100_allocation": len(train) == 40 and len(calibration) == 40 and len(held_out) == 100
            and not train & calibration and not (train | calibration) & held_out,
        "original_source_train_only": all(key.startswith("gsm8k-train-") for key in train | calibration | held_out),
        "prompts_match_allocation": all(r["prompt_sha256"] == prompt_hashes.get(r["task_id"]) for r in rows),
        "fitting_split_labels_correct": all(r["split"] == ("train" if r["task_id"] in train else "calibration") for r in rows),
        "known_provider_usage": all(r["result"]["usage"] is not None and r["result"]["usage"]["known"] for r in rows),
        "no_reservation_violations": all(not r["result"]["violations"] for r in rows),
        "one_admitted_call_per_action": all(r["result"]["budget"]["model_calls"] == 1 for r in rows),
        "explicit_development_phase": protocol["study_phase"] == "development",
        "explicit_non_thinking_requested": protocol["generation"]["enable_thinking"] is False,
        "no_provider_errors": all(not e["payload"].get("error") for r in rows for e in r["trace"]
                                  if e["event_type"] == "settled"),
        "source_files_still_match_execution_receipt": all(file_hash(ROOT / p) == sha
                                                         for p, sha in provenance["source_files"].items()),
    }
    receipt = {"version": "v6-development-collection-verification", "checked_on": "2026-10-15",
               "all_pass": all(checks.values()), "checks": checks, "rows": len(rows),
               "source_sha256": provenance["source_sha256"],
               "collection_checksums_sha256": file_hash(collection / "checksums.json"),
               "notice": "Internal consistency audit; not independent authentication or a confirmatory result."}
    write_json(RUN / "COLLECTION_VERIFICATION.json", receipt)
    if not receipt["all_pass"]:
        raise ValueError("Development verification failed: " + ", ".join(k for k, v in checks.items() if not v))
    archive = RUN / "source-tree"
    if archive.exists():
        raise ValueError("Preserve the existing source archive")
    for relative in provenance["source_files"]:
        target = archive / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    for name in ("development_v6.py", "verify_development_v6.py"):
        target = archive / "experiments" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "experiments" / name, target)
    files = {str(p.relative_to(archive)): file_hash(p) for p in sorted(archive.rglob("*")) if p.is_file()}
    write_json(RUN / "SOURCE_ARCHIVE_RECEIPT.json", {"files": files, "files_sha256": digest(files),
        "notice": "Core files match execution provenance; orchestration scripts archived at verification time. No vault, database, credentials, prompts or answers included."})
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()

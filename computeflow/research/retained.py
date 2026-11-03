"""Read-only cross-checks against retained inputs; never provider calls or certification."""

import argparse
import hashlib
import json
import tarfile
from pathlib import Path, PurePosixPath

from computeflow.research.data import digest, external_score, file_hash, load_dataset
from computeflow.research.quality import fit_quality, load_quality
from computeflow.research.runner import load_protocol, verify_bundle


def audit_retained(study: Path, protocol_path: Path, quality_path: Path,
                   collection: Path, source_archive: Path) -> dict:
    """Return consistency receipts without exporting labels, prompts or responses."""
    verify_bundle(study)
    verify_bundle(collection)
    protocol = load_protocol(protocol_path)
    manifest = json.loads((study / "manifest.json").read_text())
    collected = json.loads((collection / "manifest.json").read_text())
    dataset_path = protocol_path.parent / protocol.dataset_manifest
    dataset, tasks, labels = load_dataset(dataset_path)
    artifact = load_quality(quality_path)
    observations = json.loads((study / "observations.json").read_text())
    collection_rows = json.loads((collection / "observations.json").read_text())
    fitting_rows = [r for r in collection_rows if r["split"] in {"train", "calibration"}]
    retained_protocol = protocol.model_dump(mode="json")
    model_hash = digest(sorted([m.model_dump() for m in protocol.model_snapshot], key=lambda m: m["id"]))
    checks = {
        "protocol_matches_run": digest(retained_protocol) == manifest["protocol_sha256"],
        "collection_protocol_matches": digest(retained_protocol) == collected["protocol_sha256"],
        "dataset_manifest_matches_run": file_hash(dataset_path) == manifest["dataset_sha256"],
        "collection_dataset_matches": file_hash(dataset_path) == collected["dataset_sha256"],
        "public_tasks_and_private_labels": True,  # load_dataset verified both hashes and ID sets
        "model_pool_matches_quality": model_hash == artifact.model_snapshot_sha256,
        "quality_matches_run": artifact.sha256 == manifest["quality_sha256"],
        "quality_matches_dataset": artifact.dataset_sha256 == file_hash(dataset_path),
        "collection_stage_and_complete": collected["stage"] == "collect" and collected["status"] == "completed",
        "collection_has_no_test_rows": all(r["split"] in {"train", "calibration", "pilot"} for r in collection_rows),
        "fitting_rows_match_artifact": digest(fitting_rows) == artifact.source_rows_sha256,
    }
    rebuilt = fit_quality(fitting_rows, collected["dataset_sha256"], protocol.model_snapshot,
                          protocol.output_allowances, protocol.minimum_cell_tasks, collected["synthetic"])
    checks["quality_refit_matches"] = rebuilt.sha256 == artifact.sha256
    by_id = {t.id: t for t in tasks}
    mismatches, unknown_tasks = 0, 0
    for row in observations:
        task = by_id.get(row["task_id"])
        if task is None:
            unknown_tasks += 1
            continue
        correct = external_score(task, row["result"].get("answer"), labels)
        score = correct if row["result"]["status"] == "completed" else 0
        mismatches += int(score != row["score"] or correct != row.get("answer_score")
                          or row.get("prompt_sha256") != digest(task.prompt) or row["split"] != task.split)
    checks["score_and_task_replay_matches"] = not mismatches and not unknown_tasks
    checks["held_out_task_set_matches"] = sorted(manifest["expected_task_ids"]) == sorted(
        t.id for t in tasks if t.split == "test")
    checks["no_fitting_test_ids"] = not ({r["task_id"] for r in fitting_rows} &
                                        {r["task_id"] for r in observations})
    provenance = json.loads((study / "provenance.json").read_text())
    checks["source_manifest_identity"] = digest(provenance["source_files"]) == provenance["source_sha256"] == manifest["source_sha256"]
    # Inspect regular members only; no extraction, traversal or archive code execution.
    missing, changed = [], []
    with tarfile.open(source_archive, "r:gz") as archive:
        members = {m.name.removeprefix("./"): m for m in archive.getmembers() if m.isfile()}
        for name, expected_hash in provenance["source_files"].items():
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unsafe retained source path")
            member = members.get(name)
            if member is None:
                missing.append(name)
                continue
            with archive.extractfile(member) as stream:
                actual_hash = hashlib.sha256(stream.read()).hexdigest()
            if actual_hash != expected_hash:
                changed.append(name)
    checks["retained_source_archive_matches"] = not missing and not changed
    return {
        "version": "retained-artifact-review-v1", "synthetic": dataset.synthetic,
        "consistency_checks": checks, "all_consistent": all(checks.values()),
        "observations_replayed": len(observations), "score_identity_mismatches": mismatches,
        "unknown_task_rows": unknown_tasks, "split_counts": {
            split: sum(t.split == split for t in tasks) for split in ("train", "calibration", "pilot", "test")},
        "source_missing": missing, "source_changed": changed,
        "source_archive_sha256": file_hash(source_archive),
        "private_labels_sha256": dataset.labels_sha256, "public_tasks_sha256": dataset.public_sha256,
        "scorer_scope": "Replays the retained local scorer; not an independent scorer validation",
        "authentication_status": "pending independent custodian/reviewer and official source evidence",
        "paid_calls": 0,
        "notice": "Consistency and refitting cannot authenticate origin, license, prices or scientific validity",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("study", "protocol", "quality", "collection", "source_archive"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(audit_retained(args.study, args.protocol, args.quality,
                                   args.collection, args.source_archive), indent=2))


if __name__ == "__main__":
    main()

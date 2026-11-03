"""Prepare pinned official GSM8K inputs; no providers, training or study execution."""

import argparse
import json
import re
import subprocess
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.request import urlopen

from computeflow.research.contracts import DatasetManifest, ResearchTask
from computeflow.research.data import digest, file_hash, load_dataset, numeric
from computeflow.research.numeric_reference import reference_number
from computeflow.research.runner import write_json

ORIGIN = "https://github.com/openai/grade-school-math"
FILES = ("LICENSE", "README.md", "grade_school_math/data/train.jsonl", "grade_school_math/data/test.jsonl")


def normalized(question: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", question).casefold().split())


def group_key(question: str) -> str:
    return digest(re.sub(r"[0-9]+(?:[,.][0-9]+)*", "<number>", normalized(question)))


def prepare_from_snapshot(source: Path, destination: Path, revision: str,
                          verified_on: str, seed: int = 42) -> dict:
    if destination.exists():
        raise ValueError("Prepared destination must not exist; retain earlier revisions")
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Exact official source commit is required")
    license_text = (source / "LICENSE").read_text()
    if "MIT License" not in license_text or "Copyright (c) 2021 OpenAI" not in license_text:
        raise ValueError("Unexpected source license; review before preparation")
    records = []
    for split in ("train", "test"):
        path = source / f"grade_school_math/data/{split}.jsonl"
        for index, line in enumerate(path.read_text().splitlines()):
            row = json.loads(line)
            if (not isinstance(row, dict) or not isinstance(row.get("question"), str)
                    or not row["question"].strip() or not isinstance(row.get("answer"), str)
                    or row["answer"].count("####") != 1):
                raise ValueError(f"Invalid source record {split}:{index}")
            label = row["answer"].split("####")[1].strip()
            if numeric(label) != reference_number(label):
                raise ValueError(f"Scorer disagreement in source label {split}:{index}")
            records.append({"id": f"gsm8k-{split}-{index}", "source_split": split,
                            "question": row["question"], "label": label, "group": group_key(row["question"])})
    if not records or {r["source_split"] for r in records} != {"train", "test"}:
        raise ValueError("Both official source splits are required")
    # Preserve official test groups; exclude development variants of those groups.
    test_groups = {r["group"] for r in records if r["source_split"] == "test"}
    excluded = [r["id"] for r in records if r["source_split"] == "train" and r["group"] in test_groups]
    seen, duplicates, tasks, labels, mapping = {}, [], [], {}, []
    for row in sorted(records, key=lambda r: (r["source_split"] != "test", r["id"])):
        identity = normalized(row["question"])
        if identity in seen and numeric(seen[identity]["label"]) != numeric(row["label"]):
            raise ValueError("Duplicate question with conflicting labels requires resolution")
        if row["id"] in excluded:
            continue
        if identity in seen:
            duplicates.append({"excluded_id": row["id"], "retained_id": seen[identity]["id"]})
            continue
        seen[identity] = row
        bucket = int(digest([seed, row["group"]]), 16) % 10
        split = "test" if row["source_split"] == "test" else (
            "train" if bucket < 7 else "calibration" if bucket < 9 else "pilot")
        prompt = row["question"].strip() + "\nGive the final answer as a decimal number (no units or fractions) on its own line after ####."
        task = ResearchTask(id=row["id"], split=split, family="math", prompt=prompt, expected_format="text")
        tasks.append(task)
        labels[task.id] = row["label"]
        mapping.append({"task_id": task.id, "official_split": row["source_split"],
                        "split": split, "group_sha256": row["group"], "prompt_sha256": digest(prompt)})
    groups = defaultdict(set)
    for row in mapping:
        groups[row["group_sha256"]].add(row["split"])
    if any(len(splits) != 1 for splits in groups.values()):
        raise ValueError("Group split leakage")
    destination.mkdir(mode=0o700, parents=True)
    write_json(destination / "public.json", [t.model_dump() for t in sorted(tasks, key=lambda t: t.id)])
    write_json(destination / "labels.private.json", labels)
    (destination / "LICENSE").write_text(license_text)
    dataset = DatasetManifest(synthetic=False, source=ORIGIN, source_revision=revision, license="MIT",
        public_file="public.json", public_sha256=file_hash(destination / "public.json"),
        labels_file="labels.private.json", labels_sha256=file_hash(destination / "labels.private.json"))
    write_json(destination / "dataset.json", dataset.model_dump())
    receipt = {"version": "gsm8k-preparation-v1", "status": "DRAFT_NOT_STUDY_FROZEN",
        "source": ORIGIN, "source_revision": revision, "verified_on": verified_on,
        "source_repository_status": "archived; latest official HEAD verified at acquisition",
        "source_file_sha256": {name: file_hash(source / name) for name in FILES},
        "license": "MIT; preserve upstream notice and dataset attribution; reviewer confirmation pending",
        "attribution": "Cobbe et al., Training Verifiers to Solve Math Word Problems, 2021, arXiv:2110.14168",
        "seed": seed, "source_counts": dict(Counter(r["source_split"] for r in records)),
        "split_counts": dict(sorted(Counter(t.split for t in tasks).items())),
        "split_rule": "official test retained; source train groups assigned 70/20/10 by SHA-256 modulo 10; proportions approximate",
        "group_rule": "NFKC/casefold/whitespace normalization with digit tokens masked; conservative exact-template grouping",
        "development_ids_excluded_for_test_group_overlap": excluded, "duplicate_question_exclusions": duplicates,
        "group_overlap_count": 0, "split_mapping_sha256": digest(mapping),
        "preparation_source_sha256": file_hash(Path(__file__)),
        "scorer_source_sha256": file_hash(Path(__file__).with_name("data.py")),
        "reference_scorer_source_sha256": file_hash(Path(__file__).with_name("numeric_reference.py")),
        "scorer_scope": "strict decimal final answer; fractions/units/scientific notation rejected; not the official GSM8K harness",
        "remaining_review": ["semantic near-duplicate/group audit", "pretraining contamination/public test limitations",
                             "license/redistribution sign-off", "independent scorer sign-off", "pilot/main sample selection and freeze"],
        "test_access": "labels parsed only for preparation/validation; no generated test responses or model evaluation",
        "provider_calls": 0}
    write_json(destination / "split_mapping.json", mapping)
    write_json(destination / "PREPARATION.json", receipt)
    load_dataset(destination / "dataset.json")
    return receipt


def download_latest(destination: Path, verified_on: str) -> tuple[Path, str]:
    if destination.exists():
        raise ValueError("Source destination must not exist")
    revision = subprocess.check_output(["git", "ls-remote", ORIGIN + ".git", "HEAD"], text=True).split()[0]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Could not resolve official HEAD")
    destination.mkdir(mode=0o700, parents=True)
    for name in FILES:
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(f"https://raw.githubusercontent.com/openai/grade-school-math/{revision}/{name}", timeout=30) as response:
            path.write_bytes(response.read())
    write_json(destination / "SOURCE.json", {"origin": ORIGIN, "revision": revision,
        "verified_on": verified_on, "file_sha256": {name: file_hash(destination / name) for name in FILES}})
    return destination, revision


def verify_package(directory: Path) -> dict:
    source, prepared = directory / "source", directory / "prepared"
    original = json.loads((source / "SOURCE.json").read_text())
    receipt = json.loads((prepared / "PREPARATION.json").read_text())
    if original["origin"] != ORIGIN or receipt["source_revision"] != original["revision"]:
        raise ValueError("Source identity mismatch")
    actual = {name: file_hash(source / name) for name in FILES}
    if actual != original["file_sha256"] or actual != receipt["source_file_sha256"]:
        raise ValueError("Retained source files changed")
    load_dataset(prepared / "dataset.json")
    with tempfile.TemporaryDirectory() as temporary:
        rebuilt = Path(temporary) / "prepared"
        prepare_from_snapshot(source, rebuilt, original["revision"], original["verified_on"], receipt["seed"])
        names = ("public.json", "labels.private.json", "dataset.json", "split_mapping.json", "PREPARATION.json")
        matching = {name: (rebuilt / name).read_bytes() == (prepared / name).read_bytes() for name in names}
    if not all(matching.values()):
        raise ValueError("Preparation or scorer version changed, or prepared artifact mismatch; retain originals and review a new revision")
    return {"status": receipt["status"], "revision": original["revision"],
            "split_counts": receipt["split_counts"], "group_overlap_count": receipt["group_overlap_count"],
            "prepared_artifacts_reproduce": True, "source_hashes_match": True, "provider_calls": 0,
            "notice": "Internal consistency only; independent license/semantic-overlap/scorer review remains"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verified-on")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.check_only:
        print(json.dumps(verify_package(args.destination), indent=2))
        return
    if not args.verified_on or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.verified_on):
        parser.error("Preparation requires --verified-on YYYY-MM-DD")
    if args.destination.exists():
        raise ValueError("Package destination must not exist")
    args.destination.mkdir(mode=0o700, parents=True)
    source, revision = download_latest(args.destination / "source", args.verified_on)
    receipt = prepare_from_snapshot(source, args.destination / "prepared", revision, args.verified_on, args.seed)
    print(json.dumps({"status": receipt["status"], "revision": revision,
        "split_counts": receipt["split_counts"], "group_overlap_count": 0, "provider_calls": 0,
        "dataset_manifest": str(args.destination / "prepared/dataset.json")}, indent=2))


if __name__ == "__main__":
    main()

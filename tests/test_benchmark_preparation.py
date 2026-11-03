"""Synthetic golden cases and import fixtures; no providers or network access."""

import json

import pytest

from computeflow.research.benchmarks import (
    FILES,
    ORIGIN,
    group_key,
    prepare_from_snapshot,
    verify_package,
)
from computeflow.research.contracts import ResearchTask
from computeflow.research.data import external_score, file_hash, load_dataset
from computeflow.research.numeric_reference import reference_score

GOLDEN = [
    ("42", "42", 1), ("-12.5", "-12.50", 1), ("+42", "42", 1),
    ("0.50", ".5", 1), ("5.", "5", 1), ("-0", "0", 1),
    ("1,234.50", "1234.5", 1), ("12,345,678", "12345678", 1),
    (" reason 2 + 3\n#### 5 ", "5", 1), ("00042", "42", 1),
    ("wrong #### 7\n#### 42", "42", 1),  # declared last-marker convention
    ("1,2", "12", 0), ("12,34", "1234", 0), ("1,,000", "1000", 0),
    ("1234,567", "1234567", 0), ("1/2", "0.5", 0), ("3/0", "3", 0),
    ("42 kg", "42", 0), ("$42", "42", 0), ("50%", "50", 0),
    ("4e1", "40", 0), ("NaN", "0", 0), ("Infinity", "0", 0),
    ("42 or 43", "42", 0), ("The answer is 42", "42", 0),
    ("reason 42\n####", "42", 0), (".", "0", 0), ("", "0", 0),
    (None, "42", 0), ("--42", "42", 0), ("٤٢", "42", 0),
    ("41", "42", 0), ("1 000", "1000", 0), ("0.5001", ".5", 0),
]


@pytest.mark.parametrize("answer,label,expected", GOLDEN)
def test_numeric_scorer_golden_agreement(answer, label, expected):
    task = ResearchTask(id="golden", split="train", family="math", expected_format="text", prompt="Synthetic scorer case")
    assert external_score(task, answer, {task.id: label}) == expected
    assert reference_score(answer, label) == expected


def snapshot(tmp_path):
    source = tmp_path / "source"
    (source / "grade_school_math/data").mkdir(parents=True)
    (source / "LICENSE").write_text("MIT License\nCopyright (c) 2021 OpenAI\nSynthetic test fixture, not a license receipt")
    (source / "README.md").write_text("Synthetic fixture")
    train = [{"question": f"Person {chr(65 + i // 26)}{chr(65 + i % 26)} has 5 apples. How many?", "answer": "work\n#### 5"}
             for i in range(80)]
    # Two number variants share a development group; one test variant quarantines its development group.
    train.extend([{"question": "Same template has 1 item?", "answer": "#### 1"},
                  {"question": "Same template has 2 item?", "answer": "#### 2"},
                  {"question": "Reserved template has 3 item?", "answer": "#### 3"}])
    test = [{"question": "Reserved template has 4 item?", "answer": "#### 4"},
            {"question": "Unseen final question?", "answer": "#### 9"}]
    for split, rows in (("train", train), ("test", test)):
        (source / f"grade_school_math/data/{split}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n")
    return source


def test_disjoint_groups_private_labels_and_reproducible_preparation(tmp_path):
    source = snapshot(tmp_path)
    a, b = tmp_path / "a", tmp_path / "b"
    receipt = prepare_from_snapshot(source, a, "a" * 40, "2026-10-07")
    prepare_from_snapshot(source, b, "a" * 40, "2026-10-07")
    manifest, tasks, labels = load_dataset(a / "dataset.json")
    assert not manifest.synthetic and len(tasks) == len(labels)
    assert receipt["development_ids_excluded_for_test_group_overlap"] == ["gsm8k-train-82"]
    mapping = json.loads((a / "split_mapping.json").read_text())
    grouped = [r for r in mapping if r["group_sha256"] == group_key("Same template has 99 item?")]
    assert len({r["split"] for r in grouped}) == 1
    assert {t.split for t in tasks} == {"train", "calibration", "pilot", "test"}
    public = json.loads((a / "public.json").read_text())
    assert all("label" not in t and "answer" not in t for t in public)
    for name in ("public.json", "labels.private.json", "dataset.json", "split_mapping.json", "PREPARATION.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    assert (a / "labels.private.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match="must not exist"):
        prepare_from_snapshot(source, a, "a" * 40, "2026-10-07")


def test_duplicate_label_conflict_requires_resolution(tmp_path):
    source = snapshot(tmp_path)
    path = source / "grade_school_math/data/train.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows.append({**rows[0], "answer": "#### 6"})
    path.write_text("\n".join(json.dumps(r) for r in rows))
    with pytest.raises(ValueError, match="conflicting labels"):
        prepare_from_snapshot(source, tmp_path / "out", "a" * 40, "2026-10-07")


def test_source_requires_reviewed_license_and_valid_label(tmp_path):
    source = snapshot(tmp_path)
    (source / "LICENSE").write_text("Unknown terms")
    with pytest.raises(ValueError, match="license"):
        prepare_from_snapshot(source, tmp_path / "out", "a" * 40, "2026-10-07")


def test_read_only_package_verification_detects_mutation(tmp_path):
    package = tmp_path / "package"
    source = snapshot(package)
    (source / "SOURCE.json").write_text(json.dumps({"origin": ORIGIN,
        "revision": "a" * 40, "verified_on": "2026-10-07",
        "file_sha256": {name: file_hash(source / name) for name in FILES}}))
    prepare_from_snapshot(source, package / "prepared", "a" * 40, "2026-10-07")
    assert verify_package(package)["prepared_artifacts_reproduce"]
    (source / "README.md").write_text("changed")
    with pytest.raises(ValueError, match="source files changed"):
        verify_package(package)


@pytest.mark.parametrize("answer", ["#### 1/2", "#### 1,2", "#### 1 #### 2"])
def test_invalid_source_labels_rejected(tmp_path, answer):
    source = snapshot(tmp_path)
    path = source / "grade_school_math/data/train.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["answer"] = answer
    path.write_text("\n".join(json.dumps(r) for r in rows))
    with pytest.raises(ValueError):
        prepare_from_snapshot(source, tmp_path / "out", "a" * 40, "2026-10-07")

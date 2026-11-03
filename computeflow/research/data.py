"""Checksummed disjoint public tasks and evaluator-only labels; no generated-code execution."""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from computeflow.research.contracts import DatasetManifest, ResearchTask


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dataset(path: Path) -> tuple[DatasetManifest, list[ResearchTask], dict]:
    manifest = DatasetManifest.model_validate_json(path.read_text())
    public, private = path.parent / manifest.public_file, path.parent / manifest.labels_file
    if file_hash(public) != manifest.public_sha256 or file_hash(private) != manifest.labels_sha256:
        raise ValueError("Dataset checksum mismatch")
    tasks = [ResearchTask.model_validate(row) for row in json.loads(public.read_text())]
    labels = json.loads(private.read_text())
    if len({t.id for t in tasks}) != len(tasks) or set(labels) != {t.id for t in tasks}:
        raise ValueError("Labels/task IDs must match exactly and IDs must be unique")
    # Normalized exact duplicates cannot be disguised by IDs, whitespace or a different split.
    prompts = [digest(" ".join(t.prompt.split()).casefold()) for t in tasks]
    if len(prompts) != len(set(prompts)):
        raise ValueError("Duplicate prompts across research tasks are forbidden")
    if not manifest.synthetic and any(t.mock_scenario != "success" for t in tasks):
        raise ValueError("Mock failure scenarios cannot enter real research data")
    for task in tasks:
        label = labels[task.id]
        if task.family == "extraction":
            if task.expected_format != "json" or not isinstance(label, dict):
                raise ValueError("Extraction uses JSON-object exact-match labels")
        else:
            numeric(label)
    return manifest, tasks, labels


def numeric(value) -> Decimal:
    if not isinstance(value, str):
        raise TypeError("Numeric labels/answers must be strings")
    # A final numeric answer is required; do not take an arbitrary number from reasoning prose.
    final = value.rsplit("####", 1)[-1].strip()
    if not re.fullmatch(r"[+-]?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+)", final):
        raise ValueError("Expected a finite numeric final answer")
    final = final.replace(",", "")
    try:
        number = Decimal(final)
    except InvalidOperation as error:
        raise ValueError("Invalid numeric answer") from error
    if not number.is_finite():
        raise ValueError("Expected a finite numeric answer")
    return number


def external_score(task: ResearchTask, answer: str | None, labels: dict) -> int:
    """Invoked only after execution. Hidden labels are not runtime parameters."""
    if answer is None:
        return 0
    try:
        if task.family == "extraction":
            value = json.loads(answer)
            return int(isinstance(value, dict) and digest(value) == digest(labels[task.id]))
        return int(numeric(answer) == numeric(labels[task.id]))
    except (ValueError, TypeError):
        return 0


def public_signal(answer: str | None, finish_reason: str, error: str | None, expected: str) -> str:
    if error:
        return "error"
    if finish_reason == "length":
        return "length"
    if answer is None:
        return "error"
    if expected == "json":
        try:
            json.loads(answer)
        except (ValueError, TypeError):
            return "json_invalid"
        return "json_valid"
    return "stop"

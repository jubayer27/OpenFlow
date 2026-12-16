"""CF-072: provenance-checked, measured routing/decomposition training exports.

No model calls, inferred correctness, fictitious fleet, or synthesized preferences.
Only explicitly licensed training sources in a pinned source manifest are accepted.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import tarfile
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

PIPELINE_VERSION = "brain-training-v2"
ROUTING_SYSTEM_PROMPT = (
    "Select one of the supplied candidate actions for the request. "
    'Return JSON with exactly "model_id" and "generation_settings". '
    "Candidate identities and settings must be copied exactly."
)
HISTORICAL_ROUTING_SYSTEM_PROMPT = (
    "Select one of the supplied historical candidate actions for the request. "
    'Return JSON with exactly "model_id", "generation_settings", and "action_scope". '
    "Copy all three fields exactly from one candidate; unknown settings must remain null. "
    "Do not add explanation or invent settings."
)
DECOMPOSITION_SYSTEM_PROMPT = (
    'Decompose the request. Return JSON with "subtasks", preserving explicit '
    "node_id, sub_prompt and depends_on dependency edges."
)
RECOMMENDED_OPENSOURCE_DATASETS = [
    {
        "hf_id": "NPULH/LLMRouterBench",
        "origin": "https://huggingface.co/datasets/NPULH/LLMRouterBench",
        "revision": "b95870f9e60c589e82f7972c91ffa8de9ca89f85",
        "license": "MIT for original contributions; review third-party components",
        "role": "Measured routing; requires archive adapter and source manifest",
    },
    {
        "hf_id": "microsoft/TaskBench",
        "revision": "d12764a8fa650f49f50507a02c3e707c71c67621",
        "license": "MIT card/root; Apache badge discrepancy unresolved",
        "role": "Evaluation only in this pipeline: published Hub splits are test",
    },
    {
        "hf_id": "withmartian/routerbench",
        "revision": "784021482c3f320c6619ed4b3bb3b41a21424fcb",
        "license": "Dataset permission unverified",
        "role": "Not importable here; pickle loading deliberately unsupported",
    },
]


def canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def required_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {name}")
    return value.strip()


def training_split(value: Any) -> str:
    # Explicit allowlist: unknown/test/validation and sliced test expressions fail closed.
    text = required_text(value, "source split").casefold()
    if text not in {"train", "training"}:
        raise ValueError("Only explicitly declared train/training source splits are permitted")
    return "train"


def prompt_hash(prompt: str) -> str:
    text = " ".join(unicodedata.normalize("NFKC", prompt).casefold().split())
    return hashlib.sha256(text.encode()).hexdigest()


def template_hash(prompt: str) -> str:
    text = " ".join(unicodedata.normalize("NFKC", prompt).casefold().split())
    return hashlib.sha256(re.sub(r"\d+(?:[.,]\d+)*", "<n>", text).encode()).hexdigest()


def number(value: Any, name: str, *, binary: bool = False) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        if binary:
            return float(value)
        raise ValueError(f"Invalid {name}")
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid {name}")
    if binary and value not in (0, 1):
        raise ValueError("Binary correctness requires an observed 0 or 1; no threshold inference")
    return float(value)


def token_count(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid {name}: usage must be a nonnegative integer or null")
    return value


def action_identity(row: dict) -> dict:
    settings = row.get("generation_settings")
    if row.get("action_scope") == "historical_model_only":
        if settings is not None:
            raise ValueError("Historical model-only actions must retain unknown settings as null")
        return {
            "model_id": required_text(row.get("model_id"), "model_id"),
            "generation_settings": None,
            "action_scope": "historical_model_only",
        }
    if row.get("action_scope") is not None:
        raise ValueError("Unsupported action scope")
    if not isinstance(settings, dict) or not settings:
        raise ValueError("Exact generation_settings are required for every action")
    # Configuration is a public whitelist, never raw provider headers or credentials.
    allowed = {
        "max_new_tokens",
        "max_tokens",
        "max_output_tokens",
        "temperature",
        "top_p",
        "top_k",
        "seed",
        "reasoning_effort",
        "stop",
        "model_revision",
    }
    if set(settings) - allowed:
        raise ValueError("Unsupported generation setting; credentials/raw metadata are forbidden")
    for key, value in settings.items():
        if key in {"max_new_tokens", "max_tokens", "max_output_tokens", "top_k"}:
            if type(value) is not int or value < 1:
                raise ValueError("Token limits/top_k must be positive integers")
        elif key in {"temperature", "top_p"}:
            if number(value, key) is None or (key == "top_p" and value > 1):
                raise ValueError("Invalid sampling setting")
        elif key == "seed" and type(value) is not int:
            raise ValueError("Seed must be an integer")
        elif key in {"reasoning_effort", "model_revision"}:
            required_text(value, key)
        elif key == "stop" and not (
            isinstance(value, str)
            or (isinstance(value, list) and all(isinstance(v, str) for v in value))
        ):
            raise ValueError("Invalid stop setting")
    caps = {"max_new_tokens", "max_tokens", "max_output_tokens"} & set(settings)
    if len(caps) != 1:
        raise ValueError("Specify exactly one observed output token limit; do not infer a cap")
    canonical(settings)
    return {
        "model_id": required_text(row.get("model_id"), "model_id"),
        "generation_settings": settings,
    }


def normalize_record(row: dict, source: dict) -> dict:
    training_split(row.get("split"))
    prompt = required_text(row.get("prompt"), "original public prompt")
    task_id = required_text(
        str(row["task_id"]) if row.get("task_id") is not None else None, "task_id"
    )
    common = {
        "prompt": prompt,
        "task_id": task_id,
        "dataset": source["dataset"],
        "source_id": source["source_id"],
        "source_split": "train",
        "provenance_sha256": source["payload_sha256"],
        "prompt_hash": prompt_hash(prompt),
        "template_hash": template_hash(prompt),
    }
    if source["objective"] == "decomposition":
        nodes = row.get("subtasks")
        if not isinstance(nodes, list) or not nodes:
            raise ValueError("Decomposition requires explicitly annotated subtasks")
        cleaned, seen = [], set()
        for node in nodes:
            if not isinstance(node, dict):
                raise TypeError("Subtasks must be objects")
            node_id = required_text(node.get("node_id"), "node_id")
            dependencies = node.get("depends_on")
            if (
                node_id in seen
                or not isinstance(dependencies, list)
                or len(set(dependencies)) != len(dependencies)
                or any(dep not in seen for dep in dependencies)
            ):
                raise ValueError(
                    "DAG must have unique, topologically ordered nodes and valid edges"
                )
            cleaned.append(
                {
                    "node_id": node_id,
                    "sub_prompt": required_text(node.get("sub_prompt"), "sub_prompt"),
                    "depends_on": dependencies,
                }
            )
            seen.add(node_id)
        return {**common, "subtasks": cleaned}
    action = action_identity(row)
    score = number(row.get("correct"), "correct", binary=True)
    return {
        **common,
        **action,
        "score_definition": required_text(source.get("score_definition"), "score_definition"),
        "correct": None if score is None else bool(score),
        "cost_usd": number(row.get("cost_usd"), "cost_usd"),
        "input_tokens": token_count(row.get("input_tokens"), "input_tokens"),
        "output_tokens": token_count(row.get("output_tokens"), "output_tokens"),
        "latency_ms": number(row.get("latency_ms"), "latency_ms"),
    }


def load_records_from_local_file(path: Path) -> list[dict]:
    """Read tables, enforcing training eligibility for every format (no implicit split)."""
    if path.suffix == ".jsonl":
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    elif path.suffix == ".json":
        value = json.loads(path.read_text())
        rows = value if isinstance(value, list) else value.get("rows")
    elif path.suffix == ".csv":
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        # Decode only declared schema fields, never infer types from arbitrary text.
        for row in rows:
            for field in (
                "generation_settings",
                "subtasks",
                "correct",
                "cost_usd",
                "input_tokens",
                "output_tokens",
                "latency_ms",
            ):
                if field in row:
                    row[field] = json.loads(row[field]) if row[field].strip() else None
    elif path.suffix == ".parquet":
        import pyarrow.parquet as pq

        rows = pq.read_table(path).to_pylist()
    else:
        raise ValueError("Unsupported input; use JSON/JSONL/CSV/Parquet, never pickle")
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("Expected a list of row objects")
    for row in rows:
        training_split(row.get("split"))
    return rows


def _llmrouterbench_rows(value: dict, source: dict) -> list[dict]:
    """Map the pinned upstream RecordResult schema; never use aggregate metrics as labels."""
    training_split(value.get("split"))
    if value.get("dataset_name") != source["dataset"] or value.get("demo", False):
        raise ValueError("Dataset mismatch or demo result")
    model = required_text(value.get("model_name"), "model_name")
    if model != source.get("model_id"):
        raise ValueError("Source manifest must pin the result model_id")
    if value.get("generation_settings") is not None and (
        value["generation_settings"] != source.get("generation_settings")
    ):
        raise ValueError("Source settings disagree with result settings")
    records = value.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("No per-example records; aggregate-only results cannot train routing")
    rows = []
    for record in records:
        # origin_query is the original request; collector prompt may include exemplars/answers.
        rows.append(
            {
                "task_id": record.get("index"),
                "prompt": record.get("origin_query"),
                "split": value["split"],
                "model_id": model,
                "generation_settings": source.get("generation_settings"),
                "correct": record.get("score"),
                "cost_usd": record.get("cost") if source.get("cost_currency") == "USD" else None,
                "input_tokens": record.get("prompt_tokens"),
                "output_tokens": record.get("completion_tokens"),
                "latency_ms": record.get("latency_ms"),
            }
        )
    return rows


def _validate_member_name(name: str) -> None:
    member_path = PurePosixPath(name)
    if member_path.is_absolute() or ".." in member_path.parts or not name.endswith(".json"):
        raise ValueError("Unsafe or unsupported archive member")


def import_source_manifest(path: Path) -> tuple[list[dict], dict]:
    """Read only explicitly selected, hash-pinned and licensed training payloads.

    Archives are scanned once per payload, not decompressed once per model file.
    """
    manifest_sha = file_sha256(path)
    manifest = json.loads(path.read_text())
    if manifest.get("version") != PIPELINE_VERSION:
        raise ValueError("Unsupported source manifest version")
    if manifest.get("objective") not in {"routing", "decomposition"}:
        raise ValueError("Specify routing or decomposition objective")
    if (
        not isinstance(manifest.get("overlap_review"), str)
        or not manifest["overlap_review"].strip()
    ):
        raise ValueError("Record overlap review scope/limitations before export")
    for field in ("reserved_prompt_hashes", "reserved_template_hashes"):
        values = manifest.get(field, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
            for value in values
        ):
            raise ValueError("Reserved evaluation hashes must be a list of SHA-256 values")
    sources = manifest.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("A nonempty sources list is required")
    rows, receipts, hashed = [], [], {}
    source_ids, by_payload = set(), defaultdict(list)
    for original in sources:
        source = dict(original)
        training_split(source.get("split"))
        for field in ("source_id", "dataset", "origin", "revision", "license", "license_review"):
            required_text(source.get(field), field)
        if source["source_id"] in source_ids:
            raise ValueError("Duplicate source_id")
        source_ids.add(source["source_id"])
        if not re.fullmatch(r"[0-9a-f]{40,64}", source["revision"]):
            raise ValueError("Pin exact source revision/hash, not a branch, date or paper ID")
        if (
            source.get("score_semantics") != "binary_correctness"
            and manifest["objective"] == "routing"
        ):
            raise ValueError("Routing sources require reviewed binary_correctness score semantics")
        payload = (path.parent / required_text(source.get("path"), "path")).resolve()
        if (path.parent / source["path"]).is_symlink() or not payload.is_file():
            raise ValueError("Input must be a regular file")
        if payload not in hashed:
            hashed[payload] = file_sha256(payload)
        if hashed[payload] != source.get("sha256"):
            raise ValueError("Source SHA-256 mismatch")
        source["payload_sha256"] = hashed[payload]
        source["objective"] = manifest["objective"]
        if source["objective"] == "routing":
            required_text(source.get("score_definition"), "score_definition")
        if source.get("schema") == "llmrouterbench":
            if source["objective"] != "routing":
                raise ValueError(
                    "LLMRouterBench supplies routing outcomes, not decomposition labels"
                )
            required_text(source.get("settings_origin"), "settings_origin")
            if source.get("cost_currency") not in {None, "USD"}:
                raise ValueError("Only explicitly declared USD source costs are supported")
        elif source.get("schema") != "normalized":
            raise ValueError("Unsupported schema; use llmrouterbench or normalized")
        if payload.name.endswith(".tar.gz"):
            if source["schema"] != "llmrouterbench":
                raise ValueError("Archive requires the llmrouterbench schema")
            _validate_member_name(required_text(source.get("member"), "member"))
            required_text(source.get("member_sha256"), "member_sha256")
        by_payload[payload].append(source)
        receipts.append(original)

    def consume(value, source):
        records = _llmrouterbench_rows(value, source)
        rows.extend(normalize_record(row, source) for row in records)

    for payload, selected in by_payload.items():
        if payload.name.endswith(".tar.gz"):
            members = {source["member"]: source for source in selected}
            if len(members) != len(selected):
                raise ValueError("Duplicate selected archive member")
            seen = set()
            # Never extract paths/links. Unselected member payloads are not parsed.
            with tarfile.open(payload, "r:gz") as archive:
                for member in archive:
                    if member.name not in members:
                        continue
                    if member.name in seen:
                        raise ValueError("Archive member duplicated")
                    seen.add(member.name)
                    if not member.isfile() or member.size > 128 * 1024 * 1024:
                        raise ValueError("Archive member must be a bounded regular JSON file")
                    source = members[member.name]
                    with archive.extractfile(member) as stream:
                        raw = stream.read()
                    if hashlib.sha256(raw).hexdigest() != source["member_sha256"]:
                        raise ValueError("Archive member SHA-256 mismatch")
                    consume(json.loads(raw), source)
            if seen != set(members):
                raise ValueError("Selected archive member missing")
        else:
            if len(selected) != 1:
                raise ValueError("Select a regular payload only once")
            source = selected[0]
            if source["schema"] == "llmrouterbench":
                consume(json.loads(payload.read_text()), source)
            else:
                rows.extend(
                    normalize_record(row, source) for row in load_records_from_local_file(payload)
                )
        if file_sha256(payload) != hashed[payload]:
            raise ValueError("Source changed during import")
    if file_sha256(path) != manifest_sha:
        raise ValueError("Source manifest changed during import")
    if not rows:
        raise ValueError("No training-eligible records")
    provenance = {
        "version": PIPELINE_VERSION,
        "objective": manifest["objective"],
        "source_manifest_sha256": manifest_sha,
        "sources": receipts,
        "overlap_review": manifest["overlap_review"],
        "reserved_prompt_hashes": manifest.get("reserved_prompt_hashes", []),
        "reserved_template_hashes": manifest.get("reserved_template_hashes", []),
    }
    # Provenance and normalized records are order-stable for a fixed manifest/payload.
    return rows, provenance


def grouped_partitions(
    rows: list[dict],
    *,
    seed: int = 42,
    reserved_prompt_hashes: list[str] = (),
    reserved_template_hashes: list[str] = (),
) -> dict[str, list[dict]]:
    """Connected grouping by task ID, exact prompt and numeric template across sources."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owners = {}
    prompt_denied, template_denied = set(reserved_prompt_hashes), set(reserved_template_hashes)
    for i, row in enumerate(rows):
        training_split(row.get("source_split"))
        if row["prompt_hash"] in prompt_denied or row["template_hash"] in template_denied:
            raise ValueError("Input overlaps a reserved evaluation prompt/template")
        keys = [
            ("task", row["dataset"], row["task_id"]),
            ("prompt", row["prompt_hash"]),
            ("template", row["template_hash"]),
        ]
        for key in keys:
            if key in owners:
                parent[find(i)] = find(owners[key])
            owners[key] = i
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[find(i)].append(row)
    stable = []
    for group in groups.values():
        group_id = digest(sorted({r["prompt_hash"] for r in group}))
        stable.append((digest([seed, group_id]), group_id, group))
    stable.sort()
    if len(stable) < 4:
        raise ValueError(
            "Need at least four independent task groups for train/calibration/development"
        )
    holdout = max(1, len(stable) // 10)
    out = {"train": [], "calibration": [], "development": []}
    for i, (_, group_id, group) in enumerate(stable):
        split = "calibration" if i < holdout else ("development" if i < 2 * holdout else "train")
        out[split].extend({**row, "group_id": group_id} for row in group)
    return out


def routing_examples(
    rows: list[dict], *, success_tie_policy: str = "known_cost", seed: int = 42
) -> tuple[list[dict], list[dict], dict]:
    """Binary quality first, then known observed cost. DPO uses strict Pareto dominance.

    Preferences select complete actions, not conditional repair/rescue outcomes.
    Missing cost prohibits pairwise cost dominance; no imputation is performed.
    """
    if success_tie_policy not in {"known_cost", "seeded_success"}:
        raise ValueError("Unknown success tie policy")
    if success_tie_policy == "seeded_success" and any(
        r.get("action_scope") != "historical_model_only" for r in rows
    ):
        raise ValueError("Seeded success is only for explicitly historical model-only studies")
    panels = defaultdict(list)
    for row in rows:
        panels[row["prompt_hash"]].append(row)
    sft, dpo = [], []
    skipped = defaultdict(int)
    for panel in panels.values():
        comparisons = {(r["dataset"], r["score_definition"]) for r in panel}
        if len(comparisons) != 1:
            raise ValueError(
                "Prompt spans different datasets/scorers; review and deduplicate first"
            )
        by_action = {}
        for row in panel:
            action = action_identity(row)
            key = digest(action)
            if key in by_action:
                raise ValueError(
                    "Repeated action for one prompt; select one measured run explicitly"
                )
            by_action[key] = row
        actions = sorted(by_action.values(), key=lambda r: canonical(action_identity(r)))
        if len(actions) < 2 or any(r["correct"] is None for r in actions):
            skipped["incomplete_or_unknown_score_panel"] += 1
            continue
        winners = [r for r in actions if r["correct"] is True]
        if not winners:
            skipped["no_successful_action"] += 1
            continue
        if (
            success_tie_policy == "known_cost"
            and len(winners) > 1
            and any(r["cost_usd"] is None for r in winners)
        ):
            skipped["unknown_cost_among_successful_actions"] += 1
            continue
        chosen = min(
            winners,
            key=(
                (lambda r: digest([seed, r["prompt_hash"], action_identity(r)]))
                if success_tie_policy == "seeded_success"
                else (lambda r: (r["cost_usd"] or 0, canonical(action_identity(r))))
            ),
        )
        historical = chosen.get("action_scope") == "historical_model_only"
        if any((r.get("action_scope") == "historical_model_only") != historical for r in actions):
            raise ValueError("Separate historical model-only and exact-settings panels")
        prompt = [
            {
                "role": "system",
                "content": (
                    HISTORICAL_ROUTING_SYSTEM_PROMPT if historical else ROUTING_SYSTEM_PROMPT
                ),
            },
            {
                "role": "user",
                "content": canonical(
                    {
                        "request": chosen["prompt"],
                        "candidate_actions": [action_identity(r) for r in actions],
                    }
                ),
            },
        ]
        completion = [{"role": "assistant", "content": canonical(action_identity(chosen))}]
        sft.append({"messages": prompt + completion})
        for rejected in actions:
            if (
                chosen.get("action_scope") == "historical_model_only"
                or rejected.get("action_scope") == "historical_model_only"
                or rejected is chosen
                or chosen["cost_usd"] is None
                or rejected["cost_usd"] is None
            ):
                continue
            # Explicit Pareto rule: at least as good, no more expensive, strict on one axis.
            if (
                int(chosen["correct"]) >= int(rejected["correct"])
                and chosen["cost_usd"] <= rejected["cost_usd"]
                and (
                    chosen["correct"] != rejected["correct"]
                    or chosen["cost_usd"] < rejected["cost_usd"]
                )
            ):
                dpo.append(
                    {
                        "prompt": prompt,
                        "chosen": completion,
                        "rejected": [
                            {"role": "assistant", "content": canonical(action_identity(rejected))}
                        ],
                    }
                )
    return sft, dpo, dict(skipped)


def prepare_imported_dataset_for_training(
    records: list[dict], source_labels: dict, output_dir: Path, *, seed: int = 42
) -> dict:
    """Validate entirely before publishing a new immutable export directory."""
    if not isinstance(source_labels, dict) or source_labels.get("version") != PIPELINE_VERSION:
        raise ValueError("Use import_source_manifest; legacy unverified source labels are rejected")
    if output_dir.exists():
        raise FileExistsError("Output already exists; use a new dataset revision directory")
    partitions = grouped_partitions(
        records,
        seed=seed,
        reserved_prompt_hashes=source_labels["reserved_prompt_hashes"],
        reserved_template_hashes=source_labels["reserved_template_hashes"],
    )
    exports, stats, split_map = {}, {}, {}
    for split, rows in partitions.items():
        if source_labels["objective"] == "routing":
            sft, dpo, skipped = routing_examples(rows)
        else:
            sft = [
                {
                    "messages": [
                        {"role": "system", "content": DECOMPOSITION_SYSTEM_PROMPT},
                        {"role": "user", "content": canonical({"request": r["prompt"]})},
                        {"role": "assistant", "content": canonical({"subtasks": r["subtasks"]})},
                    ]
                }
                for r in rows
            ]
            dpo, skipped = [], {}
        if not sft:
            raise ValueError(f"No eligible SFT examples in {split}; inspect scores/panel coverage")
        exports[f"sft_{split}.jsonl"] = sft
        exports[f"dpo_{split}.jsonl"] = dpo
        stats[split] = {
            "records": len(rows),
            "groups": len({r["group_id"] for r in rows}),
            "sft_examples": len(sft),
            "dpo_pairs": len(dpo),
            "skipped": skipped,
        }
        for row in rows:
            split_map[row["group_id"]] = split
    manifest = {
        "dataset_version": PIPELINE_VERSION,
        "objective": source_labels["objective"],
        "seed": seed,
        "sources": source_labels,
        "selection_rule": "binary quality first, then known observed cost; DPO strict Pareto",
        "scope": "historical action selection; no runtime quality or rescue calibration",
        "splits": stats,
        "split_map": split_map,
        "input_missingness": {
            key: sum(r.get(key) is None for r in records)
            for key in ("correct", "cost_usd", "input_tokens", "output_tokens", "latency_ms")
        }
        if source_labels["objective"] == "routing"
        else {},
        "input_records_sha256": digest(records),
        "files": {},
    }
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".brain-export-", dir=output_dir.parent))
    try:
        for name, rows in exports.items():
            file = temp / name
            file.write_text("".join(canonical(r) + "\n" for r in rows))
            manifest["files"][name] = file_sha256(file)
        (temp / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        # Refuse replacing a concurrently created directory as well.
        output_dir.mkdir()
        for file in temp.iterdir():
            file.rename(output_dir / file.name)
    finally:
        shutil.rmtree(temp)
    return manifest


def verify_training_receipt(root: Path) -> dict:
    """Verify a completed local adapter before loading; no base-model fallback."""
    receipt = json.loads((root / "training_receipt.json").read_text())
    if receipt.get("status") != "completed":
        raise ValueError("Training did not complete")
    adapter = receipt.get("adapter_dir")
    if adapter not in {"sft_lora_adapter", "dpo_lora_adapter"}:
        raise ValueError("Unknown adapter directory")
    source = receipt.get("model_source", {})
    required_text(source.get("model_id"), "model_id")
    if not re.fullmatch(r"[a-f0-9]{40}", source.get("revision", "")):
        raise ValueError("Invalid trained base revision")
    hashes = receipt.get("artifact_hashes", {})
    required = {f"{adapter}/adapter_config.json", f"{adapter}/adapter_model.safetensors"}
    if not required.issubset(hashes):
        raise ValueError("Missing adapter artifact hashes")
    for name, expected in hashes.items():
        file = root / name
        if root.resolve() not in file.resolve().parents or file.is_symlink():
            raise ValueError("Invalid artifact path")
        if file_sha256(file) != expected:
            raise ValueError("Trained artifact SHA-256 mismatch")
    return receipt


# Fail explicitly instead of silently training/calibrating from the previous invented labels.
def extract_empirical_outcomes_from_row(row: dict) -> list[dict]:
    action = action_identity(row)
    return [
        {
            **action,
            "correct": number(row.get("correct"), "correct", binary=True),
            "rescue_gain": None,
            "harm": None,
            "step_verified": None,
        }
    ]


def fit_brain_artifact_from_records(*args, **kwargs):
    raise ValueError(
        "Tier-only runtime calibration is unsupported; use exact-action training exports"
    )


def convert_row_to_bard_sr_training_pair(*args, **kwargs):
    raise ValueError("Heuristic preference synthesis removed; use measured routing_examples")


def import_opensource_datasets(*args, **kwargs):
    raise ValueError("Unpinned direct import removed; use import_source_manifest")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--list-recommended", action="store_true")
    args = parser.parse_args(argv)
    if args.list_recommended:
        print(json.dumps(RECOMMENDED_OPENSOURCE_DATASETS, indent=2))
        return 0
    if not args.source_manifest or not args.output_dir:
        parser.error("--source-manifest and a new --output-dir are required")
    records, sources = import_source_manifest(args.source_manifest)
    manifest = prepare_imported_dataset_for_training(
        records, sources, args.output_dir, seed=args.seed
    )
    print(json.dumps(manifest["splits"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""CF-087: label-isolated preparation for source-specific subtask tier supervision."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

SOURCE_SHA256 = "7e2870b5e2e5c801f6444c05a4311c9c9010e965016f6938f0bb5abc226252d0"
DIMENSION = 4096


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def template(text):
    return re.sub(r"\d+(?:[.,]\d+)*", "<number>", normalized(text))


def input_only(row):
    messages = row["messages"]
    if not isinstance(messages, list) or not messages:
        raise ValueError("Missing prefix")
    allowed = {"role", "content", "tool_call_id", "tool_calls", "function_call", "reasoning"}
    for message in messages:
        if not isinstance(message, dict) or not set(message) <= allowed:
            raise ValueError("Unsupported message field")
        if message.get("role") not in {"system", "user", "assistant", "tool", "function"}:
            raise ValueError("Unsupported message role")
    return {"messages": messages}


def identity_keys(row):
    domain, instance = row["benchmark"], row["instance_id"]
    if domain not in {"swebench", "bfcl", "mtrag", "qmsum", "pinchbench"}:
        raise ValueError("Unreviewed component")
    root = instance
    if domain == "mtrag":
        match = re.fullmatch(r"(.+)_turn_\d+", instance)
        if not match:
            raise ValueError("Unrecognized conversation identity")
        root = match[1]
    elif domain == "qmsum":
        match = re.fullmatch(r"(.+)_(?:gen|spec)_\d+", instance)
        if not match:
            raise ValueError("Unrecognized meeting identity")
        root = match[1]
    elif domain == "bfcl":
        match = re.fullmatch(r"live_[a-z_]+_\d+-(\d+)-\d+", instance)
        if match:
            root = "live-collection-" + match[1]
    packet = input_only(row)
    first_user = next((m["content"] for m in packet["messages"] if m["role"] == "user"), None)
    if isinstance(first_user, list):
        if any(
            not isinstance(block, dict)
            or block.get("type") != "text"
            or not isinstance(block.get("text"), str)
            for block in first_user
        ):
            raise ValueError("Unsupported non-text user content")
        first_user = "\n".join(block["text"] for block in first_user)
    if not isinstance(first_user, str) or not first_user.strip():
        raise ValueError("Missing first user instruction")
    full = canonical(packet)
    return [
        digest(["instance", domain, instance]),
        digest(["root", domain, root]),
        digest(["request", normalized(first_user)]),
        digest(["template", template(first_user)]),
        digest(["prefix", normalized(full)]),
        digest(["prefix-template", template(full)]),
    ]


def assign_roles(rows):
    """Never access target fields in this function."""
    parent = list(range(len(rows)))

    def find(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, row in enumerate(rows):
        for key in identity_keys(row):
            if key in seen:
                parent[find(i)] = find(seen[key])
            else:
                seen[key] = i
    groups = defaultdict(list)
    for i in range(len(rows)):
        groups[find(i)].append(i)
    strata = defaultdict(list)
    for indices in groups.values():
        group_id = digest(sorted(rows[i]["id"] for i in indices))
        domains = tuple(sorted({rows[i]["benchmark"] for i in indices}))
        strata[domains].append((group_id, indices))
    role_map = {}
    for groups_in_stratum in strata.values():
        ordered = sorted(groups_in_stratum, key=lambda item: digest(["seed42", item[0]]))
        n = len(ordered)
        if n < 4:
            raise ValueError("Too few independent groups to allocate four roles")
        train_end = min(int(n * 0.7), n - 3)
        cal_end = min(train_end + max(1, int(n * 0.1)), n - 2)
        dev_end = min(cal_end + max(1, int(n * 0.1)), n - 1)
        for rank, (group_id, indices) in enumerate(ordered):
            role = (
                "train"
                if rank < train_end
                else "calibration"
                if rank < cal_end
                else "development"
                if rank < dev_end
                else "final"
            )
            for i in indices:
                identifier = rows[i]["id"]
                if identifier in role_map:
                    raise ValueError("Duplicate row identity")
                role_map[identifier] = {"group_id": group_id, "role": role}
    return role_map


def features(packet):
    """Scan every supplied message without truncation; only hashed text is encoded."""
    words = re.findall(
        r"\d+(?:[.,]\d+)*|[a-z_]+", unicodedata.normalize("NFKC", canonical(packet)).casefold()
    )
    words = ["<number>" if w[0].isdigit() else w for w in words]
    counts = Counter()
    for key in ["u:" + w for w in words] + ["b:" + a + "\x1f" + b for a, b in pairwise(words)]:
        raw = hashlib.blake2b(key.encode(), digest_size=8).digest()
        counts[int.from_bytes(raw[:4], "little") % DIMENSION] += 1 if raw[7] & 1 else -1
    clipped = {i: max(-3, min(3, value)) for i, value in counts.items() if value}
    norm = math.sqrt(sum(v * v for v in clipped.values()))
    return {i: v / norm for i, v in clipped.items()} if norm else {}


def prepare(source: Path, output: Path, private_final: Path, protocol: Path):
    if output.exists() or private_final.exists():
        raise ValueError("Export exists; use a new study revision")
    if file_hash(source) != SOURCE_SHA256:
        raise ValueError("Source hash mismatch")
    lines = source.read_text().splitlines()
    rows = [json.loads(line) for line in lines]
    if len(rows) != 970:
        raise ValueError("Source row count mismatch")
    roles = assign_roles(rows)
    output.mkdir(parents=True, mode=0o700)
    (output / "role_map.json").write_text(canonical(roles) + "\n")
    (output / "protocol.md").write_bytes(protocol.read_bytes())
    # Above is durably written before any target extraction below.
    private_final.mkdir(parents=True, mode=0o700)
    os.chmod(private_final, 0o700)
    handles = {
        role: (output / (role + ".jsonl")).open("x")
        for role in ["train", "calibration", "development"]
    }
    final_path = private_final / "sealed_source_rows.jsonl"
    counts, groups, domains, byte_lengths = Counter(), defaultdict(set), defaultdict(Counter), []
    try:
        with final_path.open("x") as hidden:
            os.chmod(final_path, 0o600)
            for raw, row in zip(lines, rows):
                assignment = roles[row["id"]]
                role, group = assignment["role"], assignment["group_id"]
                counts[role] += 1
                groups[role].add(group)
                domains[role][row["benchmark"]] += 1
                if role == "final":
                    hidden.write(raw + "\n")  # Copy blind; do not read target fields.
                    continue
                tier, name = row["target_tier_id"], row["target_tier"]
                if type(tier) is not int or tier < 0 or not isinstance(name, str):
                    raise ValueError("Invalid non-final target")
                packet = input_only(row)
                byte_lengths.append(len(canonical(packet).encode()))
                record = {
                    "row_id": digest(row["id"]),
                    "group_id": group,
                    "role": role,
                    "inputs": packet,
                    "target_tier_id": tier,
                    "target_tier": name,
                }
                handles[role].write(canonical(record) + "\n")
    finally:
        for handle in handles.values():
            handle.close()
    manifest = {
        "schema": "twin-tier-study-v1",
        "source_sha256": file_hash(source),
        "source_revision": "c2907f006455d9d3b4bf69472a527536c7baa195",
        "protocol_sha256": file_hash(protocol),
        "counts": dict(counts),
        "groups": {role: len(value) for role, value in groups.items()},
        "source_counts": {role: dict(value) for role, value in domains.items()},
        "nonfinal_prefix_bytes_min_max": [min(byte_lengths), max(byte_lengths)],
        "final_target_access": False,
        "final_path": str(final_path),
        "files": {p.name: file_hash(p) for p in output.iterdir() if p.is_file()},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def load_role(root: Path, role: str):
    if role not in {"train", "calibration", "development"}:
        raise ValueError("Final role access is forbidden")
    manifest = json.loads((root / "manifest.json").read_text())
    roles_path = root / "role_map.json"
    if file_hash(roles_path) != manifest["files"]["role_map.json"]:
        raise ValueError("Role map hash mismatch")
    path = root / (role + ".jsonl")
    if file_hash(path) != manifest["files"][path.name]:
        raise ValueError("Role file hash mismatch")
    roles = {digest(key): value for key, value in json.loads(roles_path.read_text()).items()}
    rows = [json.loads(line) for line in path.open()]
    for row in rows:
        if row["role"] != role or roles.get(row["row_id"]) != {
            "role": role,
            "group_id": row["group_id"],
        }:
            raise ValueError("Role/group mismatch")
        if set(row["inputs"]) != {"messages"}:
            raise ValueError("Unexpected online feature fields")
    if len(rows) != manifest["counts"][role]:
        raise ValueError("Role count mismatch")
    return rows

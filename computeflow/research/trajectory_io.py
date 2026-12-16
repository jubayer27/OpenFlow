"""Read-only, explicitly scoped CF-080 export and bundle checking.

Final-task authorization is checked before opening memory/accounting payloads.
No evaluator, provider or training is launched by these tools.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import Field

from computeflow.learned_selector import canonical, file_hash
from computeflow.research.trajectories import (
    Audit,
    ExternalOutcome,
    Invalidation,
    Snapshot,
    SplitRegistry,
    Step,
    Strict,
    Trajectory,
    decision_features,
    load_registry,
    read_jsonl,
    require,
    validate_outcomes,
    validate_trajectory,
)


class Manifest(Strict):
    schema_version: Literal["trajectory-bundle-v1"] = Field(alias="schema")
    scope: Literal["synthetic_workflow_evidence"]
    revision: str = Field(min_length=1)
    files: dict[str, str]
    external_outcomes_included: Literal[False]


def readonly(path: Path):
    require(path.is_file() and not path.is_symlink(), "Missing or symlinked source file")
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)


def export_trajectory(
    memory_dir: Path,
    accounting_db: Path,
    registry_path: Path,
    task_sha256: str,
    output: Path,
    *,
    source_origin: str,
    source_revision: str,
    license: str,
    verification_date: str,
) -> dict:
    registry, registry_hash = load_registry(registry_path)
    identity = registry.permit(task_sha256)  # Must happen before any payload access.
    require(not output.exists(), "Output exists; use a new bundle revision")
    require(not memory_dir.is_symlink(), "Memory directory cannot be a symlink")
    lock_path = memory_dir / "execution.lock"
    require(lock_path.is_file() and not lock_path.is_symlink(), "Missing workflow execution lock")
    with lock_path.open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Cannot export a running workflow") from exc
        with (
            readonly(memory_dir / "memory.sqlite3") as memory,
            readonly(accounting_db) as accounting,
        ):
            meta = dict(memory.execute("SELECT key,value FROM metadata"))
            require(
                "definition" in meta, "Legacy run lacks decision/usage evidence; do not infer it"
            )
            definition = json.loads(meta["definition"])
            require(definition["schema"] == "agent-workflow-v2", "Unsupported workflow revision")
            request_id = meta["request_id"]
            events = [
                (seq, kind, json.loads(payload))
                for seq, kind, payload in accounting.execute(
                    "SELECT sequence,event_type,payload_json FROM trace_events WHERE request_id=? "
                    "ORDER BY sequence",
                    (request_id,),
                )
            ]
            finished = [payload for _, kind, payload in events if kind == "agent_finished"]
            require(bool(finished), "Workflow lacks a terminal receipt; resume/reconcile first")
            latest = finished[-1]
            configured = [payload for _, kind, payload in events if kind == "agent_configured"]
            require(
                bool(configured)
                and all(
                    p["contract_sha256"] == meta["contract"]
                    and p["runtime_sha256"] == definition["runtime_sha256"]
                    for p in configured
                ),
                "Configuration receipt mismatch",
            )
            reservations = {
                key: (json.loads(plan), state)
                for key, plan, state in accounting.execute(
                    "SELECT action_id,plan_json,state FROM budget_reservations WHERE request_id=?",
                    (request_id,),
                )
            }

            def artifact(node, version, kind, *, required=True):
                raw = memory.execute(
                    "SELECT id,body,sha256 FROM artifacts WHERE node=? AND version=? AND kind=?",
                    (node, version, kind),
                ).fetchone()
                if raw is None:
                    require(not required, "Missing recorded artifact; no reconstruction allowed")
                    return None
                return {
                    "id": raw[0],
                    "node_id": node,
                    "version": version,
                    "kind": kind,
                    "content": json.loads(raw[1]),
                    "sha256": raw[2],
                }

            attempts = {
                action: (node, version, inp, out, bool(verified), signal, model)
                for node, version, action, model, inp, out, verified, signal in memory.execute(
                    "SELECT node,version,action_id,model_id,input_id,output_id,verified,signal "
                    "FROM attempts"
                )
            }
            steps, invalidations = [], []
            for seq, kind, payload in events:
                if kind == "agent_invalidated":
                    require("root_node_id" in payload, "Legacy invalidation lacks root evidence")
                    invalidations.append(Invalidation(sequence=seq, **payload))
                if kind != "agent_reserved":
                    continue
                action = payload["action_id"]
                require(action in attempts and action in reservations, "Missing actual reservation")
                node, version, inp, out, verified, signal, model = attempts[action]
                decision = artifact(node, version, "decision")
                input_artifact = artifact(node, version, "input")
                output_artifact = artifact(node, version, "output", required=False)
                settlement = artifact(node, version, "settlement")
                require(
                    payload["node_id"] == node
                    and payload["version"] == version
                    and payload.get("decision_artifact") == decision["id"]
                    and payload["input_artifact"] == inp == input_artifact["id"],
                    "Dispatch receipt/artifact mismatch",
                )
                require(
                    (output_artifact["id"] if output_artifact else None) == out,
                    "Output/attempt pointer mismatch",
                )
                require(
                    payload["plan"] == reservations[action][0] == decision["content"]["chosen"]
                    and model == payload["plan"]["model_id"],
                    "Reservation plan mismatch",
                )
                require(
                    settlement["content"]["action_id"] == action
                    and decision["content"]["action_id"] == action
                    and settlement["content"]["verified"] == verified
                    and settlement["content"]["signal"] == signal,
                    "Attempt/settlement mismatch",
                )
                usage = settlement["content"]["usage"]
                state = "settled" if usage is not None and usage["known"] else "uncertain"
                require(reservations[action][1] == state, "Unsettled or inconsistent reservation")
                steps.append(
                    Step(
                        sequence=seq,
                        input=input_artifact,
                        output=output_artifact,
                        decision=decision,
                        settlement=settlement,
                    )
                )
            require(
                {s.decision.content.action_id for s in steps} == set(reservations) == set(attempts),
                "Unrepresented action/receipt/reservation",
            )
            row = accounting.execute(
                "SELECT held_tokens,consumed_tokens,held_micro_usd,"
                "consumed_micro_usd,model_calls,usage_status,verification_calls,"
                "violations_json FROM budget_ledgers WHERE request_id=?",
                (request_id,),
            ).fetchone()
            require(row is not None, "Missing durable ledger")
            final_budget = Snapshot(
                reserved_tokens=row[0],
                consumed_tokens=row[1],
                reserved_micro_usd=row[2],
                consumed_micro_usd=row[3],
                model_calls=row[4],
                usage_status=row[5],
                verification_calls=row[6],
                tool_calls=0,
                violations=json.loads(row[7]),
            )
            current = dict(memory.execute("SELECT node,output_id FROM active"))
            require(set(latest["completed_nodes"]) == set(current), "Stale terminal receipt")
            trajectory = Trajectory(
                schema="agent-trajectory-v1",
                trajectory_id=request_id,
                identity=identity,
                split_registry_sha256=registry_hash,
                synthetic=True,
                definition=definition,
                contract_sha256=meta["contract"],
                steps=steps,
                invalidations=invalidations,
                terminal_reason=latest["reason"],
                final_current=current,
                final_budget=final_budget,
            )
            summary = validate_trajectory(trajectory, registry, registry_hash)
            audit = Audit(
                schema="trajectory-audit-v1",
                trajectory_id=request_id,
                source_origin=source_origin,
                source_revision=source_revision,
                license=license,
                license_review="synthetic_fixture_only",
                verification_date=verification_date,
                source_memory_sha256=file_hash(memory_dir / "memory.sqlite3"),
                accounting_db_sha256=file_hash(accounting_db),
                exporter_sha256=file_hash(Path(__file__)),
            )
    output.mkdir(parents=True, mode=0o700)
    os.chmod(output, 0o700)
    # No external label file is read or created by export.
    records = {
        "online.jsonl": trajectory.model_dump_json() + "\n",
        "audit.jsonl": audit.model_dump_json() + "\n",
        "split_registry.json": registry_path.read_text(),
        "contract.schema.json": json.dumps(
            {
                "online": Trajectory.model_json_schema(),
                "audit": Audit.model_json_schema(),
                "external_outcome": ExternalOutcome.model_json_schema(),
                "split_registry": SplitRegistry.model_json_schema(),
            },
            indent=2,
        )
        + "\n",
    }
    for name, value in records.items():
        path = output / name
        path.write_text(value)
        os.chmod(path, 0o600)
    manifest = Manifest(
        schema="trajectory-bundle-v1",
        scope="synthetic_workflow_evidence",
        revision=output.name,
        external_outcomes_included=False,
        files={name: file_hash(output / name) for name in records},
    )
    (output / "manifest.json").write_text(manifest.model_dump_json(indent=2) + "\n")
    os.chmod(output / "manifest.json", 0o600)
    return {
        "status": "valid",
        "trajectories": 1,
        **summary,
        "manifest_sha256": file_hash(output / "manifest.json"),
        "external_outcomes_opened": False,
    }


def validate_bundle(
    directory: Path, *, outcomes_path: Path | None = None, manifest_sha256: str | None = None
) -> dict:
    if manifest_sha256 is not None:
        require(file_hash(directory / "manifest.json") == manifest_sha256, "Manifest pin mismatch")
    manifest = Manifest.model_validate_json((directory / "manifest.json").read_text())
    expected = {"online.jsonl", "audit.jsonl", "split_registry.json", "contract.schema.json"}
    require(set(manifest.files) == expected, "Unsupported/traversing manifest paths")
    for name, digest in manifest.files.items():
        require(re.fullmatch("[a-f0-9]{64}", digest) is not None, "Invalid manifest digest")
        path = directory / name
        require(not path.is_symlink() and file_hash(path) == digest, "Bundle file hash mismatch")
    registry, registry_hash = load_registry(directory / "split_registry.json")
    rows = read_jsonl(directory / "online.jsonl", Trajectory)
    require(
        bool(rows) and len({r.trajectory_id for r in rows}) == len(rows),
        "Empty/duplicate trajectories",
    )
    results = [validate_trajectory(row, registry, registry_hash) for row in rows]
    audits = read_jsonl(directory / "audit.jsonl", Audit)
    require(
        len(audits) == len(rows)
        and {a.trajectory_id for a in audits} == {r.trajectory_id for r in rows},
        "Missing/duplicate audit rows",
    )
    external_count = 0
    if outcomes_path is not None:
        require(
            outcomes_path.absolute() == (directory / "outcomes.jsonl").absolute()
            and not outcomes_path.is_symlink(),
            "External outcomes must be the bundle-local outcomes.jsonl; arbitrary label paths forbidden",
        )
        external = read_jsonl(outcomes_path, ExternalOutcome)
        validate_outcomes(external, rows)
        external_count = len(external)
    return {
        "status": "valid",
        "trajectories": len(rows),
        "steps": sum(r["steps"] for r in results),
        "external_outcomes_opened": outcomes_path is not None,
        "external_outcome_records": external_count,
        "empirical_training_ready": False,
        "scope": manifest.scope,
        "note": "Synthetic contract evidence only; no measured task-success labels invented.",
    }


def export_features(directory: Path, output: Path):
    validate_bundle(directory)  # Does not open any external outcome file.
    require(not output.exists(), "Feature output exists; choose a new file")
    rows = read_jsonl(directory / "online.jsonl", Trajectory)
    require(all(t.identity.split == "train" for t in rows), "Feature export is TRAIN-only")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        os.chmod(output, 0o600)
        for trajectory in rows:
            for step in trajectory.steps:
                stream.write(
                    canonical(
                        {
                            "trajectory_id": trajectory.trajectory_id,
                            "action_id": step.decision.content.action_id,
                            "features": decision_features(step).model_dump(mode="json"),
                        }
                    )
                    + "\n"
                )
    return {
        "feature_rows": sum(len(t.steps) for t in rows),
        "external_outcomes_opened": False,
        "targets_included": False,
        "sha256": file_hash(output),
    }

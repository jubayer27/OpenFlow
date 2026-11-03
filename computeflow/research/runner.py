"""Single-owner, capped research collection with durable admission and no blind paid retries."""

import csv
import fcntl
import json
import os
import random
import subprocess
from collections.abc import Callable
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from computeflow.contracts import ExecuteRequest, PolicyConfig
from computeflow.controller import create_request, execute
from computeflow.generation import provider_settings
from computeflow.planner import plan, profile
from computeflow.policies import checksum, ensure_defaults
from computeflow.registry import catalog
from computeflow.research.contracts import ResearchProtocol, SpendAuthorization
from computeflow.research.data import digest, external_score, file_hash, load_dataset, public_signal
from computeflow.research.quality import fit_quality, load_quality
from computeflow.storage import Store


def write_json(path: Path, value) -> None:
    temporary = path.with_name(path.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(value, output, sort_keys=True, indent=2, allow_nan=False)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def provenance() -> dict:
    root = Path(__file__).resolve().parents[2]
    paths = sorted((root / "computeflow").rglob("*.py")) + [root / "uv.lock", root / "package-lock.json"]
    hashes = {str(p.relative_to(root)): file_hash(p) for p in paths if p.is_file()}
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root))
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    return {"git_sha": commit, "dirty": dirty, "source_files": hashes,
            "source_sha256": digest(hashes)}


def load_protocol(path: Path) -> ResearchProtocol:
    return ResearchProtocol.model_validate_json(path.read_text())


def reserve_authorization(record_path: Path, receipt: str, cap: Decimal) -> None:
    """Total authorization persists across collect/evaluate directories and interrupted items."""
    authorization = SpendAuthorization.model_validate_json(record_path.read_text())
    ledger_path = record_path.with_name(record_path.name + ".admissions.json")
    lock_path = record_path.with_name(record_path.name + ".lock")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {
            "authorization_sha256": digest(authorization.model_dump(mode="json")), "admissions": {}}
        if ledger["authorization_sha256"] != digest(authorization.model_dump(mode="json")):
            raise ValueError("Spend authorization changed; existing reservations cannot be reset")
        if receipt in ledger["admissions"]:
            if Decimal(ledger["admissions"][receipt]) != cap:
                raise ValueError("An admitted research cap cannot be changed")
            return
        if sum(Decimal(v) for v in ledger["admissions"].values()) + cap > authorization.max_cost_usd:
            raise ValueError("Total approved research spend admission cap exhausted")
        ledger["admissions"][receipt] = str(cap)
        write_json(ledger_path, ledger)


def preview(protocol: ResearchProtocol, tasks, stage: str) -> dict:
    selected = [t for t in tasks if t.split in (
        {"train", "calibration", "pilot"} if stage == "collect" else {"test"})]
    if not selected:
        raise ValueError("Requested stage has no dataset tasks")
    if stage == "collect":
        constraints = max(protocol.budgets, key=lambda a: a.constraints.max_cost_usd).constraints.model_copy()
        constraints.max_model_calls, constraints.max_verification_calls = 1, 0
        for task in selected:
            for model in protocol.model_snapshot:
                for allowance in protocol.output_allowances:
                    candidate = plan(profile(task.prompt), constraints, (model,),
                        PolicyConfig(name="Collection feasibility", routing_mode=f"always_{model.tier}"),
                        output_allowance=allowance)
                    if candidate is None or candidate.max_output_tokens != allowance:
                        raise ValueError("Collection requires every exact model/token action to be feasible")
        count = len(selected) * len(protocol.model_snapshot) * len(protocol.output_allowances)
        cap = max(b.constraints.max_cost_usd for b in protocol.budgets)
        maximum = count * cap
        attempts = count
    else:
        count = len(selected) * len(protocol.systems) * len(protocol.budgets) * protocol.repeats
        maximum = len(selected) * len(protocol.systems) * protocol.repeats * sum(
            b.constraints.max_cost_usd for b in protocol.budgets)
        attempts = len(selected) * len(protocol.systems) * protocol.repeats * sum(
            b.constraints.max_model_calls for b in protocol.budgets)
    if maximum > protocol.global_max_cost_usd:
        raise ValueError("Worst-case request admissions exceed this study's global spend cap")
    return {"stage": stage, "requests": count, "maximum_model_calls": attempts,
            "worst_case_admission_usd": str(maximum), "synthetic": protocol.execution_mode == "mock",
            "provider_calls": 0, "frozen": protocol.frozen}


@contextmanager
def ownership(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    with (directory / ".owner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("This study already has an owner") from error
        yield


def calibrated_policy(system: str, protocol: ResearchProtocol, artifact) -> PolicyConfig:
    return PolicyConfig(
        name=system, routing_mode="calibrated", quality_artifact_sha256=artifact.sha256,
        quality_cost_weight_per_usd=protocol.quality_cost_weight_per_usd,
        quality_token_weight_per_1k=protocol.quality_token_weight_per_1k,
        minimum_quality_gain=protocol.minimum_quality_gain, quality_target=protocol.quality_target,
        max_steps=1 if system == "research-no-replanning" else 6,
        adaptive_tokens=system != "research-fixed-tokens",
        verification_enabled=system != "research-no-verification",
        verification_mode="always" if system == "research-always-verification" else "selective",
        uncertainty_enabled=system != "research-no-uncertainty",
    )


async def run_study(protocol_path: Path, directory: Path, stage: str,
                    database_url: str | None = None, quality_path: Path | None = None,
                    stop_requested: Callable[[], bool] | None = None) -> dict:
    protocol = load_protocol(protocol_path)
    authorization_path = protocol_path.parent / protocol.authorization_record if protocol.authorization_record else None
    if protocol.execution_mode == "live":
        if authorization_path is None or not authorization_path.is_file():
            raise ValueError("Live research needs an existing owner-approved spend authorization file")
        SpendAuthorization.model_validate_json(authorization_path.read_text())
    dataset_path = protocol_path.parent / protocol.dataset_manifest
    manifest, tasks, labels = load_dataset(dataset_path)
    if manifest.synthetic != (protocol.execution_mode == "mock"):
        raise ValueError("Dataset and execution evidence kind mismatch")
    admission_preview = preview(protocol, tasks, stage)
    if stage == "evaluate" and not protocol.frozen:
        raise ValueError("Held-out evaluation requires a frozen protocol; run the pilot first")
    if protocol.execution_mode == "live" and database_url is None:
        raise ValueError("Live research requires an explicit configured provider database")
    artifact = load_quality(quality_path) if quality_path else None
    if stage == "evaluate" and any(s.startswith("research-") for s in protocol.systems):
        expected_development_data = protocol.development_dataset_sha256 or file_hash(dataset_path)
        if artifact is None or artifact.dataset_sha256 != expected_development_data:
            raise ValueError("Evaluation requires the quality artifact fitted to the pinned development dataset")
        if artifact.output_allowances != protocol.output_allowances:
            raise ValueError("Quality artifact action space mismatch")
    with ownership(directory):
        store = Store(database_url or f"sqlite:///{directory.resolve() / 'runtime.db'}")
        ensure_defaults(store)
        configured = {m.id: m.model_dump() for m in catalog(store, protocol.execution_mode)}
        if any(configured.get(m.id) != m.model_dump() for m in protocol.model_snapshot):
            store.engine.dispose()
            raise ValueError("Configured models differ from the frozen model/price snapshot")
        policies = {s: (protocol.system_policies[s].model_dump() if s in protocol.system_policies
                        else store.get_policy(s))
                    for s in protocol.systems if not s.startswith("research-")}
        current_provenance = provenance()
        identity = {
            "protocol_sha256": digest(protocol.model_dump(mode="json")),
            "dataset_sha256": file_hash(dataset_path), "stage": stage,
            "quality_sha256": artifact.sha256 if artifact else None,
            "source_sha256": current_provenance["source_sha256"],
            "baseline_policies_sha256": digest(policies),
        }
        journal_path = directory / "journal.json"
        if journal_path.exists():
            journal = json.loads(journal_path.read_text())
            if journal["identity"] != identity:
                store.engine.dispose()
                raise ValueError("Study source/config/evaluator/price/policy changed; create a new study")
        else:
            journal = {"identity": identity, "admissions": {}, "rows": [], "status": "running"}
            write_json(journal_path, journal)
        write_json(directory / "protocol.json", protocol.model_dump(mode="json"))
        write_json(directory / "provenance.json", current_provenance)
        if stage == "collect":
            work = [(t, m.id, 0, "collection", allowance)
                    for t in tasks if t.split in {"train", "calibration", "pilot"}
                    for m in protocol.model_snapshot for allowance in protocol.output_allowances]
        else:
            work = [(t, s, repeat, arm.id, None) for t in tasks if t.split == "test"
                    for s in protocol.systems for repeat in range(protocol.repeats)
                    for arm in protocol.budgets]
        random.Random(protocol.seed).shuffle(work)
        completed_keys = {r["key"] for r in journal["rows"]}
        pending = []
        halted = False
        try:
            for task, system, repeat, arm_id, allowance in work:
                if stop_requested is not None and stop_requested():
                    halted = True
                    break
                key = digest([task.id, system, repeat, arm_id, allowance])
                if key in completed_keys:
                    continue
                if stage == "collect":
                    constraints = max(protocol.budgets, key=lambda a: a.constraints.max_cost_usd).constraints.model_copy()
                    constraints.max_model_calls, constraints.max_verification_calls = 1, 0
                    model = next(m for m in protocol.model_snapshot if m.id == system)
                    config = PolicyConfig(name="Research action collection", routing_mode=f"always_{model.tier}")
                    policy_id = f"collection-{checksum(config)[:16]}"
                    store.add_policy(policy_id, config.model_dump(), checksum(config))
                    model_pool = [system]
                else:
                    constraints = next(a.constraints for a in protocol.budgets if a.id == arm_id)
                    model_pool = [m.id for m in protocol.model_snapshot]
                    if system.startswith("research-"):
                        config = calibrated_policy(system, protocol, artifact)
                        policy_id = f"{system}-{checksum(config)[:16]}"
                        store.add_policy(policy_id, config.model_dump(), checksum(config))
                    else:
                        if system in protocol.system_policies:
                            config = protocol.system_policies[system]
                            policy_id = f"{system}-{checksum(config)[:16]}"
                            store.add_policy(policy_id, config.model_dump(), checksum(config))
                        else:
                            policy_id = system
                request = ExecuteRequest(prompt=task.prompt, policy=policy_id, model_pool=model_pool,
                                         constraints=constraints, expected_format=task.expected_format,
                                         task_family=task.family,
                                         execution_mode=protocol.execution_mode,
                                         mock_scenario=task.mock_scenario)
                if key in journal["admissions"]:
                    # A crashed/uncertain admitted item is inspected, never redispatched.
                    receipt = journal["admissions"][key]
                    saved = store.get(receipt["request_id"])
                    if not saved or not saved["result"]:
                        pending.append(key)
                        continue
                    from computeflow.contracts import ExecuteResult
                    result = ExecuteResult.model_validate(saved["result"])
                else:
                    admitted = sum(Decimal(r["cap_usd"]) for r in journal["admissions"].values())
                    if admitted + constraints.max_cost_usd > protocol.global_max_cost_usd:
                        raise ValueError("Global research admission cap exhausted")
                    request_id = create_request(request, store)
                    journal["admissions"][key] = {"request_id": request_id,
                        "cap_usd": str(constraints.max_cost_usd), "created": True}
                    write_json(journal_path, journal)  # Durable global admission before dispatch.
                    if protocol.execution_mode == "live":
                        reserve_authorization(authorization_path,
                            digest([str(directory.resolve()), key]), constraints.max_cost_usd)
                    with provider_settings(protocol.generation):
                        result = await execute(request, store, request_id=request_id,
                                               quality_artifact=artifact if system.startswith("research-") else None,
                                               initial_output_allowance=(allowance if stage == "collect" else
                                                   protocol.system_output_allowances.get(system)))
                answer_score = external_score(task, result.answer, labels)  # Only after runtime returns.
                score = answer_score if result.status == "completed" else 0
                if protocol.execution_mode == "live" and (
                        result.usage is None or not result.usage.known):
                    score = 0
                events = store.events(result.request_id)
                settled = [e["payload"] for e in events if e["event_type"] == "settled"]
                last = settled[-1] if settled else {}
                row = {"key": key, "task_id": task.id, "prompt_sha256": digest(task.prompt),
                       "split": task.split, "family": result.profile.family,
                       "benchmark_family": task.family, "answer_score": answer_score,
                       "difficulty": result.profile.difficulty, "system": system,
                       "repeat": repeat, "budget_id": arm_id, "score": score,
                       "synthetic": result.synthetic, "result": result.model_dump(mode="json"),
                       "trace": events, "model_id": result.final_plan.model_id if result.final_plan else system,
                       "allowance": allowance or (result.final_plan.max_output_tokens if result.final_plan else 0),
                       "signal": public_signal(result.answer, last.get("finish_reason", "error"),
                                               last.get("error"), task.expected_format)}
                row["controller_ms"] = max(0.0, result.elapsed_ms - sum(
                    s.get("latency_ms", 0.0) for s in settled))
                journal["rows"].append(row)
                completed_keys.add(key)
                write_json(journal_path, journal)
                if protocol.generation.stop_on_provider_error and (
                        result.violations or result.usage is None or not result.usage.known
                        or any(s.get("error") for s in settled)):
                    halted = True
                    break
            journal["status"] = "halted" if halted else "incomplete" if pending else "completed"
        finally:
            write_json(journal_path, journal)
            store.engine.dispose()
        write_json(directory / "observations.json", journal["rows"])
        write_json(directory / "manifest.json", {**identity, "status": journal["status"],
                   "synthetic": manifest.synthetic, "expected_items": len(work),
                   "expected_task_ids": sorted(t.id for t in tasks if t.split == "test") if stage == "evaluate" else [],
                   "items": len(journal["rows"]), "unresolved_admissions": pending,
                   "preview": admission_preview, "dataset_license": manifest.license,
                   "dataset_source": manifest.source, "dataset_revision": manifest.source_revision})
        with (directory / "observations.csv").open("w", newline="") as output:
            fields = ["task_id", "system", "repeat", "budget_id", "score", "status",
                      "cost_micro_usd", "cost_basis", "elapsed_ms", "synthetic"]
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            for row in journal["rows"]:
                writer.writerow({**{k: row[k] for k in fields if k in row},
                    **{k: row["result"][k] for k in fields if k in row["result"]}})
        seal(directory)
        return {**admission_preview, "status": journal["status"], "items": len(journal["rows"]),
                "unresolved_admissions": len(pending),
                "provider_calls": sum(r["result"]["budget"]["model_calls"] for r in journal["rows"])
                if protocol.execution_mode == "live" else 0}


def seal(directory: Path) -> None:
    names = ("protocol.json", "provenance.json", "observations.json", "observations.csv", "manifest.json")
    write_json(directory / "checksums.json", {name: file_hash(directory / name) for name in names})


def verify_bundle(directory: Path) -> None:
    expected = json.loads((directory / "checksums.json").read_text())
    names = {"protocol.json", "provenance.json", "observations.json", "observations.csv", "manifest.json"}
    if set(expected) != names or any(file_hash(directory / n) != expected[n] for n in names):
        raise ValueError("Research artifact checksum mismatch")


def fit_study(directory: Path, destination: Path) -> dict:
    verify_bundle(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["stage"] != "collect" or manifest["status"] != "completed":
        raise ValueError("Fit requires complete independent collection, not held-out evaluation")
    protocol = load_protocol(directory / "protocol.json")
    rows = json.loads((directory / "observations.json").read_text())
    fitted = fit_quality([r for r in rows if r["split"] in {"train", "calibration"}],
                         manifest["dataset_sha256"], protocol.model_snapshot,
                         protocol.output_allowances, protocol.minimum_cell_tasks,
                         manifest["synthetic"])
    if destination.exists():
        raise ValueError("Do not overwrite a fitted artifact; create a new revision")
    write_json(destination, fitted.model_dump())
    return {"artifact_sha256": fitted.sha256, "synthetic": fitted.synthetic,
            "action_cells": len(fitted.action_cells),
            "supported_action_cells": sum(c.supported for c in fitted.action_cells.values())}

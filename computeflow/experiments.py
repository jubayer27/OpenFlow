"""Synthetic experiment harness. External fixture labels are never controller inputs."""

import asyncio
import hashlib
import json
import random
from decimal import Decimal
from uuid import uuid4

from computeflow.contracts import ExecuteRequest, ExperimentConfig
from computeflow.registry import MODELS
from computeflow.service import RequestService
from computeflow.storage import Store

DATASET = (
    {
        "id": "extract-001",
        "prompt": "Return the product name and category as JSON.",
        "scenario": "success",
    },
    {
        "id": "extract-002",
        "prompt": "Extract this product as a JSON object.",
        "scenario": "format_failure",
    },
    {
        "id": "extract-003",
        "prompt": "Return structured JSON for this product.",
        "scenario": "recoverable_failure",
    },
)
SYSTEMS = {
    "always-small-v0",
    "always-medium-v0",
    "always-large-v0",
    "static-router-v0",
    "cascade-v0",
    "model-only-v0",
    "computeflow-v0",
}


def hash_json(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def external_fixture_score(answer: str | None) -> int:
    """Synthetic exact field match outside the online controller; not a research quality score."""
    try:
        data = json.loads(answer or "")
    except ValueError:
        return 0
    return int(
        isinstance(data, dict)
        and data.get("name") == "ComputeFlow"
        and data.get("category") == "router"
    )


def validate_config(config: ExperimentConfig, store: Store) -> dict:
    if any(system not in SYSTEMS for system in config.systems):
        raise ValueError("Only the seven pinned baseline policies are supported in synthetic runs")
    if config.constraints.max_cost_usd is None:
        raise ValueError("Experiments require an explicit per-request cost cap")
    count = len(DATASET) * len(config.systems) * config.repeats
    maximum = config.constraints.max_cost_usd * count
    if maximum > config.global_max_cost_usd:
        raise ValueError(f"Worst-case admitted cost ${maximum} exceeds the global cap")
    return {
        "valid": True,
        "synthetic": True,
        "request_count": count,
        "maximum_model_attempts": count * config.constraints.max_model_calls,
        "worst_case_cost_usd": str(maximum),
        "no_provider_calls": True,
    }


def metrics(items: list[dict], total: int) -> dict:
    groups = []
    for system in sorted({item["system"] for item in items}):
        group = [item for item in items if item["system"] == system and item.get("result")]
        completed = [item for item in group if item["result"]["status"] == "completed"]
        known = [
            item["result"]["cost_micro_usd"]
            for item in group
            if item["result"]["cost_micro_usd"] is not None
        ]
        groups.append(
            {
                "system": system,
                "count": len(group),
                "completed": len(completed),
                "fixture_success_rate": sum(item["external_score"] for item in group) / len(group)
                if group
                else None,
                "known_cost_micro_usd": sum(known),
                "unknown_usage_count": len(group) - len(known),
                "mean_latency_ms": sum(item["result"]["elapsed_ms"] for item in group) / len(group)
                if group
                else None,
                "model_calls": sum(item["result"]["budget"]["model_calls"] for item in group),
            }
        )
    return {
        "synthetic": True,
        "denominator": len(items),
        "expected_items": total,
        "systems": groups,
        "confidence_intervals": None,
        "notice": "Synthetic fixture outcomes only. No scientific quality, savings, or significance claims.",
    }


class ExperimentService:
    def __init__(self, store: Store, requests: RequestService):
        self.store = store
        self.requests = requests
        self.tasks: dict[str, asyncio.Task] = {}
        self.cancelled: set[str] = set()
        self.active_requests: dict[str, str] = {}

    def create(self, config: ExperimentConfig) -> str:
        preview = validate_config(config, self.store)
        if len(self.tasks) >= 2:
            raise ValueError("At most two synthetic experiments can run at a time")
        experiment_id = str(uuid4())
        resolved = config.model_dump(mode="json")
        model_settings = self.store.model_settings()
        model_snapshot = [
            m.model_copy(update={"enabled": model_settings.get(m.id, m.enabled)}).model_dump()
            for m in MODELS
        ]
        manifest = {
            "schema_version": 1,
            "synthetic": True,
            "config_sha256": hash_json(resolved),
            "dataset_sha256": hash_json(DATASET),
            "dataset": "synthetic-extraction-v1",
            "dataset_license": "CC0 synthetic engineering fixture",
            "evaluator_revision": "exact_fields_fixture_v1",
            "policies": {system: self.store.get_policy(system) for system in config.systems},
            "models": model_snapshot,
            "adapter_revision": "mock-v2",
            "seed": config.seed,
            "git_sha": None,
            "git_notice": "Git provenance not yet installed",
            "environment": {"runtime": "Python 3.12+", "package_lock": "uv.lock"},
            **preview,
        }
        self.store.create_experiment(experiment_id, resolved, manifest)
        self.resume(experiment_id)
        return experiment_id

    def resume(self, experiment_id: str) -> None:
        if experiment_id in self.tasks:
            return
        record = self.store.experiment(experiment_id)
        if record is None:
            raise ValueError("Experiment not found")
        if record["status"] == "completed":
            return
        if len(self.tasks) >= 2:
            raise ValueError("Experiment queue is full")
        self.cancelled.discard(experiment_id)
        task = asyncio.create_task(self._run(experiment_id))
        self.tasks[experiment_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(experiment_id, None))

    def cancel(self, experiment_id: str) -> None:
        self.cancelled.add(experiment_id)
        if experiment_id in self.active_requests:
            self.requests.cancel(self.active_requests[experiment_id])

    async def _run(self, experiment_id: str) -> None:
        record = self.store.experiment(experiment_id)
        config = ExperimentConfig.model_validate(record["config"])
        total = len(DATASET) * len(config.systems) * config.repeats
        order = [
            (task, system, repeat)
            for task in DATASET
            for system in config.systems
            for repeat in range(config.repeats)
        ]
        random.Random(config.seed).shuffle(order)
        # Any already admitted item, including uncertain calls, is never silently rerun.
        saved = {item["key"]: item for item in record["items"]}
        for key, item in saved.items():
            if item["result"] is None:
                request_record = self.store.get(item["request_id"])
                if request_record and request_record["result"]:
                    item.update(
                        {
                            "result": request_record["result"],
                            "status": "finished",
                            "external_score": external_fixture_score(
                                request_record["result"]["answer"]
                            ),
                        }
                    )
                    self.store.save_experiment_item(experiment_id, key, item)
        self.store.update_experiment(experiment_id, "running")
        try:
            for task, system, repeat in order:
                key = f"{task['id']}:{system}:{repeat}"
                if experiment_id in self.cancelled:
                    break
                if key in saved:
                    continue
                remaining_cap = config.global_max_cost_usd - sum(
                    Decimal(item["admission_cost_usd"]) for item in saved.values()
                )
                if config.constraints.max_cost_usd > remaining_cap:
                    raise ValueError("Global admission cap exhausted")
                request = ExecuteRequest(
                    prompt=task["prompt"],
                    policy=system,
                    expected_format="json",
                    mock_scenario=task["scenario"],
                    constraints=config.constraints,
                    model_pool=[m["id"] for m in record["manifest"]["models"] if m["enabled"]],
                )
                request_id, pending = self.requests.submit(request)
                self.active_requests[experiment_id] = request_id
                item = {
                    "key": key,
                    "task_id": task["id"],
                    "system": system,
                    "repeat": repeat,
                    "request_id": request_id,
                    "status": "admitted",
                    "result": None,
                    "admission_cost_usd": str(config.constraints.max_cost_usd),
                    "external_score": 0,
                }
                self.store.save_experiment_item(experiment_id, key, item)
                saved[key] = item
                result = await asyncio.shield(pending)
                item.update(
                    {
                        "status": "finished",
                        "result": result.model_dump(mode="json"),
                        "external_score": external_fixture_score(result.answer),
                    }
                )
                self.store.save_experiment_item(experiment_id, key, item)
                self.active_requests.pop(experiment_id, None)
                self.store.update_experiment(
                    experiment_id, "running", metrics(list(saved.values()), total)
                )
            status = (
                "cancelled"
                if experiment_id in self.cancelled
                else (
                    "incomplete"
                    if any(item["result"] is None for item in saved.values())
                    else "completed"
                )
            )
        except asyncio.CancelledError:
            status = "interrupted"
        except (ValueError, RuntimeError):
            status = "failed"
        finally:
            self.active_requests.pop(experiment_id, None)
        self.store.update_experiment(experiment_id, status, metrics(list(saved.values()), total))

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for experiment_id in list(self.tasks):
            self.cancel(experiment_id)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

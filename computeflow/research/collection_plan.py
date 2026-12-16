"""CF-089 metadata-only collection preflight; never imports providers or opens payloads."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WorkerPin(Strict):
    worker_id: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    model_revision: str = Field(min_length=1)
    adapter_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    settings_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    output_token_cap: int = Field(gt=0)
    context_token_cap: int = Field(gt=0)
    provenance_url: str = Field(pattern=r"^https://")
    verified_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    license_or_terms: str = Field(min_length=1)
    # Unknown prices/quota do not become zero. These are declarations, not billing proof.
    maximum_action_micro_usd: int | None = Field(ge=0)
    maximum_action_tokens: int = Field(gt=0)

    @model_validator(mode="after")
    def consistent(self):
        date.fromisoformat(self.verified_on)
        if self.output_token_cap > self.context_token_cap:
            raise ValueError("Output cap exceeds context cap")
        if self.maximum_action_tokens < self.context_token_cap:
            raise ValueError("Reservation cannot cover full context allowance")
        return self


class TaskIdentity(Strict):
    task_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    group_id: str = Field(min_length=1)
    role: Literal["train", "calibration", "development", "final"]


class CollectionPlan(Strict):
    schema_version: Literal["subtask-collection-plan-v1"]
    revision: str = Field(min_length=1)
    scope: Literal["synthetic", "measured"]
    source_manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    split_registry_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    evaluator_revision_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    workers: list[WorkerPin]
    tasks: list[TaskIdentity]
    repeats: int = Field(ge=1, le=5)
    max_actions: int = Field(ge=0)
    max_reserved_micro_usd: int = Field(ge=0)
    max_reserved_tokens: int = Field(ge=0)
    unknown_usage_policy: Literal["stop_and_reconcile"]
    outcome_location: Literal["external_private_store"]
    label_policy: Literal["external_success_only_no_structural_pseudolabels"]

    @model_validator(mode="after")
    def unique(self):
        if len({w.worker_id for w in self.workers}) != len(self.workers):
            raise ValueError("Duplicate worker identity")
        if len({t.task_sha256 for t in self.tasks}) != len(self.tasks):
            raise ValueError("Duplicate task identity")
        groups = {}
        for task in self.tasks:
            if groups.setdefault(task.group_id, task.role) != task.role:
                raise ValueError("Group crosses frozen roles")
        return self


def preflight(plan: CollectionPlan, *, verification_date: str) -> dict:
    """Cartesian matched-worker schedule, no tools, repair or retry dispatch.

    Hashes/price bounds are asserted metadata: preflight does not authenticate
    sources, account limits, evaluator quality or CF-060/063 completion.
    """
    today = date.fromisoformat(verification_date)
    reasons = []
    for field in ("source_manifest_sha256", "split_registry_sha256", "evaluator_revision_sha256"):
        if getattr(plan, field) == "0" * 64:
            reasons.append(f"unfrozen_placeholder:{field}")
    if any(task.role == "final" for task in plan.tasks):
        # Do not schedule even the other tasks from a contaminated plan.
        return {
            "status": "rejected_final_identity",
            "schedule": [],
            "dispatch_supported": False,
            "provider_calls": 0,
        }
    if not plan.workers:
        reasons.append("worker_pool_missing")
    if not plan.tasks:
        reasons.append("nonfinal_task_registry_missing")
    for worker in plan.workers:
        if date.fromisoformat(worker.verified_on) != today:
            reasons.append(f"worker_not_verified_on_preflight_date:{worker.worker_id}")
        if worker.maximum_action_micro_usd is None:
            reasons.append(f"unknown_cost_reservation:{worker.worker_id}")
    count = len(plan.tasks) * len(plan.workers) * plan.repeats
    tokens = len(plan.tasks) * plan.repeats * sum(w.maximum_action_tokens for w in plan.workers)
    cost = (
        None
        if any(w.maximum_action_micro_usd is None for w in plan.workers)
        else len(plan.tasks) * plan.repeats * sum(w.maximum_action_micro_usd for w in plan.workers)
    )
    if count > plan.max_actions:
        reasons.append("action_cap_exceeded")
    if tokens > plan.max_reserved_tokens:
        reasons.append("token_cap_exceeded")
    if cost is not None and cost > plan.max_reserved_micro_usd:
        reasons.append("spend_cap_exceeded")
    # Bounded metadata size; reject before materializing an excessive schedule.
    if count > 100_000:
        reasons.append("schedule_size_limit_exceeded")
    schedule = []
    if not reasons:
        for task in plan.tasks:
            for worker in plan.workers:
                for repeat in range(plan.repeats):
                    schedule.append(
                        {
                            "task_sha256": task.task_sha256,
                            "group_id": task.group_id,
                            "role": task.role,
                            "worker_id": worker.worker_id,
                            "repeat": repeat,
                            "reserved_tokens": worker.maximum_action_tokens,
                            "reserved_micro_usd": worker.maximum_action_micro_usd,
                        }
                    )
    return {
        "status": "metadata_preflight_passed" if not reasons else "metadata_preflight_blocked",
        "scope": plan.scope,
        "reasons": reasons,
        "planned_actions": count,
        "worst_case_reserved_tokens": tokens,
        "worst_case_reserved_micro_usd": cost,
        "schedule": schedule,
        "dispatch_supported": False,
        "provider_calls": 0,
        "unverified_execution_gates": [
            "source_and_split_hash_authentication",
            "source_terms_and_payload_review",
            "worker_capability_and_account_price_quota_verification",
            "CF-060_registry_adapter_acceptance",
            "CF-063_atomic_workspace_reservations",
            "external_evaluator_acceptance",
            "collection_authorization_and_recorded_cap",
        ],
    }

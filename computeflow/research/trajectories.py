"""CF-080 trajectory v1: typed online evidence, separate external outcomes.

Validation establishes structural/accounting consistency, not truthful provenance,
semantic correctness, causal gains or counterfactual outcomes.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from computeflow.agent_workflow import AgentNode, AgentWorkflow, ordered_nodes
from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, PolicyConfig, Usage
from computeflow.learned_selector import canonical, file_hash, fingerprint
from computeflow.planner import estimate_cost, estimate_tokens, plan, profile
from computeflow.provider import ProviderObservation

Hash = str
Role = Literal["train", "calibration", "development", "final"]


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, serialize_by_alias=True, strict=True
    )


class StrictPlan(Plan):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class StrictUsage(Usage):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Worker(ModelDescriptor):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Snapshot(Strict):
    reserved_tokens: int = Field(ge=0)
    consumed_tokens: int | None = Field(ge=0)
    reserved_micro_usd: int = Field(ge=0)
    consumed_micro_usd: int | None = Field(ge=0)
    model_calls: int = Field(ge=0)
    usage_status: Literal["known", "unknown", "actual_exceeded_reservation"]
    verification_calls: int = Field(ge=0)
    tool_calls: Literal[0]
    violations: list[str]


class Artifact[T](Strict):
    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    node_id: str
    version: int = Field(ge=1)
    kind: Literal["input", "output", "decision", "settlement"]
    content: T
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def integrity(self):
        data = self.model_dump(mode="json")["content"]
        if self.sha256 != fingerprint(data) or self.id != fingerprint(
            [self.node_id, self.version, self.kind, self.sha256]
        ):
            raise ValueError("Artifact hash/identity mismatch")
        return self


class OutputContent(Strict):
    text: str | None
    finish_reason: str
    model_id: str
    parent_artifact_ids: list[str]
    provider_error: bool


class PreviousAttempt(Strict):
    artifact: Artifact[OutputContent]
    verification_signal: str


class InputContent(Strict):
    instruction: str
    original_request: str
    node: AgentNode
    parent_artifacts: list[Artifact[OutputContent]]
    previous_attempt: PreviousAttempt | None


class DecisionContent(Strict):
    schema_version: Literal["agent-decision-v1"] = Field(alias="schema")
    action_id: str = Field(min_length=1)
    budget_before: Snapshot
    feasible_actions: list[StrictPlan] = Field(min_length=1)
    rejected_models: list[str]
    chosen: StrictPlan
    routing_priority: Literal["balanced", "quality"]


class SettlementContent(Strict):
    action_id: str
    usage: StrictUsage | None
    budget_after: Snapshot
    elapsed_ms: float = Field(ge=0)
    verified: bool
    signal: str


class Step(Strict):
    sequence: int = Field(ge=1)
    input: Artifact[InputContent]
    decision: Artifact[DecisionContent]
    output: Artifact[OutputContent] | None
    settlement: Artifact[SettlementContent]


class Invalidation(Strict):
    sequence: int = Field(ge=1)
    root_node_id: str
    node_ids: list[str]


class Definition(Strict):
    schema_version: Literal["agent-workflow-v2"] = Field(alias="schema")
    prompt: str = Field(min_length=1, max_length=100_000)
    runtime_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    provider_type: str
    nodes: list[AgentNode]
    budget: ComputeBudget
    models: list[Worker]
    max_repairs: int = Field(ge=0, le=3)


class Identity(Strict):
    source_task_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    group_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    prompt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    template_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    split: Role


def text_identity(prompt: str) -> tuple[str, str]:
    normalized = " ".join(unicodedata.normalize("NFKC", prompt).casefold().split())
    template = re.sub(r"\d+(?:[.,]\d+)*", "<number>", normalized)
    return hashlib.sha256(normalized.encode()).hexdigest(), hashlib.sha256(
        template.encode()
    ).hexdigest()


class SplitRegistry(Strict):
    schema_version: Literal["trajectory-splits-v1"] = Field(alias="schema")
    revision: str = Field(min_length=1)
    entries: list[Identity] = Field(min_length=1)

    @model_validator(mode="after")
    def disjoint(self):
        maps = {
            key: {}
            for key in ("source_task_sha256", "group_sha256", "prompt_sha256", "template_sha256")
        }
        tasks = set()
        related_groups = {}
        for row in self.entries:
            if row.source_task_sha256 in tasks:
                raise ValueError("Duplicate source task in split registry")
            tasks.add(row.source_task_sha256)
            for key, mapping in maps.items():
                value = getattr(row, key)
                if key in {"prompt_sha256", "template_sha256"}:
                    identity_key = (key, value)
                    require(
                        identity_key not in related_groups
                        or related_groups[identity_key] == row.group_sha256,
                        "Related prompts must share a dependency group",
                    )
                    related_groups[identity_key] = row.group_sha256
                if value in mapping and mapping[value] != row.split:
                    raise ValueError("Task/group/prompt/template crosses splits")
                mapping[value] = row.split
        return self

    def permit(self, task_hash: str) -> Identity:
        matches = [r for r in self.entries if r.source_task_sha256 == task_hash]
        if len(matches) != 1 or matches[0].split == "final":
            raise ValueError("Unregistered or protected final task; payload access forbidden")
        return matches[0]


class Trajectory(Strict):
    schema_version: Literal["agent-trajectory-v1"] = Field(alias="schema")
    trajectory_id: str
    identity: Identity
    split_registry_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    synthetic: Literal[True]
    definition: Definition
    contract_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    steps: list[Step]
    invalidations: list[Invalidation]
    terminal_reason: str
    final_current: dict[str, str]
    final_budget: Snapshot


class Audit(Strict):
    schema_version: Literal["trajectory-audit-v1"] = Field(alias="schema")
    trajectory_id: str
    source_origin: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    license: str = Field(min_length=1)
    license_review: Literal["synthetic_fixture_only", "reviewed"]
    verification_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_memory_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    accounting_db_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    exporter_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ExternalOutcome(Strict):
    schema_version: Literal["trajectory-outcome-v1"] = Field(alias="schema")
    trajectory_id: str
    target_artifact_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["scored", "not_scored", "failed"]
    observed_success: bool | None
    evaluator_revision: str = Field(min_length=1)
    evaluator_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    reference_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    synthetic: bool

    @model_validator(mode="after")
    def status_consistency(self):
        if (self.status == "scored") != (self.observed_success is not None):
            raise ValueError("Missing outcomes must remain null")
        return self


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_trajectory(row: Trajectory, registry: SplitRegistry, registry_hash: str) -> dict:
    require(
        row.identity == registry.permit(row.identity.source_task_sha256), "Split identity mismatch"
    )
    require(row.split_registry_sha256 == registry_hash, "Split registry hash mismatch")
    d = row.definition
    require(row.contract_sha256 == fingerprint(d.model_dump(mode="json")), "Contract hash mismatch")
    require(
        text_identity(d.prompt) == (row.identity.prompt_sha256, row.identity.template_sha256),
        "Prompt identity mismatch",
    )
    nodes = ordered_nodes(tuple(d.nodes))
    require(list(nodes) == d.nodes, "Graph must use canonical topological order")
    require(all(m.synthetic for m in d.models), "Live trajectories are not supported in v1")
    require(len({m.id for m in d.models}) == len(d.models), "Duplicate worker identity")
    models = tuple(d.models)
    by_node = {n.node_id: n for n in nodes}
    lookup = {m.id: m for m in models}
    active, outputs, previous, versions = {}, {}, {}, {}
    snapshot = Snapshot(
        reserved_tokens=0,
        consumed_tokens=0,
        reserved_micro_usd=0,
        consumed_micro_usd=0,
        model_calls=0,
        usage_status="known",
        verification_calls=0,
        tool_calls=0,
        violations=[],
    )
    action_ids = set()
    sequences = [s.sequence for s in row.steps] + [i.sequence for i in row.invalidations]
    require(len(set(sequences)) == len(sequences), "Duplicate event sequence")
    require(
        [s.sequence for s in row.steps] == sorted(s.sequence for s in row.steps),
        "Steps must be chronological",
    )
    policy = PolicyConfig(name="Offline dependency scheduler v1", routing_mode="adaptive")
    for event in sorted([*row.steps, *row.invalidations], key=lambda e: e.sequence):
        if isinstance(event, Invalidation):
            require(event.root_node_id in by_node, "Unknown invalidation root")
            affected = {event.root_node_id}
            for node in nodes:
                if set(node.depends_on) & affected:
                    affected.add(node.node_id)
            require(event.node_ids == sorted(affected), "Incorrect descendant invalidation")
            active = {key: value for key, value in active.items() if key not in affected}
            continue
        step = event
        inp, dec, settled = step.input.content, step.decision.content, step.settlement.content
        node_id = step.input.node_id
        require(node_id in by_node and inp.node == by_node[node_id], "Node definition mismatch")
        node = by_node[node_id]
        version = versions.get(node_id, 0) + 1
        require(node_id not in active, "Verified node overwritten without invalidation")
        require(version <= d.max_repairs + 1, "Node repair limit exceeded")
        artifacts = [step.input, step.decision, step.settlement] + (
            [step.output] if step.output else []
        )
        require(
            all(a.node_id == node_id and a.version == version for a in artifacts),
            "Artifact node/version mismatch",
        )
        require(
            [a.kind for a in artifacts]
            == ["input", "decision", "settlement"] + (["output"] if step.output else []),
            "Artifact kind mismatch",
        )
        require(inp.original_request == d.prompt, "Original request changed or dropped")
        ancestors = set()

        def visit(key, found=ancestors):
            for parent in by_node[key].depends_on:
                if parent not in found:
                    found.add(parent)
                    visit(parent, found)

        visit(node_id)
        expected_refs = [active.get(n.node_id) for n in nodes if n.node_id in ancestors]
        require(None not in expected_refs, "Failed or missing dependency dispatched")
        require(
            [a.id for a in inp.parent_artifacts] == expected_refs,
            "Parent evidence missing, stale, duplicated or reordered",
        )
        require(all(a == outputs[a.id] for a in inp.parent_artifacts), "Parent payload mismatch")
        prior = previous.get(node_id)
        require(
            (inp.previous_attempt is None) == (prior is None), "Prior attempt missing or invented"
        )
        if prior:
            require(
                inp.previous_attempt.artifact == prior[0]
                and inp.previous_attempt.verification_signal == prior[1],
                "Prior evidence mismatch",
            )
        require(
            snapshot.usage_status == "known" and not snapshot.violations,
            "Dispatch after unknown usage or overrun",
        )
        require(dec.budget_before == snapshot, "Predecision budget mismatch")
        require(
            dec.action_id == settled.action_id and dec.action_id not in action_ids,
            "Missing/duplicate action reservation identity",
        )
        action_ids.add(dec.action_id)
        remaining = d.budget.model_copy(deep=True)
        remaining.max_model_calls -= snapshot.model_calls
        if remaining.max_total_tokens is not None:
            remaining.max_total_tokens -= snapshot.reserved_tokens
        if remaining.max_cost_usd is not None:
            remaining.max_cost_usd -= Decimal(snapshot.reserved_micro_usd) / 1_000_000
        pool = tuple(m for m in models if node.model_pool is None or m.id in node.model_pool)
        require(
            node.model_pool is None or set(node.model_pool) <= lookup.keys(), "Unknown worker pool"
        )
        task_profile = profile(node.task).model_copy(
            update={
                "family": node.family,
                "context_tokens": estimate_tokens(canonical(inp.model_dump(mode="json"))),
                "output_token_estimate": node.output_tokens,
            }
        )
        priority = "quality" if version > 1 else "balanced"
        require(dec.routing_priority == priority, "Decision priority mismatch")
        candidates, rejected = [], []
        for model in pool:
            candidate = plan(
                task_profile,
                remaining,
                (model,),
                policy,
                output_allowance=min(8192, node.output_tokens * version),
                routing_priority=priority,
                revision=version,
            )
            if candidate is None:
                rejected.append(model.id)
            else:
                candidates.append(candidate.model_dump())
        require(
            [p.model_dump() for p in dec.feasible_actions] == candidates
            and dec.rejected_models == rejected,
            "Feasible action support mismatch",
        )
        chosen = plan(
            task_profile,
            remaining,
            pool,
            policy,
            output_allowance=min(8192, node.output_tokens * version),
            routing_priority=priority,
            revision=version,
        )
        require(
            chosen is not None and chosen.model_dump() == dec.chosen.model_dump(),
            "Chosen action does not match reserved policy",
        )
        require(
            snapshot.verification_calls < d.budget.max_verification_calls, "Unreserved verification"
        )
        after = snapshot.model_dump()
        after["model_calls"] += 1
        after["verification_calls"] += 1
        usage = settled.usage
        after["reserved_tokens"] += chosen.reserved_tokens
        after["reserved_micro_usd"] += chosen.reserved_micro_usd
        if usage is None or not usage.known:
            after.update(consumed_tokens=None, consumed_micro_usd=None, usage_status="unknown")
            require(not settled.verified, "Unknown usage cannot be accepted")
        else:
            cost = usage.reported_cost_micro_usd
            if cost is None:
                cost = estimate_cost(
                    lookup[chosen.model_id], usage.input_tokens, usage.output_tokens
                )
            after["reserved_tokens"] += usage.total_tokens - chosen.reserved_tokens
            after["reserved_micro_usd"] += cost - chosen.reserved_micro_usd
            after["consumed_tokens"] += usage.total_tokens
            after["consumed_micro_usd"] += cost
            if usage.total_tokens > chosen.reserved_tokens or cost > chosen.reserved_micro_usd:
                after["usage_status"] = "actual_exceeded_reservation"
                after["violations"] += ["actual_usage_exceeded_reservation:" + dec.action_id]
                require(not settled.verified, "Overrun cannot be accepted")
        snapshot = Snapshot.model_validate(after)
        require(snapshot == settled.budget_after, "Settlement budget/usage mismatch")
        require(
            step.output is not None or (usage is None and not settled.verified),
            "Missing generated output",
        )
        if step.output:
            content = step.output.content
            require(
                content.model_id == chosen.model_id
                and content.parent_artifact_ids == expected_refs,
                "Output lineage mismatch",
            )
            if snapshot.usage_status == "known":
                expected_verified, expected_signal = AgentWorkflow.verify(
                    None,
                    node,
                    ProviderObservation(
                        content.text,
                        usage,
                        content.finish_reason,
                        "reported_provider_error" if content.provider_error else None,
                    ),
                )
                require(
                    (settled.verified, settled.signal) == (expected_verified, expected_signal),
                    "Structural verification evidence mismatch",
                )
            else:
                require(settled.signal == "usage_unreconciled", "Missing unreconciled signal")
            outputs[step.output.id] = step.output
            previous[node_id] = (step.output, settled.signal)
            if settled.verified:
                require(
                    content.text is not None
                    and content.finish_reason == "stop"
                    and snapshot.usage_status == "known",
                    "Invalid accepted output",
                )
                active[node_id] = step.output.id
        versions[node_id] = version
    require(row.final_current == active, "Terminal memory differs from replayed lineage")
    require(row.final_budget == snapshot, "Final accounting differs from settled actions")
    if row.terminal_reason == "completed":
        require(set(active) == set(by_node), "Incomplete graph marked completed")
    return {
        "steps": len(row.steps),
        "current_outputs": len(active),
        "usage_status": snapshot.usage_status,
        "eligible_for_outcome_supervision": False,
        "note": "External observed outcomes are required; alternatives have no counterfactual labels.",
    }


class DecisionFeatures(Strict):
    """Only predispatch information: never include this step's output/settlement."""

    original_request: str
    node: AgentNode
    parents: list[Artifact[OutputContent]]
    previous_attempt: PreviousAttempt | None
    budget_before: Snapshot
    feasible_actions: list[StrictPlan]
    routing_priority: Literal["balanced", "quality"]


def decision_features(step: Step) -> DecisionFeatures:
    return DecisionFeatures(
        original_request=step.input.content.original_request,
        node=step.input.content.node,
        parents=step.input.content.parent_artifacts,
        previous_attempt=step.input.content.previous_attempt,
        budget_before=step.decision.content.budget_before,
        feasible_actions=step.decision.content.feasible_actions,
        routing_priority=step.decision.content.routing_priority,
    )


def validate_outcomes(rows: list[ExternalOutcome], trajectories: list[Trajectory]):
    by_id = {t.trajectory_id: t for t in trajectories}
    seen = set()
    for row in rows:
        require(row.trajectory_id in by_id, "Orphan external outcome")
        trajectory = by_id[row.trajectory_id]
        require(trajectory.identity.split != "final", "Protected final outcome")
        require(row.synthetic == trajectory.synthetic, "Synthetic/measured scope mismatch")
        refs = {s.output.id for s in trajectory.steps if s.output is not None}
        require(row.target_artifact_id in refs, "Outcome refers to missing output")
        key = (row.trajectory_id, row.target_artifact_id, row.evaluator_sha256)
        require(key not in seen, "Duplicate external outcome")
        seen.add(key)


def load_registry(path: Path) -> tuple[SplitRegistry, str]:
    return SplitRegistry.model_validate_json(path.read_text()), file_hash(path)


def read_jsonl(path: Path, model):
    rows = []
    with path.open() as stream:
        for line in stream:
            if not line.strip():
                raise ValueError("Blank JSONL record")
            rows.append(model.model_validate_json(line))
    return rows

"""Agentic Directed Acyclic Graph (DAG) workflow compilation and execution receipts.

Breaks a complex request into a bounded sub-task graph:
- Node 1 (decompose): Task profiling and step-structure decomposition
- Node 2 (generate): Initial budgeted model generation
- Node 3 (verify): Discriminative step-structure & equation verification
- Node 4 (micro_route): Conditional cap-expansion or cross-model step handoff
- Node 5 (synthesize): Harm-free Selective Step-Verified Synthesizer & Tool Normalizer
"""

from __future__ import annotations

from collections import deque
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.contracts import ComputeBudget, TaskProfile

NodeKind = Literal[
    "decompose",
    "generate",
    "verify",
    "micro_route",
    "tool_normalize",
    "synthesize",
]


class SubTaskNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str
    kind: NodeKind
    depends_on: list[str] = Field(default_factory=list)
    assigned_tier: str | None = None
    max_tokens_budget: int | None = None
    requires_reservation: bool = False
    description: str
    # CF-161: what re-running this node does outside OpenFlow. Action-ID idempotency
    # protects billing, not tools: a repair that re-executes an "external" node (a
    # payment, an email, a database write) would repeat that effect.
    side_effect: Literal["none", "idempotent", "external"] = "none"


class WorkflowDAG(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dag_version: str = "compound-dag-v1"
    task_family: str
    nodes: list[SubTaskNode]
    max_model_calls: int
    max_verification_calls: int
    max_tool_calls: int


class NodeExecutionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str
    kind: NodeKind
    status: Literal["completed", "skipped", "failed", "halted"]
    metadata: dict[str, Any] = Field(default_factory=dict)


def compile_workflow_dag(
    profile: TaskProfile,
    budget: ComputeBudget,
    *,
    initial_tier: str = "small",
    escalation_tier: str = "large",
) -> WorkflowDAG:
    """Compile a request profile and 6D ComputeBudget into an explicit WorkflowDAG."""
    nodes: list[SubTaskNode] = [
        SubTaskNode(
            node_id="node_1_decompose",
            kind="decompose",
            depends_on=[],
            description=f"Profile and structure {profile.family} task into verifiable steps",
        ),
        SubTaskNode(
            node_id="node_2_initial_generate",
            kind="generate",
            depends_on=["node_1_decompose"],
            assigned_tier=initial_tier,
            max_tokens_budget=profile.output_token_estimate,
            requires_reservation=True,
            description=f"Initial budgeted generation on {initial_tier} tier",
        ),
        SubTaskNode(
            node_id="node_3_step_verify",
            kind="verify",
            depends_on=["node_2_initial_generate"],
            requires_reservation=budget.max_verification_calls > 0,
            description="Discriminative tri-state step-structure and equation verification",
        ),
    ]
    if budget.max_model_calls >= 2:
        nodes.append(
            SubTaskNode(
                node_id="node_4_micro_route_handoff",
                kind="micro_route",
                depends_on=["node_3_step_verify"],
                assigned_tier=escalation_tier,
                max_tokens_budget=max(2048, profile.output_token_estimate * 4),
                requires_reservation=True,
                description="Signed-gain cap expansion or prefix-preserving model handoff",
            )
        )
    synth_deps = (
        ["node_3_step_verify", "node_4_micro_route_handoff"]
        if budget.max_model_calls >= 2
        else ["node_3_step_verify"]
    )
    nodes.append(
        SubTaskNode(
            node_id="node_5_selective_synthesize",
            kind="synthesize",
            depends_on=synth_deps,
            requires_reservation=budget.max_tool_calls > 0,
            description="Selective step-verified acceptance gate (Phi_synth) and format normalization",
        )
    )
    return WorkflowDAG(
        task_family=profile.family,
        nodes=nodes,
        max_model_calls=budget.max_model_calls,
        max_verification_calls=budget.max_verification_calls,
        max_tool_calls=budget.max_tool_calls,
    )


def validate_acyclic_dag(nodes: list[SubTaskNode]) -> list[str]:
    """Validate unique node IDs, declared dependencies, and acyclicity; return topological order."""
    by_id: dict[str, SubTaskNode] = {}
    for node in nodes:
        if node.node_id in by_id:
            raise ValueError(f"Duplicate node_id: {node.node_id}")
        by_id[node.node_id] = node

    in_degree: dict[str, int] = {nid: 0 for nid in by_id}
    children: dict[str, list[str]] = {nid: [] for nid in by_id}
    for node in nodes:
        for dep in node.depends_on:
            if dep not in by_id:
                raise ValueError(f"Node {node.node_id} depends on unknown node {dep}")
            children[dep].append(node.node_id)
            in_degree[node.node_id] += 1

    queue = deque([nid for nid, deg in in_degree.items() if deg == 0])
    order: list[str] = []
    while queue:
        nid = queue.popleft()
        order.append(nid)
        for child in children[nid]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                queue.append(child)

    if len(order) != len(by_id):
        raise ValueError("Cycle detected in WorkflowDAG")
    return order


class SideEffectReplayError(RuntimeError):
    """A repair would re-execute a node whose external side effect already happened."""

    def __init__(self, node_ids: list[str]):
        self.node_ids = node_ids
        super().__init__(
            "Repair would re-run completed nodes with external side effects: "
            + ", ".join(node_ids)
            + ". Make them idempotent or pass allow_external_replay=True after review."
        )


class SurgicalDAGState:
    """Dependency-preserving execution state for surgical node repair."""

    def __init__(self, nodes: list[SubTaskNode]):
        self.topo_order = validate_acyclic_dag(nodes)
        self.nodes = {n.node_id: n for n in nodes}
        self.children: dict[str, list[str]] = {n.node_id: [] for n in nodes}
        for n in nodes:
            for dep in n.depends_on:
                self.children[dep].append(n.node_id)
        self.outputs: dict[str, Any] = {}
        self.verified: dict[str, bool] = {}

    def ready_nodes(self) -> list[str]:
        """Return uncompleted node IDs whose declared parents all have outputs."""
        return [
            nid
            for nid in self.topo_order
            if nid not in self.outputs
            and all(dep in self.outputs for dep in self.nodes[nid].depends_on)
        ]

    def parent_artifacts(self, node_id: str) -> dict[str, Any]:
        """Return only the declared parent outputs for a node."""
        return {dep: self.outputs[dep] for dep in self.nodes[node_id].depends_on if dep in self.outputs}

    def record_output(self, node_id: str, output: Any, *, verified: bool) -> None:
        self.outputs[node_id] = output
        self.verified[node_id] = verified

    def transitive_descendants(self, node_id: str) -> set[str]:
        """Return all transitive downstream node IDs depending on node_id."""
        desc: set[str] = set()
        queue = deque(self.children.get(node_id, []))
        while queue:
            cur = queue.popleft()
            if cur not in desc:
                desc.add(cur)
                queue.extend(self.children.get(cur, []))
        return desc

    def external_replays(self, node_id: str) -> list[str]:
        """Completed descendants with external side effects that a repair of node_id would re-run."""
        return sorted(
            nid
            for nid in self.transitive_descendants(node_id)
            if nid in self.outputs and self.nodes[nid].side_effect == "external"
        )

    def repair_node(
        self,
        node_id: str,
        new_output: Any,
        *,
        verified: bool,
        allow_external_replay: bool = False,
    ) -> set[str]:
        """Update node_id and invalidate only transitive descendants if output changed.

        Refuses (before changing any state) when the invalidation would re-run a completed
        node marked `side_effect="external"`, unless the caller explicitly allows it.
        """
        changed = node_id not in self.outputs or self.outputs[node_id] != new_output
        if changed and not allow_external_replay:
            blocked = self.external_replays(node_id)
            if blocked:
                raise SideEffectReplayError(blocked)
        self.outputs[node_id] = new_output
        self.verified[node_id] = verified
        if not changed:
            return set()
        invalidated = self.transitive_descendants(node_id)
        for dep_id in invalidated:
            self.outputs.pop(dep_id, None)
            self.verified.pop(dep_id, None)
        return invalidated

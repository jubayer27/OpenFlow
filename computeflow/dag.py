"""Agentic Directed Acyclic Graph (DAG) workflow compilation and execution receipts.

Breaks a complex request into a bounded sub-task graph:
- Node 1 (decompose): Task profiling and step-structure decomposition
- Node 2 (generate): Initial budgeted model generation
- Node 3 (verify): Discriminative step-structure & equation verification
- Node 4 (micro_route): Conditional cap-expansion or cross-model step handoff
- Node 5 (synthesize): Harm-free Selective Step-Verified Synthesizer & Tool Normalizer
"""

from __future__ import annotations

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

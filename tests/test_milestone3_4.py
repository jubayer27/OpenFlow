"""Tests for Milestone 3 (Surgical DAG repair) and Milestone 4 (Learned continuation controller)."""

import hashlib
import json

import pytest

from computeflow.dag import SubTaskNode, SurgicalDAGState, validate_acyclic_dag
from computeflow.learned_controller import (
    CandidateContinuationAction,
    ContinuationState,
    LinearLogisticContinuationController,
)


def _diamond_nodes() -> list[SubTaskNode]:
    return [
        SubTaskNode(node_id="A", kind="decompose", depends_on=[], description="root"),
        SubTaskNode(node_id="B", kind="generate", depends_on=["A"], description="branch 1"),
        SubTaskNode(node_id="C", kind="generate", depends_on=["A"], description="branch 2"),
        SubTaskNode(
            node_id="D",
            kind="synthesize",
            depends_on=["B", "C"],
            description="join",
        ),
    ]


def test_validate_acyclic_dag_rejects_cycles():
    cyclic = [
        SubTaskNode(node_id="A", kind="decompose", depends_on=["B"], description="a"),
        SubTaskNode(node_id="B", kind="generate", depends_on=["A"], description="b"),
    ]
    with pytest.raises(ValueError, match="Cycle detected"):
        validate_acyclic_dag(cyclic)


def test_surgical_dag_repair_preserves_siblings_and_invalidates_only_descendants():
    state = SurgicalDAGState(_diamond_nodes())
    assert state.ready_nodes() == ["A"]

    state.record_output("A", "plan-1", verified=True)
    assert set(state.ready_nodes()) == {"B", "C"}

    state.record_output("B", "bad-b", verified=False)
    state.record_output("C", "good-c", verified=True)
    assert state.ready_nodes() == ["D"]
    assert state.parent_artifacts("D") == {"B": "bad-b", "C": "good-c"}

    state.record_output("D", "old-d", verified=False)
    assert state.ready_nodes() == []

    # Surgically repair B: C must stay intact, D must be invalidated and ready for re-run.
    invalidated = state.repair_node("B", "fixed-b", verified=True)
    assert invalidated == {"D"}
    assert state.outputs["C"] == "good-c"
    assert state.verified["C"] is True
    assert "D" not in state.outputs
    assert state.ready_nodes() == ["D"]
    assert state.parent_artifacts("D") == {"B": "fixed-b", "C": "good-c"}


def test_linear_logistic_continuation_controller_respects_step_verified_and_hash(tmp_path):
    payload = {
        "controller_id": "test-logistic-r1",
        "rescue_weights": {
            "bias": -0.5,
            "vstate:unverified_bare": 2.0,
            "action:handoff_worker": 1.2,
        },
        "harm_weights": {
            "bias": -2.0,
            "action:handoff_worker": -0.5,
        },
        "cost_penalty_weight": 0.05,
        "harm_aversion_weight": 1.0,
    }
    artifact = tmp_path / "controller.json"
    raw = json.dumps(payload).encode("utf-8")
    artifact.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()

    ctrl = LinearLogisticContinuationController.from_json_file(artifact, expected_sha256=sha)
    actions = [
        CandidateContinuationAction(action="stop"),
        CandidateContinuationAction(
            action="handoff_worker",
            target_tier="large",
            target_max_tokens=2048,
            estimated_tokens=800,
            estimated_micro_usd=500,
        ),
    ]

    # Step-verified state always halts immediately (zero escalation harm).
    verified_state = ContinuationState(
        verifier_state="step_verified",
        task_family="math",
        remaining_tokens=2000,
        remaining_micro_usd=5000,
        remaining_calls=1,
    )
    est_stop = ctrl.recommend(verified_state, actions)
    assert est_stop.action == "stop"

    # Unverified state with positive signed gain selects handoff_worker.
    unverified_state = ContinuationState(
        verifier_state="unverified_bare",
        task_family="math",
        remaining_tokens=2000,
        remaining_micro_usd=5000,
        remaining_calls=1,
    )
    est_go = ctrl.recommend(unverified_state, actions)
    assert est_go.action == "handoff_worker"
    assert est_go.expected_signed_gain > 0.0
    assert est_go.p_rescue > est_go.p_harm

    with pytest.raises(ValueError, match="hash mismatch"):
        LinearLogisticContinuationController.from_json_file(artifact, expected_sha256="deadbeef")

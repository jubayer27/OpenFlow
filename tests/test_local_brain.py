"""Tests for Local Brain SLM decomposition & BARD-SR sub-task routing and quality gates."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

from computeflow.contracts import (
    ComputeBudget,
    ExecuteRequest,
    ModelDescriptor,
    RequestStatus,
)
from computeflow.controller import execute
from computeflow.local_brain import (
    LocalRoutingBrainModel,
    allocate_bard_sr,
    classify_model_cost_tier,
    decompose_prompt_to_subtasks,
    resolve_node_output_harm_free,
    verify_and_plan_surgical_repair,
    verify_code_ast,
)
from computeflow.policies import ensure_defaults
from computeflow.research.brain_dataset import (
    convert_row_to_bard_sr_training_pair,
    fit_brain_artifact_from_records,
    load_records_from_local_file,
    prepare_imported_dataset_for_training,
)
from computeflow.storage import Store


def _mixed_free_paid_pool() -> tuple[ModelDescriptor, ...]:
    """Construct a synthetic pool with Local, Free-Tier, and Paid Specialist models."""
    return (
        ModelDescriptor(
            id="local-qwen-small",
            provider="ollama",
            tier="small",
            context_limit=8192,
            output_limit=1024,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="synthetic-v1",
            synthetic=True,
        ),
        ModelDescriptor(
            id="free-groq-medium",
            provider="groq",
            tier="medium",
            context_limit=8192,
            output_limit=2048,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="synthetic-v1",
            supports_schema=True,
            synthetic=True,
        ),
        ModelDescriptor(
            id="paid-frontier-large",
            provider="openai",
            tier="large",
            context_limit=16384,
            output_limit=4096,
            input_micro_usd_per_1k=1500,
            output_micro_usd_per_1k=3000,
            price_snapshot_id="synthetic-v1",
            supports_schema=True,
            synthetic=True,
        ),
    )


def test_cost_tier_classification_and_code_verifier():
    pool = _mixed_free_paid_pool()
    assert classify_model_cost_tier(pool[0]) == "local"
    assert classify_model_cost_tier(pool[1]) == "free"
    assert classify_model_cost_tier(pool[2]) == "paid"

    ok, sig = verify_code_ast("```python\ndef add(a, b):\n    return a + b\n```")
    assert ok and sig == "code_ast_valid"

    bad_ok, bad_sig = verify_code_ast("```python\ndef broken(a, b\n    return a\n```")
    assert not bad_ok and bad_sig == "code_syntax_error"


def test_subtask_decomposition_single_vs_compound_and_slm_hook():
    # Single-intent prompt stays 1 node (no over-splitting)
    single_nodes, src1 = decompose_prompt_to_subtasks(
        "Calculate 24 * 15 + 8 step by step."
    )
    assert len(single_nodes) == 1
    assert src1 == "rule_fallback"
    assert single_nodes[0].family == "math"
    assert single_nodes[0].verifier_kind == "step_math"

    # Compound multi-intent prompt splits into topological DAG nodes
    compound_prompt = (
        "Extract the user fields from the log as JSON and then write a Python function "
        "to validate the concurrent thread safety; finally, summarize the key points."
    )
    multi_nodes, src2 = decompose_prompt_to_subtasks(compound_prompt)
    assert len(multi_nodes) == 3
    assert src2 == "rule_fallback"
    assert multi_nodes[0].family == "extraction"
    assert multi_nodes[1].family == "coding"
    assert multi_nodes[2].family == "summarization"
    assert multi_nodes[1].depends_on == ["subtask_1"]
    assert multi_nodes[2].depends_on == ["subtask_2"]

    # Pluggable Local SLM callable hook
    def fake_slm(prompt: str) -> list[dict]:
        return [
            {"sub_prompt": "Parse JSON schema from input"},
            {"sub_prompt": "Prove the time complexity equation rigorously"},
        ]

    slm_nodes, src3 = decompose_prompt_to_subtasks("Custom request", local_slm_fn=fake_slm)
    assert src3 == "local_slm"
    assert len(slm_nodes) == 2
    assert slm_nodes[0].family == "extraction"
    assert slm_nodes[1].family == "math"


def test_bard_sr_accuracy_floor_and_recovery_buffer_allocation():
    pool = _mixed_free_paid_pool()
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.05"),
        max_total_tokens=12000,
        max_model_calls=4,
    )
    compound_prompt = (
        "Summarize the short note and then prove rigorously the derivative equation step 1 then step 2"
    )
    dag_plan = allocate_bard_sr(
        compound_prompt,
        budget,
        pool,
        quality_floor=0.55,
    )
    assert dag_plan.quality_floor_satisfied
    assert dag_plan.is_multi_node
    assert len(dag_plan.nodes) == 2

    # Node 1 (summarization) can use free/local tier with a recovery buffer reserved
    n1_assign = dag_plan.assignments["subtask_1"]
    assert n1_assign.cost_tier in ("local", "free")
    assert n1_assign.fallback_model_id == "paid-frontier-large"
    assert n1_assign.recovery_buffer_tokens > 0
    assert n1_assign.predicted_quality_lower >= n1_assign.required_quality_floor

    # If quality floor is impossibly high for the budget/models, BARD-SR abstains upfront
    impossible = allocate_bard_sr(
        "Refactor the entire distributed architecture concurrency race condition",
        ComputeBudget(max_cost_usd=Decimal("0.00"), max_model_calls=1),
        (pool[0],),  # only small model with 1 call (no recovery buffer possible)
        quality_floor=0.85,
    )
    assert not impossible.quality_floor_satisfied
    assert impossible.abstain_reason is not None
    assert "insufficient_budget_for_quality_floor" in impossible.abstain_reason


def test_surgical_node_repair_and_harm_free_synthesis():
    pool = _mixed_free_paid_pool()
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.05"),
        max_total_tokens=8192,
        max_model_calls=2,
    )
    dag_plan = allocate_bard_sr("Calculate 15 * 4 + 10", budget, pool)
    node = dag_plan.nodes[0]
    assign = dag_plan.assignments[node.node_id]

    # Case 1: Node output is unverified bare guess -> plans surgical repair on paid frontier model
    ver_bare, repair_plan, repair_prompt = verify_and_plan_surgical_repair(
        node,
        assign,
        "#### 70",
        "stop",
        budget,
        pool,
    )
    assert ver_bare.state == "unverified_bare"
    assert repair_plan is not None
    assert repair_plan.model_id == "paid-frontier-large"
    assert "step by step" in repair_prompt.lower()

    # Case 2: Node output is already step_verified -> no repair plan (saves budget!)
    ver_ok, no_repair, _ = verify_and_plan_surgical_repair(
        node,
        assign,
        "Step 1: 15 * 4 = 60\nStep 2: 60 + 10 = 70\n#### 70",
        "stop",
        budget,
        pool,
    )
    assert ver_ok.state == "step_verified"
    assert no_repair is None

    # Harm-free synthesis keeps step_verified over unverified_bare
    best_ans, best_idx, reason = resolve_node_output_harm_free(
        node,
        [
            ("Step 1: 15 * 4 = 60\nStep 2: 60 + 10 = 70\n#### 70", ver_ok),
            ("#### 999", ver_bare),
        ],
    )
    assert best_idx == 0
    assert "retained_initial_step_verified" in reason
    assert best_ans.endswith("#### 70")


def test_controller_execute_bard_sr_multi_node_and_surgical_recovery(tmp_path: Path):
    store = Store(f"sqlite:///{tmp_path / 'bard_sr.db'}")
    ensure_defaults(store)

    # 1. Multi-node compound request under bard-sr-v1
    req_multi = ExecuteRequest(
        prompt=(
            "Summarize this short release note and then calculate the total equation "
            "for 12 * 5 + 3."
        ),
        policy="bard-sr-v1",
        constraints=ComputeBudget(
            max_cost_usd=Decimal("0.05"),
            max_total_tokens=8192,
            max_model_calls=4,
            max_verification_calls=4,
        ),
    )
    res_multi = asyncio.run(execute(req_multi, store))
    assert res_multi.status == RequestStatus.COMPLETED
    assert res_multi.stop_reason.startswith("bard_sr_")
    assert len(res_multi.plans) >= 2

    events = store.events(res_multi.request_id)
    event_types = [e["event_type"] for e in events]
    assert "bard_sr_allocated" in event_types
    assert "subtask_resolved" in event_types

    # 2. Surgical node repair on JSON format failure under bard-sr-v1
    req_repair = ExecuteRequest(
        prompt="Extract the deployment status as JSON.",
        policy="bard-sr-v1",
        expected_format="json",
        mock_scenario="format_failure",
        constraints=ComputeBudget(
            max_cost_usd=Decimal("0.05"),
            max_total_tokens=8192,
            max_model_calls=2,
            max_verification_calls=2,
        ),
    )
    res_repair = asyncio.run(execute(req_repair, store))
    assert res_repair.status == RequestStatus.COMPLETED
    assert len(res_repair.plans) == 2
    assert res_repair.plans[1].reason.startswith("surgical_node_repair_")


def test_opensource_dataset_importer_and_local_routing_brain_model(tmp_path: Path):
    """Verify open-source schema import (RouterBench, TaskBench, instruction) and LocalRoutingBrainModel."""
    import json

    sample_opensource_rows = [
        # RouterBench-style row with model scores & cost
        {
            "prompt": "Prove by induction that the sum of the first n odd integers is n^2.",
            "eval_name": "math",
            "difficulty": 0.72,
            "gpt-4": 1.0,
            "gpt-4|total_cost": 0.012,
            "mistral-7b-chat": 0.0,
            "mistral-7b-chat|total_cost": 0.0002,
        },
        {
            "prompt": "Calculate the derivative of x^3 + 4x and verify at x=2.",
            "eval_name": "math",
            "difficulty": 0.70,
            "gpt-4": 1.0,
            "gpt-4|total_cost": 0.010,
            "mistral-7b-chat": 0.0,
            "mistral-7b-chat|total_cost": 0.0002,
        },
        {
            "prompt": "Solve the linear congruence 7x = 1 (mod 30).",
            "eval_name": "math",
            "difficulty": 0.75,
            "gpt-4": 1.0,
            "gpt-4|total_cost": 0.011,
            "mistral-7b-chat": 0.0,
            "mistral-7b-chat|total_cost": 0.0002,
        },
        # TaskBench-style row with explicit sub-task DAG steps
        {
            "user_request": "Write a Python sorting helper and summarize its complexity.",
            "task_steps": [
                {"sub_prompt": "Write a Python merge_sort(arr) function.", "family": "coding"},
                {"sub_prompt": "Summarize the time and space complexity in two sentences.", "family": "summarization"},
            ],
        },
        # Held-out test row must be automatically filtered out when loading from JSON
        {
            "prompt": "Held-out test prompt that must not enter training.",
            "split": "test",
        },
    ]

    src_json = tmp_path / "imported_opensource.json"
    src_json.write_text(json.dumps(sample_opensource_rows), encoding="utf-8")

    loaded = load_records_from_local_file(src_json)
    assert len(loaded) == 4  # 'test' split row excluded

    artifact = fit_brain_artifact_from_records(loaded, source_datasets=["test_routerbench"])
    assert "math:hard:large:1024" in artifact.cells
    assert artifact.cells["math:hard:large:1024"].observations == 3
    assert artifact.cells["math:hard:large:1024"].mean_quality_hat == 1.0

    # Convert TaskBench row and verify multi-node DAG is preserved
    pair = convert_row_to_bard_sr_training_pair(loaded[3], artifact=artifact)
    assert pair is not None
    sft_rec, dpo_rec = pair
    chosen_payload = json.loads(sft_rec["messages"][-1]["content"])
    assert chosen_payload["is_multi_node"] is True
    assert len(chosen_payload["subtasks"]) == 2
    assert dpo_rec["signed_gain_margin"] >= 0.10

    # Prepare full training folder & save/load LocalRoutingBrainModel
    out_data_dir = tmp_path / "prepared_data"
    manifest = prepare_imported_dataset_for_training(loaded, ["local:imported_opensource.json"], out_data_dir)
    assert manifest["sft_examples"] == 4
    assert manifest["dpo_preference_pairs"] == 4

    model_dir = tmp_path / "saved_brain_model"
    brain = LocalRoutingBrainModel(brain_artifact=artifact, quality_floor=0.60)
    brain.save_pretrained(str(model_dir))

    reloaded_brain = LocalRoutingBrainModel.from_pretrained(str(model_dir), quality_floor=0.60)
    assert reloaded_brain.brain_artifact is not None
    assert reloaded_brain.brain_artifact.sha256 == artifact.sha256

    pool = _mixed_free_paid_pool()
    dag = reloaded_brain.route(
        "Step 1: Summarize this note.\nStep 2: Prove by induction that sum of odd integers is n^2.",
        ComputeBudget(max_cost_usd=Decimal("0.05"), max_total_tokens=4096, max_model_calls=3),
        pool,
    )
    assert dag.is_multi_node is True
    assert dag.quality_floor_satisfied is True
    first_plan = dag.assignments["subtask_1"].primary_plan
    assert f"calibrated_{artifact.sha256[:12]}" in first_plan.selection_basis


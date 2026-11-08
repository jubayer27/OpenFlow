"""Tests for Compound AI DAG orchestration, step verifiers, tools, and micro-routing."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

from computeflow.contracts import ComputeBudget, ExecuteRequest, RequestStatus
from computeflow.controller import execute
from computeflow.dag import compile_workflow_dag
from computeflow.micro_router import (
    build_step_structured_prompt,
    decide_micro_route,
    selective_step_verified_synthesis,
)
from computeflow.planner import plan, profile
from computeflow.policies import ensure_defaults
from computeflow.registry import catalog
from computeflow.research.compound_eval import (
    evaluate_pilot_cross_provider_panel,
    evaluate_v6_compound_panel,
    evaluate_v6_heldout_policy_runs,
)
from computeflow.storage import Store
from computeflow.tools import (
    audit_step_equations,
    safe_eval_arithmetic,
    strict_numeric_parse,
    synthesize_and_normalize,
)
from computeflow.verifiers import extract_verified_prefix_steps, verify_step_structure


def test_safe_eval_arithmetic_and_equation_audit():
    assert safe_eval_arithmetic("12 * 4 + 2") == Decimal("50")
    assert safe_eval_arithmetic("(100 - 25) / 3") == Decimal("25")
    assert safe_eval_arithmetic("__import__('os')") is None

    total_eqs, mismatches = audit_step_equations(
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 50\n#### 50"
    )
    assert total_eqs == 2
    assert mismatches == []

    total_bad, bad_list = audit_step_equations(
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 55\n#### 55"
    )
    assert total_bad == 2
    assert len(bad_list) == 1


def test_synthesize_and_normalize_repairs_format_and_percent_ambiguity():
    # Trailing prose after ####
    repaired = synthesize_and_normalize(
        "How many apples are left? Give the final answer after ####.",
        "Step 1: 10 - 3 = 7\n#### 7\nHope this helps!",
        expected_format="text",
        task_family="math",
    )
    assert strict_numeric_parse(repaired) == Decimal("7")

    # Percentage vs decimal ambiguity when prompt asks for percentage
    pct_repaired = synthesize_and_normalize(
        "What percentage of cars are red? Give the final answer as a decimal number after ####.",
        "Red cars = 4 / 25 = 0.16 = 16%\n#### 0.16",
        expected_format="text",
        task_family="math",
    )
    assert strict_numeric_parse(pct_repaired) == Decimal("16")

    # JSON markdown fence extraction
    json_repaired = synthesize_and_normalize(
        "Extract the router metadata as JSON.",
        'Here is the JSON:\n```json\n{"name": "OpenFlow", "version": 80}\n```',
        expected_format="json",
        task_family="extraction",
    )
    assert json_repaired == '{"name": "OpenFlow", "version": 80}'


def test_verify_step_structure_tri_state_and_prefix_extraction():
    prompt = "What is 12 * 4 + 2? Give the final answer on its own line after ####."

    ver_ok = verify_step_structure(
        prompt,
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 50\n#### 50",
        "stop",
        task_family="math",
    )
    assert ver_ok.state == "step_verified"
    assert ver_ok.validity == "valid"

    ver_bare = verify_step_structure(
        prompt,
        "#### 50",
        "stop",
        task_family="math",
    )
    assert ver_bare.state == "unverified_bare"

    ver_trunc = verify_step_structure(
        prompt,
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 =",
        "length",
        task_family="math",
    )
    assert ver_trunc.state == "truncated"
    assert ver_trunc.validity == "invalid"

    ver_mismatch = verify_step_structure(
        prompt,
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 52\n#### 52",
        "stop",
        task_family="math",
    )
    assert ver_mismatch.state == "equation_mismatch"

    prefix = extract_verified_prefix_steps(
        "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 52\n#### 52"
    )
    assert prefix == ["Step 1: 12 * 4 = 48"]


def test_selective_step_verified_synthesis_zero_harm_guarantee():
    prompt = "What is 12 * 4 + 2? Give the final answer after ####."
    step1_ans = "Step 1: 12 * 4 = 48\nStep 2: 48 + 2 = 50\n#### 50"
    step2_collapsed = "#### 46"

    ver1 = verify_step_structure(prompt, step1_ans, "stop", task_family="math")
    ver2 = verify_step_structure(prompt, step2_collapsed, "stop", task_family="math")

    # Proposition 1: A step_verified candidate must never be overwritten by an unverified_bare collapse
    synth_ans, idx, reason = selective_step_verified_synthesis(
        prompt,
        [(step1_ans, ver1), (step2_collapsed, ver2)],
        task_family="math",
    )
    assert idx == 0
    assert reason == "retained_initial_step_verified_rejected_unverified_escalation"
    assert strict_numeric_parse(synth_ans) == Decimal("50")


def test_compile_workflow_dag_and_micro_route_decision(tmp_path: Path):
    store = Store(f"sqlite:///{tmp_path / 'dag.db'}")
    ensure_defaults(store)
    p = profile("Calculate 25 * 16 + 12 step by step and output after ####.")
    budget = ComputeBudget(max_model_calls=2, max_total_tokens=4096, max_verification_calls=2)
    dag = compile_workflow_dag(p, budget)
    assert len(dag.nodes) == 5
    assert dag.nodes[0].kind == "decompose"
    assert dag.nodes[-1].kind == "synthesize"

    models = tuple(catalog(store, "mock"))
    from computeflow.contracts import PolicyConfig

    policy = PolicyConfig.model_validate(store.get_policy("compound-v1")["config"])
    initial_plan = plan(p, budget, models, policy)
    assert initial_plan is not None

    # When step_verified -> stop immediately
    ver_ok = verify_step_structure(
        "Calculate 25 * 16 + 12",
        "25 * 16 = 400\n400 + 12 = 412\n#### 412",
        "stop",
        task_family="math",
    )
    dec_stop = decide_micro_route(p, budget, models, policy, initial_plan, ver_ok)
    assert dec_stop.action == "stop"
    assert dec_stop.next_plan is None

    # When truncated -> expand cap / escalate
    ver_trunc = verify_step_structure(
        "Calculate 25 * 16 + 12",
        "25 * 16 = 400\n",
        "length",
        task_family="math",
    )
    dec_esc = decide_micro_route(
        p,
        budget,
        models,
        policy,
        initial_plan,
        ver_trunc,
        original_prompt="Calculate 25 * 16 + 12",
        previous_answer="25 * 16 = 400\n",
    )
    assert dec_esc.action in ("expand_cap", "handoff_model")
    assert dec_esc.next_plan is not None


def test_controller_execute_compound_v1_end_to_end(tmp_path: Path):
    store = Store(f"sqlite:///{tmp_path / 'compound.db'}")
    ensure_defaults(store)

    # 1. JSON format recovery under compound-v1
    req_json = ExecuteRequest(
        prompt="Extract router name and category as JSON.",
        policy="compound-v1",
        expected_format="json",
        mock_scenario="format_failure",
        constraints=ComputeBudget(
            max_model_calls=2,
            max_total_tokens=4096,
            max_cost_usd=Decimal("0.05"),
            max_verification_calls=2,
        ),
    )
    res_json = asyncio.run(execute(req_json, store))
    assert res_json.status == RequestStatus.COMPLETED
    assert len(res_json.plans) == 2
    assert res_json.stop_reason.startswith("compound_")

    events = store.events(res_json.request_id)
    event_types = [e["event_type"] for e in events]
    assert "dag_compiled" in event_types
    assert "verification_started" in event_types
    assert "replanned" in event_types
    assert "compound_synthesized" in event_types


def test_real_data_compound_evaluation_panels():
    root = Path(__file__).resolve().parents[1]
    v6_manifest = root / "experiments/runs/nvidia-development-v6/development/0/dataset.json"
    v6_obs = root / "experiments/runs/nvidia-development-v6/development/0/collection/observations.json"
    assert v6_manifest.exists() and v6_obs.exists()
    v6_report = evaluate_v6_compound_panel(v6_manifest, v6_obs)
    assert v6_report["policies"]["static_super_512"]["correct"] == 47
    assert v6_report["policies"]["compound_selective_raw_512_to_2048"]["correct"] >= 59
    assert v6_report["policies"]["compound_selective_raw_512_to_2048"]["harmed_vs_super_512"] == 0
    assert v6_report["policies"]["compound_full_dag_v080"]["correct"] == 63
    assert v6_report["policies"]["compound_full_dag_v080"]["harmed_vs_super_512"] == 0
    assert v6_report["step_verified_trajectory_analysis"]["super_512_step_verified_norm_accuracy"] >= 0.94
    assert v6_report["step_verified_trajectory_analysis"]["any_step_verified_compound_accuracy"] >= 0.90

    heldout_manifest = root / "experiments/runs/nvidia-development-v6/policy-evaluation/development/0/dataset.json"
    heldout_obs = root / "experiments/runs/nvidia-development-v6/policy-evaluation/development/0/collection/observations.json"
    assert heldout_manifest.exists() and heldout_obs.exists()
    heldout_report = evaluate_v6_heldout_policy_runs(heldout_manifest, heldout_obs)
    assert heldout_report["static_router_v0"]["correct"] == 3
    assert heldout_report["calibrated_research_full_v075"]["correct"] == 9
    assert heldout_report["compound_v080_single_step_recovered"]["correct"] == 12
    assert heldout_report["compound_v080_single_step_recovered"]["accuracy"] >= 0.92
    assert heldout_report["step_verified_subset_accuracy"] == 1.0

    pilot_manifest = root / "experiments/runs/pilot-plan-2026-10-13/dataset.json"
    pilot_obs = root / "experiments/runs/pilot-plan-2026-10-13/collection/observations.json"
    assert pilot_manifest.exists() and pilot_obs.exists()
    pilot_report = evaluate_pilot_cross_provider_panel(pilot_manifest, pilot_obs)
    assert pilot_report["compound_cross_provider_v080"]["correct"] == 10
    assert pilot_report["compound_cross_provider_v080"]["accuracy"] == 1.0

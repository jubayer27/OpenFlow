"""Unit & integration tests for CF-116 (runtime speedups), CF-117 (V_code + Hybrid Router), and CF-118 (Parallel DAG)."""

from __future__ import annotations

import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from computeflow import live_provider
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.learned_controller import (
    CandidateContinuationAction,
    ContinuationState,
    LinearLogisticContinuationController,
    choose_hybrid_action,
)
from computeflow.live_workflow import HostedWorkflow, WorkflowRequest
from computeflow.provider import ProviderObservation
from computeflow.storage import Store
from computeflow.verifiers import verify_prompt_code_examples, verify_step_structure


def test_vcode_catches_buggy_code_using_only_prompt_doctests() -> None:
    prompt = (
        'def add_two(x: int) -> int:\n'
        '    """Return x + 2.\n'
        '    >>> add_two(3)\n'
        '    5\n'
        '    >>> add_two(10)\n'
        '    12\n'
        '    """\n'
    )
    buggy = "```python\ndef add_two(x: int) -> int:\n    return x + 1\n```"
    correct = "```python\ndef add_two(x: int) -> int:\n    return x + 2\n```"

    # Without V_code, AST-only verifier marks buggy syntax-valid code as step_verified.
    res_ast = verify_step_structure(prompt, buggy, "stop", expected_format="code", task_family="coding")
    assert res_ast.state == "step_verified"

    # With V_code enabled, public prompt doctests catch the semantic bug at $0 API cost.
    res_bug = verify_step_structure(
        prompt, buggy, "stop", expected_format="code", task_family="coding", enable_code_example_check=True
    )
    assert res_bug.state == "format_invalid"
    assert res_bug.failure_category == "semantic_example_failure"

    res_ok = verify_step_structure(
        prompt, correct, "stop", expected_format="code", task_family="coding", enable_code_example_check=True
    )
    assert res_ok.state == "step_verified"
    assert res_ok.signal == "python_ast_and_examples_valid"


def test_vcode_sandbox_blocks_unsafe_imports_and_infinite_loops() -> None:
    prompt = "def f(x):\n    '''\n    >>> f(1)\n    2\n    '''\n"
    unsafe_code = "import os\ndef f(x):\n    return x + 1\n"
    ok, reason = verify_prompt_code_examples(prompt, unsafe_code)
    assert ok is None and reason == "unsafe_import_skipped"

    inf_loop = "def f(x):\n    while True:\n        pass\n"
    ok2, reason2 = verify_prompt_code_examples(prompt, inf_loop, timeout_seconds=0.15)
    assert ok2 is False and reason2 == "prompt_example_timeout"


def test_unified_hybrid_router_respects_6d_caps_and_skips_2hop_on_high_margin() -> None:
    # High specialist margin -> direct 1-hop specialist avoids wasted Call 1 latency & tokens
    dec_direct = choose_hybrid_action(
        fast_model="fast-8b",
        fast_prob=0.55,
        fast_est_tokens=400,
        fast_est_latency_ms=1000,
        specialist_model="spec-70b",
        specialist_prob=0.92,
        specialist_est_tokens=900,
        specialist_est_latency_ms=3000,
        max_tokens=2000,
        max_latency_ms=5000,
    )
    assert dec_direct.mode == "direct_specialist_1hop"
    assert dec_direct.primary_model == "spec-70b"

    # Tight latency SLA excludes slow specialist -> falls back cleanly to feasible fast 1-hop
    dec_sla = choose_hybrid_action(
        fast_model="fast-8b",
        fast_prob=0.75,
        fast_est_tokens=400,
        fast_est_latency_ms=1200,
        specialist_model="spec-70b",
        specialist_prob=0.92,
        specialist_est_tokens=900,
        specialist_est_latency_ms=4500,
        max_tokens=2000,
        max_latency_ms=2500,
    )
    assert dec_sla.mode == "fast_1hop"
    assert dec_sla.primary_model == "fast-8b"

    # Uncertain middle margin with room for 2 hops -> surgical 2-hop cascade
    dec_casc = choose_hybrid_action(
        fast_model="fast-8b",
        fast_prob=0.78,
        fast_est_tokens=400,
        fast_est_latency_ms=900,
        specialist_model="spec-70b",
        specialist_prob=0.86,
        specialist_est_tokens=800,
        specialist_est_latency_ms=2000,
        max_tokens=3000,
        max_latency_ms=6000,
    )
    assert dec_casc.mode == "surgical_2hop_cascade"
    assert dec_casc.primary_model == "fast-8b"
    assert dec_casc.specialist_model == "spec-70b"


def test_latency_penalty_weight_influences_continuation_controller() -> None:
    ctrl_no_lat = LinearLogisticContinuationController(
        rescue_weights={"bias": 1.0},
        harm_weights={"bias": -3.0},
        cost_penalty_weight=0.0,
        latency_penalty_weight=0.0,
    )
    ctrl_lat = LinearLogisticContinuationController(
        rescue_weights={"bias": 1.0},
        harm_weights={"bias": -3.0},
        cost_penalty_weight=0.0,
        latency_penalty_weight=0.25,
    )
    state = ContinuationState(verifier_state="truncated", remaining_calls=1, remaining_tokens=2048)
    slow_cand = CandidateContinuationAction(
        action="handoff_worker", target_tier="large", target_max_tokens=512, estimated_latency_ms=5000
    )
    est_no = ctrl_no_lat.recommend(state, [CandidateContinuationAction(action="stop"), slow_cand])
    est_lat = ctrl_lat.recommend(state, [CandidateContinuationAction(action="stop"), slow_cand])
    assert est_no.action == "handoff_worker"
    assert est_lat.action == "stop"


def test_shared_http_client_pool_reuses_connection_and_closes_cleanly() -> None:
    async def _run() -> None:
        await live_provider.close_shared_clients()
        async with live_provider._acquire_client() as c1, live_provider._acquire_client() as c2:
            assert c1 is c2
            assert isinstance(c1, httpx.AsyncClient)
        await live_provider.close_shared_clients()
        assert len(live_provider._SHARED_CLIENTS) == 0

    asyncio.run(_run())


def test_streaming_think_starvation_detector() -> None:
    assert not live_provider.detect_streaming_think_starvation("<think>short</think>42", 128)
    assert not live_provider.detect_streaming_think_starvation("<think>short", 128)
    long_unclosed = "<think>" + ("reasoning " * 40)
    assert live_provider.detect_streaming_think_starvation(long_unclosed, 128)


def test_hosted_workflow_executes_independent_siblings_in_parallel(tmp_path: Path) -> None:
    async def _run() -> None:
        store = Store(f"sqlite:///{tmp_path / 'par.db'}")
        m_small = ModelDescriptor(
            id="local-small",
            provider="ollama",
            provider_model_id="qwen3.5:0.8b",
            tier="small",
            context_limit=8192,
            output_limit=2048,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="local-ollama-zero-usd",
            synthetic=False,
        )
        m_mid = ModelDescriptor(
            id="local-mid",
            provider="ollama",
            provider_model_id="qwen3.5:2b",
            tier="medium",
            context_limit=8192,
            output_limit=2048,
            input_micro_usd_per_1k=0,
            output_micro_usd_per_1k=0,
            price_snapshot_id="local-ollama-zero-usd",
            synthetic=False,
        )
        att = {"attested_on": "fixture"}

        in_flight = 0
        max_concurrent = 0

        async def mock_transport(model: ModelDescriptor, text: str, cap: int) -> ProviderObservation:
            nonlocal in_flight, max_concurrent
            if "Decompose the user request" in text:
                plan_json = json.dumps(
                    {
                        "nodes": [
                            {"key": "step1", "title": "Compute", "task": "Compute 2+2", "depends_on": [], "tier": "small"},
                            {"key": "step2", "title": "Extract", "task": "Extract ID", "depends_on": [], "tier": "medium"},
                            {"key": "step3", "title": "Combine", "task": "Combine both", "depends_on": ["step1", "step2"], "tier": "medium"},
                        ]
                    }
                )
                return ProviderObservation(plan_json, Usage(input_tokens=40, output_tokens=60), "stop", reported_model_id=model.provider_model_id)

            in_flight += 1
            max_concurrent = max(max_concurrent, in_flight)
            await asyncio.sleep(0.15)
            in_flight -= 1
            answer = "Step 1: 2 + 2 = 4\nStep 2: Verified result.\n#### 4"
            return ProviderObservation(answer, Usage(input_tokens=30, output_tokens=20), "stop", reported_model_id=model.provider_model_id)

        req = WorkflowRequest(
            prompt="Compute and extract in parallel",
            planner_model="local-mid",
            worker_models=["local-small", "local-mid"],
            authorize_live=True,
            max_cost_usd=Decimal(0),
        )
        wf = HostedWorkflow(
            req, store, tmp_path / "wf", pool=(m_small, m_mid), transport=mock_transport, attestation=att
        )
        t0 = time.monotonic()
        snap = await wf.run()
        elapsed = time.monotonic() - t0
        assert snap["status"] == "completed"
        assert snap["parallel_execution"] is True
        assert snap["parallel_waves"] == [["step1", "step2"], ["step3"]]
        assert max_concurrent == 2
        assert elapsed < 1.5
        assert snap["budget"]["violations"] == []

    asyncio.run(_run())


def test_r5_hybrid_and_vcode_report_integrity() -> None:
    report_path = Path("experiments/models/multidomain-hybrid-r5/hybrid_r5_report.json")
    if not report_path.exists():
        pytest.skip("r5 report not present")
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["task_id"] == "CF-117"
    assert data["post_unseal_revision"] is True
    assert data["api_spend_usd"] == 0.0
    dev_hyb = data["unconstrained_dev"]["openflow_unified_hybrid_vcode"]
    dev_rl = data["unconstrained_dev"]["routellm_6d_gate"]
    assert dev_hyb["admission_violations"] == 0
    assert dev_hyb["accuracy"] >= dev_rl["accuracy"]
    assert dev_hyb["mean_tokens"] < dev_rl["mean_tokens"]
    assert dev_hyb["mean_latency_ms"] < dev_rl["mean_latency_ms"]
    fin_hyb = data["unconstrained_final_post_unseal"]["openflow_unified_hybrid_vcode"]
    assert fin_hyb["per_domain"]["humaneval"]["accuracy"] == 1.0
    assert fin_hyb["admission_violations"] == 0


def test_r3_live_parallel_dag_report_integrity() -> None:
    report_path = Path("experiments/models/live-dag-benchmark-r3/live_dag_parallel_r3_report.json")
    if not report_path.exists():
        pytest.skip("r3 live parallel DAG report not present")
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["task_id"] == "CF-118"
    assert data["api_spend_usd"] == 0.0
    assert data["n_tasks"] == 60
    assert data["durable_ledger_violations"] == 0
    assert data["sibling_preservation_rate_pct"] == 100.0
    assert data["unknown_usage_halts_enforced"] == data["unknown_usage_faults_injected"] == 10
    acc = data["accuracy"]
    assert acc["hybrid_pct"] > acc["unrepaired_pct"] + 30.0
    assert acc["hybrid_harmed"] == 0
    assert acc["hybrid_mcnemar_p"] < 1e-5
    lat = data["latency_ms"]
    assert lat["hybrid_par_savings_vs_restart_pct"] > 20.0
    assert lat["hybrid_par_savings_vs_recr_par_pct"] > 5.0
    tok = data["mean_tokens"]
    assert tok["hybrid_savings_vs_restart_pct"] > 15.0
    assert tok["hybrid_savings_vs_recr_d_pct"] > 10.0

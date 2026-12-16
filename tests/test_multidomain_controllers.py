"""Tests for CF-102/CF-103 multi-domain verifiers, 3-family controllers, and study receipts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from computeflow.learned_controller import (
    CandidateContinuationAction,
    ContinuationState,
    GBDTContinuationController,
    LinearLogisticContinuationController,
    MLPContinuationController,
    load_continuation_controller,
)
from computeflow.verifiers import verify_step_structure


def test_verifier_detects_unclosed_thinking_and_strips_closed_thinking():
    unclosed = "<think>\nLet me analyze step by step... infinite loop"
    res_trunc = verify_step_structure(
        "Write add", unclosed, "stop", expected_format="code", task_family="coding"
    )
    assert res_trunc.state == "truncated"
    assert res_trunc.signal == "unclosed_thinking_block"

    closed_code = "<think>\nChecked edge cases.\n</think>\n```python\ndef add(a, b):\n    return a + b\n```"
    res_ok = verify_step_structure(
        "def add(a: int, b: int) -> int:\n    pass",
        closed_code,
        "stop",
        expected_format="code",
        task_family="coding",
    )
    assert res_ok.state == "step_verified"
    assert res_ok.signal == "python_ast_valid"

    wrong_sym = "<think>\nDone.\n</think>\n```python\ndef wrong_name(a, b):\n    return a + b\n```"
    res_missing = verify_step_structure(
        "def add(a: int, b: int) -> int:\n    pass",
        wrong_sym,
        "stop",
        expected_format="code",
        task_family="coding",
    )
    assert res_missing.state == "format_invalid"
    assert res_missing.signal == "missing_required_symbol"


def test_verifier_multiple_choice_reasoning():
    prompt = "Which option is true?\nA) First\nB) Second"
    good = "Let us compare both options carefully based on physics.\nFirst is false.\nAnswer: B)"
    res_good = verify_step_structure(
        prompt, good, "stop", expected_format="mc", task_family="mc_reasoning"
    )
    assert res_good.state == "step_verified"
    assert res_good.strict_format_valid is True

    bare = "Answer: B"
    res_bare = verify_step_structure(
        prompt, bare, "stop", expected_format="mc", task_family="mc_reasoning"
    )
    assert res_bare.state == "unverified_bare"

    bad = "I am not sure which one could possibly work."
    res_bad = verify_step_structure(
        prompt, bad, "stop", expected_format="mc", task_family="mc_reasoning"
    )
    assert res_bad.state == "format_invalid"
    assert res_bad.signal == "mc_choice_missing"


def test_mlp_and_gbdt_controllers_hash_verification_and_step_verified_halt(tmp_path: Path):
    mlp_payload = {
        "controller_family": "mlp",
        "controller_id": "test-mlp-v2",
        "feature_names": ["bias", "vstate:truncated", "action:handoff_worker"],
        "w1": [[0.5, -0.2], [2.5, 0.1], [1.0, 0.0]],
        "b1": [0.0, 0.0],
        "w2_rescue": [1.5, 0.0],
        "b2_rescue": -0.5,
        "w2_harm": [-1.0, 0.0],
        "b2_harm": -1.5,
        "temperature": 1.0,
        "cost_penalty_weight": 0.02,
        "harm_aversion_weight": 1.0,
    }
    mlp_path = tmp_path / "mlp.json"
    mlp_raw = json.dumps(mlp_payload).encode("utf-8")
    mlp_path.write_bytes(mlp_raw)
    mlp_sha = hashlib.sha256(mlp_raw).hexdigest()

    gbdt_payload = {
        "controller_family": "gbdt",
        "controller_id": "test-gbdt-v2",
        "rescue_base_log_odds": -1.0,
        "harm_base_log_odds": -2.0,
        "rescue_trees": [
            {"feature": "vstate:truncated", "threshold": 0.5, "left_val": -0.5, "right_val": 2.5}
        ],
        "harm_trees": [
            {"feature": "vstate:truncated", "threshold": 0.5, "left_val": 0.5, "right_val": -1.0}
        ],
        "temperature": 1.0,
        "cost_penalty_weight": 0.02,
        "harm_aversion_weight": 1.0,
    }
    gbdt_path = tmp_path / "gbdt.json"
    gbdt_raw = json.dumps(gbdt_payload).encode("utf-8")
    gbdt_path.write_bytes(gbdt_raw)
    gbdt_sha = hashlib.sha256(gbdt_raw).hexdigest()

    mlp_ctrl = load_continuation_controller(mlp_path, expected_sha256=mlp_sha)
    gbdt_ctrl = load_continuation_controller(gbdt_path, expected_sha256=gbdt_sha)
    assert isinstance(mlp_ctrl, MLPContinuationController)
    assert isinstance(gbdt_ctrl, GBDTContinuationController)

    actions = [
        CandidateContinuationAction(action="stop"),
        CandidateContinuationAction(
            action="handoff_worker",
            target_tier="large",
            target_max_tokens=2048,
            estimated_tokens=800,
            estimated_micro_usd=200,
        ),
    ]
    verified_state = ContinuationState(
        verifier_state="step_verified",
        task_family="coding",
        remaining_tokens=4096,
        remaining_micro_usd=5000,
        remaining_calls=1,
    )
    trunc_state = ContinuationState(
        verifier_state="truncated",
        task_family="coding",
        remaining_tokens=4096,
        remaining_micro_usd=5000,
        remaining_calls=1,
    )
    for ctrl in (mlp_ctrl, gbdt_ctrl):
        assert ctrl.recommend(verified_state, actions).action == "stop"
        rec = ctrl.recommend(trunc_state, actions)
        assert rec.action == "handoff_worker"
        assert rec.expected_signed_gain > 0.0

    with pytest.raises(ValueError, match="hash mismatch"):
        load_continuation_controller(mlp_path, expected_sha256="bad" * 21)

    with pytest.raises(ValueError, match="hash mismatch"):
        LinearLogisticContinuationController.from_json_file(gbdt_path, expected_sha256="deadbeef")


def test_compound_benchmark_helpers_and_study_artifacts_integrity():
    from computeflow.research.compound_benchmark import (
        connected_group_bootstrap_ci,
        holm_bonferroni,
        verify_archive_raw_observation,
    )

    vres = verify_archive_raw_observation("humaneval", "Write def solve(x):", "<think>loop...", 2048)
    assert vres.state == "truncated"

    stats = connected_group_bootstrap_ci(
        [("g1", 1), ("g2", 1), ("g3", 1), ("g4", 1)],
        [("g1", 0), ("g2", 0), ("g3", 1), ("g4", 1)],
        draws=200,
        seed=42,
    )
    assert stats["diff_pp"] == 50.0
    assert stats["helped"] == 2
    assert stats["harmed"] == 0
    assert stats["ci95_lower_pp"] >= 0.0
    assert holm_bonferroni([0.01, 0.04]) == [0.02, 0.04]

    report_path = Path(__file__).resolve().parents[1] / "experiments/models/multidomain-controllers-r2/multidomain_study_report.json"
    if not report_path.exists():
        return

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["final_holdout_accessed"] is False
    assert report["api_spend_usd"] == 0.0
    dag = report["regime_d_surgical_dag_and_6d_ledger"]
    assert dag["durable_ledger_violations"] == 0
    assert dag["siblings_preserved"] == dag["repaired_workflows"]

    for arm in (
        *report["regime_a_reasoning_continuation_dev"].values(),
        *report["regime_b_fast_to_specialist_dev"].values(),
        *report["regime_b_ablations_dev"].values(),
    ):
        assert arm["violations"] == 0

    expected_families = {"logistic": "linear_logistic", "mlp": "mlp", "gbdt": "gbdt"}
    for fam_key, meta in report["controller_artifacts"].items():
        artifact_path = report_path.parent / meta["file"]
        assert artifact_path.exists()
        ctrl = load_continuation_controller(artifact_path, expected_sha256=meta["sha256"])
        assert ctrl.controller_family == expected_families[fam_key]
        raw_sha = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
        assert raw_sha == meta["sha256"]


def test_multidomain_r3_revision_artifacts_budget_sweep_and_ieee_dag_integrity():
    report_path = (
        Path(__file__).resolve().parents[1]
        / "experiments/models/multidomain-controllers-r3/multidomain_study_report_r3.json"
    )
    if not report_path.exists():
        return

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["revision"] == "r3"
    assert report["final_holdout_accessed"] is False
    assert report["api_spend_usd"] == 0.0

    # Verify all 3 SHA-256-locked r3 controllers reload cleanly
    expected_families = {"logistic": "linear_logistic", "mlp": "mlp", "gbdt": "gbdt"}
    for fam_key, meta in report["controller_artifacts"].items():
        artifact_path = report_path.parent / meta["file"]
        assert artifact_path.exists()
        ctrl = load_continuation_controller(artifact_path, expected_sha256=meta["sha256"])
        assert ctrl.controller_family == expected_families[fam_key]
        assert hashlib.sha256(artifact_path.read_bytes()).hexdigest() == meta["sha256"]

    # Verify selective continuation (strictly < 100% escalation) & zero ledger violations
    b1 = report["regime_b1_smart_fast_cascade_dev"]
    for fam in ("logistic", "mlp", "gbdt"):
        arm = b1[f"compound_v3_{fam}"]
        assert arm["violations"] == 0
        assert 1.0 < arm["mean_calls"] < 1.95

    # Verify hard-budget sweep zero violations and positive advantage at cap_1000
    sweep = report["hard_budget_frontier_sweep_dev"]
    for cap_arms in sweep.values():
        for arm in cap_arms.values():
            assert arm["violations"] == 0
    assert sweep["cap_1000"]["openflow_v3_best"]["accuracy_pct"] > sweep["cap_1000"]["routellm_style_single_call"]["accuracy_pct"]

    # Verify true 5-fold GSM8K OOF zero harms
    oof = report["regime_c_gsm8k_80_cv_and_transfer"]["true_5fold_oof"]
    for fam in ("logistic", "mlp", "gbdt"):
        assert oof[fam]["harms"] == 0
        assert oof[fam]["rescues"] > 0

    # Verify IEEE multi-topology DAG & unknown-usage halts
    dag = report["regime_d_surgical_dag_ieee_suite"]
    assert dag["durable_ledger_violations"] == 0
    assert dag["unknown_usage_halts_enforced"] == dag["unknown_usage_faults_injected"] == 32
    assert dag["diamond_4node"]["sibling_preservation_rate_pct"] == 100.0
    assert dag["pipeline_6node"]["sibling_preservation_rate_pct"] == 100.0
    assert dag["diamond_4node"]["surgical_mean_tokens"] < dag["diamond_4node"]["recr_d_duplication_mean_tokens"]
    assert dag["pipeline_6node"]["surgical_mean_tokens"] < dag["pipeline_6node"]["recr_d_duplication_mean_tokens"]


def test_local_llm_endpoints_discovery_and_hybrid_v2_chat_routing(tmp_path, monkeypatch):
    import httpx
    from fastapi.testclient import TestClient

    from computeflow.api import app, get_experiments, get_service, get_store
    from computeflow.connections import validate_endpoint

    assert validate_endpoint("http://127.0.0.1:11434/v1/", kind="ollama") == "http://127.0.0.1:11434/v1"
    assert validate_endpoint("http://localhost:1234/v1", kind="lmstudio") == "http://localhost:1234/v1"
    for bad_url in (
        "http://127.0.0.1:8000/v1",
        "http://127.0.0.1:3000/v1",
        "http://evil.invalid:11434/v1",
        "https://127.0.0.1:11434/v1",
    ):
        with pytest.raises(ValueError):
            validate_endpoint(bad_url, kind="ollama")

    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'hybrid.db'}")
    monkeypatch.delenv("COMPUTEFLOW_API_KEY", raising=False)
    for factory in (get_experiments, get_service, get_store):
        factory.cache_clear()

    dispatched: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and str(request.url) == "http://127.0.0.1:11434/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3.5:0.8b"}]})
        if request.method == "GET" and str(request.url) == "http://127.0.0.1:1234/v1/models":
            raise httpx.ConnectError("closed", request=request)
        payload = json.loads(request.content)
        model_id = payload["model"]
        dispatched.append((str(request.url), model_id))
        if model_id == "qwen3.5:0.8b" and request.url.path == "/api/chat":
            # CF-163: plain-text Ollama turns use the native endpoint with a sized num_ctx.
            assert payload["options"]["num_ctx"] >= 4096
            return httpx.Response(
                200,
                json={
                    "model": "qwen3.5:0.8b",
                    "message": {
                        "role": "assistant",
                        "content": "def add_nums(a, b):\n    pass"
                        if len(dispatched) == 1
                        else "<think>still unclosed",
                    },
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 20,
                    "eval_count": 50,
                },
            )
        if model_id == "qwen3.5:0.8b":
            return httpx.Response(
                200,
                json={
                    "model": "qwen3.5:0.8b:latest",
                    "choices": [
                        {
                            "message": {
                                "content": "def add_nums(a, b):\n    pass"
                                if len(dispatched) == 1
                                else "<think>still unclosed"
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 50, "total_tokens": 70},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": model_id,
                "choices": [
                    {
                        "message": {
                            "content": "```python\ndef add_nums(a, b):\n    return a + b\n```"
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 40, "total_tokens": 70},
            },
        )

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "computeflow.live_provider.make_client", lambda: orig_async_client(transport=transport)
    )
    monkeypatch.setattr(
        "computeflow.live_provider.httpx.AsyncClient",
        lambda **kwargs: orig_async_client(**{**kwargs, "transport": transport}),
    )

    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            disc = client.get("/v1/local-llms/discover")
            assert disc.status_code == 200
            ollama_rt = next(r for r in disc.json()["runtimes"] if r["kind"] == "ollama")
            assert ollama_rt["status"] == "running"
            assert ollama_rt["models"][0]["provider_model_id"] == "qwen3.5:0.8b"

            # Connect free local Ollama ($0, blank api_key allowed) + cloud large API
            r_local = client.post(
                "/v1/providers",
                json={
                    "name": ollama_rt["name"],
                    "kind": "ollama",
                    "api_key": "",
                    "models": ollama_rt["models"],
                },
            )
            assert r_local.status_code == 201
            assert r_local.json()["local"] is True
            assert r_local.json()["credential_status"] == "not_required"

            r_cloud = client.post(
                "/v1/providers",
                json={
                    "name": "Cloud Strong",
                    "kind": "groq",
                    "api_key": "test-cloud-secret",
                    "models": [
                        {
                            "alias": "strong",
                            "provider_model_id": "llama-3.3-70b-versatile",
                            "tier": "large",
                            "context_limit": 32768,
                            "output_limit": 4096,
                            "input_micro_usd_per_1k": 590,
                            "output_micro_usd_per_1k": 790,
                            "price_source": "https://console.groq.com/docs/models",
                            "price_checked_on": "2026-11-23",
                            "token_parameter": "max_completion_tokens",
                        }
                    ],
                },
            )
            assert r_cloud.status_code == 201

            conv = client.post("/v1/conversations").json()
            turn = client.post(
                f"/v1/conversations/{conv['id']}/turns",
                json={
                    "turn_id": "turn-hybrid-1234",
                    "revision": 0,
                    "content": "Write Python def add_nums(a, b):",
                    "model": "computeflow/auto",
                    "max_tokens": 512,
                    "computeflow": {
                        "mode": "live",
                        "provider_scope": "cloud_and_local",
                        "policy": "compound-v2-gbdt",
                        "routing_priority": "cost",
                        "max_cost_usd": "0.05",
                        "max_model_calls": 2,
                        "max_latency_ms": 30000,
                    },
                },
            )
            assert turn.status_code == 200
            res = turn.json()["turns"][0]["result"]
            assert res["status"] == "completed"
            assert "def add_nums" in res["answer"]
            assert [m for _, m in dispatched] == ["qwen3.5:0.8b", "llama-3.3-70b-versatile"]
            assert res["violations"] == []
            assert res["budget"]["model_calls"] == 2
    finally:
        for factory in (get_experiments, get_service, get_store):
            factory.cache_clear()


def test_cf111_final_confirmatory_and_live_dag_receipts_integrity():
    root = Path(__file__).resolve().parents[1]
    proto_path = root / "docs/research-review/CF111_FINAL_CONFIRMATORY_PROTOCOL_2026-11-25.json"
    final_path = root / "experiments/models/multidomain-final-confirmatory-r4/final_confirmatory_report.json"
    dag_path = root / "experiments/models/live-dag-benchmark-r1/live_dag_report.json"

    proto = json.loads(proto_path.read_text(encoding="utf-8"))
    proto_sha = proto.pop("protocol_sha256")
    assert hashlib.sha256((json.dumps(proto, indent=2, sort_keys=True) + "\n").encode()).hexdigest() == proto_sha
    assert proto["final_holdout_accessed_at_freeze"] is False

    final_rep = json.loads(final_path.read_text(encoding="utf-8"))
    rep_sha = final_rep.pop("report_sha256")
    assert hashlib.sha256((json.dumps(final_rep, indent=2, sort_keys=True) + "\n").encode()).hexdigest() == rep_sha
    assert final_rep["protocol_sha256"] == proto_sha
    assert final_rep["final_holdout_accessed"] is True
    assert final_rep["retuned_after_final_unseal"] is False
    assert final_rep["splits_evaluated"]["final_panels"] == 318
    assert final_rep["splits_evaluated"]["final_observations"] == 6392
    for cap_data in final_rep["fair_predispatch_hard_budget_sweep_final"].values():
        for arm in cap_data.values():
            assert arm["admission_violations"] == 0

    dag_rep = json.loads(dag_path.read_text(encoding="utf-8"))
    dag_sha = dag_rep.pop("report_sha256")
    assert hashlib.sha256((json.dumps(dag_rep, indent=2, sort_keys=True) + "\n").encode()).hexdigest() == dag_sha
    assert dag_rep["n_tasks"] == 30
    assert dag_rep["api_spend_usd"] == 0.0
    assert dag_rep["durable_ledger_violations"] == 0
    assert dag_rep["unknown_usage_halts_enforced"] == dag_rep["unknown_usage_faults_injected"] == 6
    assert dag_rep["siblings_preserved"] == dag_rep["repaired_b_count"] == 30
    assert dag_rep["surgical_dag_correct"] == 30
    assert dag_rep["token_savings_vs_full_restart_pct"] > 30.0

    mix_path = root / "experiments/models/live-dag-benchmark-r2/live_dag_mixed_report.json"
    mix_rep = json.loads(mix_path.read_text(encoding="utf-8"))
    mix_sha = mix_rep.pop("report_sha256")
    assert hashlib.sha256((json.dumps(mix_rep, indent=2, sort_keys=True) + "\n").encode()).hexdigest() == mix_sha
    assert mix_rep["n_tasks"] == 30
    assert mix_rep["think_mode_all_nodes"] is False
    assert mix_rep["api_spend_usd"] == 0.0
    assert mix_rep["durable_ledger_violations"] == 0
    assert mix_rep["unknown_usage_halts_enforced"] == mix_rep["unknown_usage_faults_injected"] == 6
    assert 0 < mix_rep["repaired_b_count"] < 30
    assert mix_rep["siblings_preserved"] == mix_rep["repaired_b_count"]
    assert mix_rep["token_savings_vs_full_restart_pct"] > 10.0
    assert mix_rep["token_savings_vs_recr_d_pct"] > 5.0
    assert mix_rep["latency_savings_vs_recr_d_pct"] > 10.0



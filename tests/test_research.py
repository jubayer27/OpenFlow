"""Research protocol/estimator/inference/evidence checks; all observations are offline fixtures."""

import asyncio
import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from computeflow.contracts import ComputeBudget, ExecuteRequest, PolicyConfig, Usage
from computeflow.controller import execute
from computeflow.generation import GenerationSettings, current_settings, provider_settings
from computeflow.planner import estimate_tokens, profile
from computeflow.policies import checksum
from computeflow.provider import ProviderObservation
from computeflow.registry import MODELS
from computeflow.research.__main__ import init_demo
from computeflow.research.analysis import analyze, paired_comparison
from computeflow.research.contracts import ResearchProtocol, ResearchTask
from computeflow.research.data import external_score, file_hash, load_dataset
from computeflow.research.panel import merge
from computeflow.research.quality import cell_key, fit_quality, select_action
from computeflow.research.runner import (
    fit_study,
    load_protocol,
    reserve_authorization,
    run_study,
    verify_bundle,
    write_json,
)
from computeflow.storage import Store


def fitting_rows(n=30):
    rows = []
    for split in ("train", "calibration"):
        for index in range(n):
            for model in MODELS:
                for allowance in (128, 512):
                    correct = not (model.id == "mock-small" and allowance == 128 and index % 25 == 0)
                    rows.append({"task_id": f"{split}-{index}", "split": split,
                        "family": "extraction", "difficulty": 0.2, "model_id": model.id,
                        "allowance": allowance, "score": int(correct), "synthetic": True,
                        "signal": "json_valid" if correct else "json_invalid"})
    return rows


def test_collection_stop_signal_prevents_later_admissions_and_complete_panel_claim(tmp_path):
    init_demo(tmp_path / 'demo')
    receipt = asyncio.run(run_study(tmp_path / 'demo/protocol.json', tmp_path / 'halted',
                                   'collect', stop_requested=lambda: True))
    assert receipt['status'] == 'halted'
    assert receipt['items'] == receipt['provider_calls'] == 0
    journal = json.loads((tmp_path / 'halted/journal.json').read_text())
    assert journal['admissions'] == {}
    with pytest.raises(ValueError, match='Incomplete shards'):
        merge([tmp_path / 'halted'], tmp_path / 'must-not-report.json')
    assert not (tmp_path / 'must-not-report.json').exists()


def test_collection_halts_after_first_completed_item_without_admitting_remaining_grid(tmp_path, monkeypatch):
    from computeflow.research import runner
    init_demo(tmp_path / 'demo')
    original = runner.execute
    stop = False

    async def first_item(*args, **kwargs):
        nonlocal stop
        result = await original(*args, **kwargs)
        stop = True
        return result

    monkeypatch.setattr(runner, 'execute', first_item)
    receipt = asyncio.run(run_study(tmp_path / 'demo/protocol.json', tmp_path / 'halted',
                                   'collect', stop_requested=lambda: stop))
    assert receipt['status'] == 'halted' and receipt['items'] == 1
    journal = json.loads((tmp_path / 'halted/journal.json').read_text())
    assert len(journal['admissions']) == len(journal['rows']) == 1


def artifact(n=30, minimum=2):
    return fit_quality(fitting_rows(n), "a" * 64, list(MODELS), [128, 512], minimum, True)


def test_generation_settings_are_isolated_between_concurrent_tasks():
    async def one(value):
        with provider_settings(GenerationSettings(enable_thinking=value)):
            await asyncio.sleep(0)
            return current_settings().enable_thinking

    async def check():
        return await asyncio.gather(one(True), one(False))

    assert asyncio.run(check()) == [True, False]
    assert current_settings().enable_thinking is None


def test_research_error_stop_prevents_same_request_cascade(tmp_path, monkeypatch):
    store = Store(f"sqlite:///{tmp_path / 'runtime.db'}")
    calls = []

    async def failure(self, prompt, max_output_tokens, **kwargs):
        calls.append(max_output_tokens)
        return ProviderObservation(None, Usage(input_tokens=1, output_tokens=0),
                                   "error", "known_provider_failure")

    monkeypatch.setattr("computeflow.provider.MockProvider.generate", failure)
    with provider_settings(GenerationSettings(stop_on_provider_error=True)):
        result = asyncio.run(execute(ExecuteRequest(prompt="Hello", policy="cascade-v0",
            constraints=ComputeBudget(max_model_calls=3)), store))
    assert len(calls) == 1
    assert result.stop_reason == "study_stopped_after_provider_error"
    assert result.status == "provider_failed"


def test_declared_cascade_cap_applies_only_after_escalation(tmp_path, monkeypatch):
    store = Store(f"sqlite:///{tmp_path / 'runtime.db'}")
    config = PolicyConfig(name="Pinned cascade", routing_mode="cascade", adaptive_tokens=False,
                          escalation_output_allowance=512)
    store.add_policy("pinned-cascade", config.model_dump(), checksum(config))
    calls = []

    async def response(self, prompt, max_output_tokens, **kwargs):
        calls.append(max_output_tokens)
        return ProviderObservation("partial" if len(calls) == 1 else "42",
            Usage(input_tokens=1, output_tokens=1), "length" if len(calls) == 1 else "stop")

    monkeypatch.setattr("computeflow.provider.MockProvider.generate", response)
    result = asyncio.run(execute(ExecuteRequest(prompt="Hello", policy="pinned-cascade",
        model_pool=["mock-medium", "mock-large"], constraints=ComputeBudget(max_model_calls=2)),
        store, initial_output_allowance=128))
    assert calls == [128, 512]
    assert [p.model_id for p in result.plans] == ["mock-medium", "mock-large"]
    assert result.status == "completed"


def test_estimator_rejects_test_labels_split_overlap_and_repeat_inflation():
    rows = fitting_rows()
    for bad in ([{**rows[0], "split": "test"}] + rows[1:], rows + [rows[0]],
                rows + [{**rows[0], "split": "calibration", "model_id": "other"}]):
        with pytest.raises(ValueError):
            fit_quality(bad, "a" * 64, list(MODELS), [128, 512], 2, True)


def test_protocol_pins_baseline_output_allowances_to_declared_actions(tmp_path):
    init_demo(tmp_path / "demo")
    protocol = json.loads((tmp_path / "demo/protocol.json").read_text())
    protocol["system_output_allowances"] = {"static-router-v0": 512}
    validated = ResearchProtocol.model_validate(protocol)
    assert validated.system_output_allowances["static-router-v0"] == 512
    protocol["system_output_allowances"]["research-full"] = 512
    with pytest.raises(ValidationError, match="adaptively"):
        ResearchProtocol.model_validate(protocol)


def test_development_policy_grid_uses_pinned_overrides_and_cannot_claim_main_results(tmp_path):
    demo = tmp_path / "demo"
    init_demo(demo)
    path = demo / "protocol.json"
    original = json.loads(path.read_text())
    original["systems"] = ["research-full", "static-router-v0"]
    original["primary_comparator"] = "static-router-v0"
    original["study_phase"] = "development"
    original["system_output_allowances"] = {"static-router-v0": 512}
    original["system_policies"] = {"static-router-v0": PolicyConfig(
        name="Pinned offline control", routing_mode="always_large", adaptive_tokens=False).model_dump()}
    write_json(path, ResearchProtocol.model_validate(original).model_dump(mode="json"))
    asyncio.run(run_study(path, tmp_path / "collect", "collect"))
    fit_study(tmp_path / "collect", tmp_path / "quality.json")
    asyncio.run(run_study(path, tmp_path / "evaluate", "evaluate", quality_path=tmp_path / "quality.json"))
    rows = json.loads((tmp_path / "evaluate/observations.json").read_text())
    controls = [r for r in rows if r["system"] == "static-router-v0"]
    assert controls
    assert all(r["result"]["plans"][0]["model_id"] == "mock-large" for r in controls)
    assert all(r["result"]["plans"][0]["max_output_tokens"] == 512 for r in controls)
    with pytest.raises(ValueError, match="Development evaluation cannot support confirmatory"):
        analyze(tmp_path / "evaluate", tmp_path / "must-not-claim")
    assert not (tmp_path / "must-not-claim").exists()


def test_disjoint_calibration_changes_prediction_without_exporting_task_labels():
    rows = fitting_rows()
    for row in rows:
        row["score"] = int(row["split"] == "train")
    fitted = fit_quality(rows, "a" * 64, list(MODELS), [128, 512], 5, True)
    cell = fitted.action_cells[cell_key("extraction", 0.2, "mock-small", 128, "initial")]
    assert cell.train_probability > 0.9 and cell.probability < 0.1
    assert cell.supported and cell.calibration_tasks == 30
    assert "task_id" not in fitted.model_dump_json()
    assert "calibration-0" not in fitted.model_dump_json()
    insufficient = artifact(minimum=100).action_cells[cell_key("extraction", 0.2, "mock-small", 128, "initial")]
    assert not insufficient.supported and (insufficient.lower, insufficient.upper) == (0, 1)


def test_calibrated_planner_preserves_caps_and_fixed_token_ablation():
    fitted = artifact()
    policy = PolicyConfig(name="calibrated", routing_mode="calibrated", adaptive_tokens=False)
    chosen = select_action(fitted, profile("Extract JSON"), ComputeBudget(max_cost_usd="0.01"), MODELS, policy)
    assert chosen is not None and chosen.max_output_tokens == 128
    assert chosen.calibration_revision == fitted.sha256
    assert select_action(fitted, profile("Extract JSON"), ComputeBudget(max_cost_usd="0"), MODELS, policy) is None
    assert select_action(fitted, profile("Extract JSON"), ComputeBudget(max_model_calls=0), MODELS, policy) is None


def test_token_objective_is_distinct_from_zero_cash_and_can_change_allocation():
    rows = fitting_rows()
    for row in rows:
        row["score"] = int(row["allowance"] == 512)
    fitted = fit_quality(rows, "a" * 64, list(MODELS), [128, 512], 2, True)
    quality_only = PolicyConfig(name="quality only", quality_cost_weight_per_usd=0)
    token_aware = quality_only.model_copy(update={"quality_token_weight_per_1k": 10})
    budget = ComputeBudget(max_total_tokens=4096)
    larger = select_action(fitted, profile("Extract JSON"), budget, (MODELS[0],), quality_only)
    smaller = select_action(fitted, profile("Extract JSON"), budget, (MODELS[0],), token_aware)
    assert larger.max_output_tokens == 512 and smaller.max_output_tokens == 128
    assert smaller.selection_basis == "conditional_quality_lower_bound_minus_reserved_tokens"
    assert smaller.reserved_tokens <= budget.max_total_tokens


def test_calibrated_runtime_replans_and_reserves_every_action_without_hidden_labels(tmp_path, monkeypatch):
    fitted = artifact(n=100)
    store = Store(f"sqlite:///{tmp_path / 'runtime.db'}")
    policy = PolicyConfig(name="calibrated", routing_mode="calibrated",
                          quality_artifact_sha256=fitted.sha256, verification_mode="selective",
                          quality_cost_weight_per_usd=800, quality_target=0.99)
    store.add_policy("research-test", policy.model_dump(), checksum(policy))
    attempts = []

    async def generate(self, prompt, max_output_tokens, **kwargs):
        attempts.append(max_output_tokens)
        request_id = store.list_requests()[0]["request_id"]
        reservations = [e for e in store.events(request_id) if e["event_type"] == "reserved"]
        assert len(reservations) == len(attempts)
        answer = "invalid JSON" if len(attempts) == 1 else '{"answer":"public value"}'
        return ProviderObservation(answer, Usage(input_tokens=estimate_tokens(prompt),
                                   output_tokens=estimate_tokens(answer)), "stop")

    monkeypatch.setattr("computeflow.provider.MockProvider.generate", generate)
    result = asyncio.run(execute(ExecuteRequest(prompt="Extract JSON", policy="research-test", expected_format="json",
        constraints=ComputeBudget(max_cost_usd="0.01", max_model_calls=3, max_verification_calls=3)),
        store, quality_artifact=fitted))
    assert attempts == [128, 512]
    assert result.status == "completed" and result.budget["model_calls"] == 2
    assert result.budget["verification_calls"] == 2
    assert all(e.correctness == "not_evaluated" for e in result.evaluations)
    assert result.evaluations[-1].calibration_revision == fitted.sha256
    assert not result.violations


def test_artifact_mismatch_fails_before_dispatch(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'runtime.db'}")
    policy = PolicyConfig(name="calibrated", routing_mode="calibrated", quality_artifact_sha256="f" * 64)
    store.add_policy("research-test", policy.model_dump(), checksum(policy))
    with pytest.raises(ValueError, match="exact frozen"):
        asyncio.run(execute(ExecuteRequest(prompt="Extract JSON", policy="research-test"),
                            store, quality_artifact=artifact()))
    assert not store.list_requests()


def test_independent_evaluators_require_numeric_final_and_exact_json_types():
    task = ResearchTask(id="math", split="test", family="math", expected_format="text", prompt="Calculate")
    assert external_score(task, "reasoning\n#### -12.5", {"math": "-12.50"}) == 1
    assert external_score(task, "the answer might be -12.5", {"math": "-12.5"}) == 0
    task = ResearchTask(id="extract", split="test", family="extraction", expected_format="json", prompt="Extract")
    assert external_score(task, '{"x": true}', {"extract": {"x": 1}}) == 0
    assert external_score(task, '{"x": 1}', {"extract": {"x": 1}}) == 1


def test_manifest_blocks_duplicate_prompts_and_label_tampering(tmp_path):
    init_demo(tmp_path / "demo")
    directory = tmp_path / "demo"
    load_dataset(directory / "dataset.json")
    tasks = json.loads((directory / "public.json").read_text())
    tasks[-1]["prompt"] = tasks[0]["prompt"].upper()
    write_json(directory / "public.json", tasks)
    manifest = json.loads((directory / "dataset.json").read_text())
    manifest["public_sha256"] = file_hash(directory / "public.json")
    write_json(directory / "dataset.json", manifest)
    with pytest.raises(ValueError, match="Duplicate prompts"):
        load_dataset(directory / "dataset.json")
    (directory / "labels.private.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        load_dataset(directory / "dataset.json")


def test_authorization_is_shared_durable_idempotent_and_cannot_reset(tmp_path):
    path = tmp_path / "authorization.json"
    value = {"authorizer": "unit-test operator", "approved_on": "2026-10-06",
             "scope": "offline test only; not actual paid authorization", "max_cost_usd": "0.02"}
    write_json(path, value)
    reserve_authorization(path, "collection", Decimal("0.01"))
    reserve_authorization(path, "collection", Decimal("0.01"))
    reserve_authorization(path, "evaluation", Decimal("0.01"))
    with pytest.raises(ValueError, match="exhausted"):
        reserve_authorization(path, "new-study", Decimal("0.01"))
    value["max_cost_usd"] = "100"
    write_json(path, value)
    with pytest.raises(ValueError, match="cannot be reset"):
        reserve_authorization(path, "new-study", Decimal("0.01"))


def test_real_protocol_cannot_freeze_without_research_gates(tmp_path):
    init_demo(tmp_path / "demo")
    protocol = load_protocol(tmp_path / "demo/protocol.json").model_dump(mode="json")
    protocol["execution_mode"] = "live"
    protocol["model_snapshot"] = [{**m, "synthetic": False} for m in protocol["model_snapshot"]]
    with pytest.raises(ValidationError, match="authorization"):
        from computeflow.research.contracts import ResearchProtocol
        ResearchProtocol.model_validate(protocol)
    protocol.update(development_spend_authorized=True, authorization_record="approved.json")
    for arm in protocol["budgets"]:
        arm["constraints"]["accounting_mode"] = "best_effort"
    with pytest.raises(ValidationError, match="freeze"):
        ResearchProtocol.model_validate(protocol)


def test_paired_bootstrap_clusters_repeats_and_preserves_unknown_cost():
    rows = [{"task_id": f"task-{index}", "system": system, "repeat": repeat,
             "budget_id": "low", "score": score,
             "result": {"cost_micro_usd": cost,
                        "usage": {"known": True, "input_tokens": 4 if system == "full" else 5,
                                  "output_tokens": 6 if system == "full" else 15}}}
            for index in range(3) for repeat in range(2)
            for system, score, cost in (("full", 1, 10), ("base", 0, 20))]
    comparison = paired_comparison(rows, "full", "base", "low", 200, 42)
    assert comparison["paired_tasks"] == 3
    assert comparison["quality"]["ci"] == [1.0, 1.0]
    assert comparison["cost_usd"]["delta"] == pytest.approx(-0.00001)
    assert comparison["provider_tokens"]["delta"] == -10
    rows[0]["result"]["cost_micro_usd"] = None
    rows[0]["result"]["usage"] = None
    unknown = paired_comparison(rows, "full", "base", "low", 200, 42)
    assert unknown["unknown_cost_tasks"] == 1 and unknown["cost_usd"]["delta"] is None
    assert unknown["unknown_token_tasks"] == 1 and unknown["provider_tokens"]["delta"] is None


def test_end_to_end_research_bundle_resume_and_synthetic_claim_guard(tmp_path, monkeypatch):
    async def fast_generate(self, prompt, max_output_tokens, **kwargs):
        answer = '{"name":"ComputeFlow","category":"router"}'
        return ProviderObservation(answer, Usage(input_tokens=estimate_tokens(prompt),
                                   output_tokens=estimate_tokens(answer)), "stop")

    monkeypatch.setattr("computeflow.provider.MockProvider.generate", fast_generate)
    init_demo(tmp_path / "demo")
    protocol = tmp_path / "demo/protocol.json"
    collected = asyncio.run(run_study(protocol, tmp_path / "collect", "collect"))
    assert collected["status"] == "completed" and collected["items"] == 42
    fit_study(tmp_path / "collect", tmp_path / "quality.json")
    evaluated = asyncio.run(run_study(protocol, tmp_path / "evaluate", "evaluate",
                                     quality_path=tmp_path / "quality.json"))
    assert evaluated["status"] == "completed" and evaluated["items"] == 78
    repeated = asyncio.run(run_study(protocol, tmp_path / "evaluate", "evaluate",
                                    quality_path=tmp_path / "quality.json"))
    assert repeated["items"] == evaluated["items"]
    report = analyze(tmp_path / "evaluate", tmp_path / "report")
    assert report["synthetic"] and not report["primary_evaluation_complete"]
    assert all(c["status"] == "inconclusive" for c in report["claims"])
    assert all(any("Synthetic" in b for b in c["barriers"]) for c in report["claims"])
    assert analyze(tmp_path / "evaluate", tmp_path / "report2") == report
    assert (tmp_path / "report/PAPER_TABLES.md").read_text().startswith("# Paper comparison")
    assert "SYNTHETIC DEMONSTRATION" in (tmp_path / "report/PAPER_TABLES.md").read_text()
    assert "quality_ci_low" in (tmp_path / "report/comparisons.csv").read_text()
    with pytest.raises(ValueError, match="Fit requires"):
        fit_study(tmp_path / "evaluate", tmp_path / "leaked.json")
    (tmp_path / "evaluate/observations.json").write_text("[]")
    with pytest.raises(ValueError, match="checksum"):
        verify_bundle(tmp_path / "evaluate")


def test_collection_rejects_shrunken_token_action_before_dispatch(tmp_path):
    from computeflow.research.runner import preview
    init_demo(tmp_path / "demo")
    protocol = load_protocol(tmp_path / "demo/protocol.json")
    _, tasks, _ = load_dataset(tmp_path / "demo/dataset.json")
    protocol.output_allowances = [32768]
    with pytest.raises(ValueError, match="exact model/token"):
        preview(protocol, tasks, "collect")

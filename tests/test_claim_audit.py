"""Offline branch fixtures, never real-provider observations or research evidence.

Mock protocol loading/bundle verification isolates analysis logic. These checks
do not validate provenance, licenses, power, or published-method reproduction.
"""

import json
from types import SimpleNamespace

import pytest

from computeflow.research.analysis import analyze, calibration_metrics, paired_comparison, quantile
from computeflow.research.data import digest


def branch_fixture(tmp_path, monkeypatch, *, quality="equal", cost="lower"):
    protocol = SimpleNamespace(
        systems=["research-full", "model-only-v0"],
        budgets=[SimpleNamespace(id="low")], repeats=1, bootstrap_samples=500,
        seed=42, primary_comparator="model-only-v0", frozen=True,
        quality_equivalence_margin=0.05, power_decision="UNIT FIXTURE ONLY",
        closest_method_review_complete=True, baseline_adaptations={"fixture": "unit"},
        official_model_snapshots_verified=True, minimum_test_tasks=4,
        execution_mode="live", model_snapshot=[SimpleNamespace(synthetic=False)],
        model_dump=lambda **kwargs: {},
    )
    monkeypatch.setattr("computeflow.research.analysis.verify_bundle", lambda path: None)
    monkeypatch.setattr("computeflow.research.analysis.load_protocol", lambda path: protocol)
    directory = tmp_path / "unit-fixture"
    directory.mkdir()
    task_ids = [f"fixture-{n}" for n in range(4)]
    manifest = {
        "stage": "evaluate", "protocol_sha256": digest({}),
        "expected_task_ids": task_ids, "expected_items": 8,
        "synthetic": False, "status": "completed",
        "dataset_sha256": "UNIT_FIXTURE", "quality_sha256": "UNIT_FIXTURE",
        "source_sha256": digest({"fixture.py": "UNIT_FIXTURE_ONLY"}),
    }
    rows = []
    for index, task_id in enumerate(task_ids):
        for system in protocol.systems:
            full = system == "research-full"
            score = (0 if full else 1) if quality == "worse" else 1
            if quality == "uncertain":
                score = int((index < 2) == full)
            usd = (100 if cost == "lower" else 300) if full else 200
            rows.append({
                "task_id": task_id, "system": system, "repeat": 0,
                "budget_id": "low", "split": "test", "family": "math",
                "synthetic": False, "score": score, "controller_ms": 1,
                "result": {
                    "cost_micro_usd": usd, "cost_basis": "user_price_estimate",
                    "usage": {"known": True,
                              "input_tokens": (50 if cost == "lower" else 150) if full else 100,
                              "output_tokens": 50, "reasoning_tokens": 0},
                    "elapsed_ms": 10, "status": "completed", "violations": [],
                    "budget": {"model_calls": 1, "verification_calls": 0},
                    "plans": [{"estimate_status": "held_out_cell_calibration",
                               "calibration_revision": "UNIT_FIXTURE"}],
                    "evaluations": [],
                },
            })
    (directory / "provenance.json").write_text(json.dumps({
        "source_files": {"fixture.py": "UNIT_FIXTURE_ONLY"},
        "source_sha256": manifest["source_sha256"],
    }))
    return directory, protocol, manifest, rows


def evaluate_fixture(directory, manifest, rows):
    (directory / "manifest.json").write_text(json.dumps(manifest))
    (directory / "observations.json").write_text(json.dumps(rows))
    return analyze(directory, directory / "unit-report")


@pytest.mark.parametrize("quality,cost,status", [
    ("equal", "lower", "supported"),
    ("worse", "lower", "unsupported"),
    ("equal", "higher", "unsupported"),
    ("uncertain", "lower", "inconclusive"),
])
def test_claim_outcome_branches_are_unit_fixtures(tmp_path, monkeypatch, quality, cost, status):
    directory, _, manifest, rows = branch_fixture(
        tmp_path, monkeypatch, quality=quality, cost=cost)
    report = evaluate_fixture(directory, manifest, rows)
    claim = report["claims"][0]
    assert claim["status"] == status
    assert claim["comparison"]["confidence_level"] == pytest.approx(0.95)
    assert claim["comparison"]["cost_usd"]["delta"] == pytest.approx(
        -0.0001 if cost == "lower" else 0.0001)


@pytest.mark.parametrize("gate", [
    "synthetic", "incomplete", "unfrozen", "margin", "power", "methods",
    "adaptations", "snapshots", "unknown", "violations", "plans",
    "calibration", "sample_size",
])
def test_each_evidence_barrier_blocks_support(tmp_path, monkeypatch, gate):
    directory, protocol, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    if gate == "synthetic":
        manifest["synthetic"] = True
    elif gate == "incomplete":
        rows.pop()
    elif gate == "unknown":
        rows[0]["result"]["usage"] = None
    elif gate == "violations":
        rows[0]["result"]["violations"] = ["UNIT_VIOLATION"]
    elif gate == "plans":
        rows[0]["result"]["plans"] = []
    elif gate == "calibration":
        rows[0]["result"]["plans"][0]["estimate_status"] = "insufficient_calibration"
    else:
        field, value = {
            "unfrozen": ("frozen", False), "margin": ("quality_equivalence_margin", None),
            "power": ("power_decision", None), "methods": ("closest_method_review_complete", False),
            "adaptations": ("baseline_adaptations", {}),
            "snapshots": ("official_model_snapshots_verified", False),
            "sample_size": ("minimum_test_tasks", 5),
        }[gate]
        setattr(protocol, field, value)
    report = evaluate_fixture(directory, manifest, rows)
    assert report["claims"][0]["status"] == "inconclusive"
    assert report["claims"][0]["barriers"]
    assert not report["primary_evaluation_complete"]


@pytest.mark.parametrize("case", ["duplicate", "out_of_protocol"])
def test_invalid_grid_rejected(tmp_path, monkeypatch, case):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    if case == "duplicate":
        rows.append(rows[0])
    else:
        rows[0]["task_id"] = "not-scheduled"
    with pytest.raises(ValueError, match="Duplicate or out-of-protocol"):
        evaluate_fixture(directory, manifest, rows)


@pytest.mark.parametrize("field,value", [
    ("score", True), ("score", 0.5), ("score", -1), ("score", 2),
    ("repeat", True), ("repeat", -1), ("synthetic", "false"),
    ("controller_ms", float("nan")), ("controller_ms", 11),
    ("cost_micro_usd", -1), ("cost_micro_usd", 0.5),
    ("elapsed_ms", float("inf")), ("elapsed_ms", -1),
    ("status", "executing"), ("model_calls", True), ("model_calls", -1),
    ("quality_hat", float("nan")), ("quality_hat", 1.01),
])
def test_malformed_inputs_rejected_before_calculation(tmp_path, monkeypatch, field, value):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    row = rows[0]
    if field in {"score", "repeat", "synthetic", "controller_ms"}:
        row[field] = value
    elif field == "model_calls":
        row["result"]["budget"][field] = value
    elif field == "quality_hat":
        row["result"]["plans"][0][field] = value
    else:
        row["result"][field] = value
    with pytest.raises(ValueError):
        evaluate_fixture(directory, manifest, rows)


@pytest.mark.parametrize("indicator", ["row", "result", "mode", "model", "prices"])
def test_synthetic_indicators_cannot_be_hidden_by_manifest(tmp_path, monkeypatch, indicator):
    directory, protocol, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    if indicator == "row":
        rows[0]["synthetic"] = True
    elif indicator == "result":
        rows[0]["result"]["synthetic"] = True
    elif indicator == "mode":
        protocol.execution_mode = "mock"
    elif indicator == "model":
        protocol.model_snapshot[0].synthetic = True
    else:
        rows[0]["result"]["cost_basis"] = "synthetic_prices"
    report = evaluate_fixture(directory, manifest, rows)
    assert report["synthetic"]
    assert report["claims"][0]["status"] == "inconclusive"


@pytest.mark.parametrize("case", ["heuristic", "revision", "overhead", "pending", "cost_basis", "provenance"])
def test_additional_claim_gates(tmp_path, monkeypatch, case):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    if case == "heuristic":
        rows[0]["result"]["plans"][0]["estimate_status"] = "heuristic_uncalibrated"
    elif case == "revision":
        rows[0]["result"]["plans"][0]["calibration_revision"] = "other"
    elif case == "overhead":
        del rows[0]["controller_ms"]
    elif case == "pending":
        manifest["unresolved_admissions"] = ["pending-fixture"]
    elif case == "cost_basis":
        rows[0]["result"]["cost_basis"] = "unknown"
    else:
        (directory / "provenance.json").unlink()
    report = evaluate_fixture(directory, manifest, rows)
    assert report["claims"][0]["status"] == "inconclusive"
    if case == "overhead":
        assert report["table"][0]["mean_controller_ms"] is None


def test_incomplete_denominators_are_unavailable(tmp_path, monkeypatch):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    rows.pop()
    report = evaluate_fixture(directory, manifest, rows)
    assert not report["grid_complete"]
    incomplete = next(r for r in report["table"] if not r["complete"])
    assert incomplete["scheduled_rows"] == 4 and incomplete["rows"] == 3
    assert incomplete["task_success"] is None and incomplete["coverage"] is None
    assert incomplete["mean_cost_usd"] is None
    assert incomplete["observed_task_success"] == 1


def test_failure_score_and_task_identity_rejected(tmp_path, monkeypatch):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    rows[0]["result"]["status"] = "failed"
    with pytest.raises(ValueError, match="score zero"):
        evaluate_fixture(directory, manifest, rows)
    rows[0]["result"]["status"] = "completed"
    rows[0]["prompt_sha256"] = "changed"
    with pytest.raises(ValueError, match="task identity"):
        evaluate_fixture(directory, manifest, rows)


def test_zero_cost_difference_and_margin_boundary(tmp_path, monkeypatch):
    directory, protocol, manifest, rows = branch_fixture(tmp_path, monkeypatch, quality="worse")
    protocol.quality_equivalence_margin = 1
    report = evaluate_fixture(directory, manifest, rows)
    assert report["claims"][0]["status"] == "supported"  # exact lower bound = -margin
    for row in rows:
        row["result"]["usage"]["input_tokens"] = 100
    report = analyze_again(directory, manifest, rows, "zero-cost")
    assert report["claims"][0]["status"] == "unsupported"
    assert report["claims"][0]["comparison"]["provider_tokens"]["ci"] == [0, 0]
    assert "NA" in (directory / "zero-cost" / "PAPER_TABLES.md").read_text()


def analyze_again(directory, manifest, rows, name):
    (directory / "manifest.json").write_text(json.dumps(manifest))
    (directory / "observations.json").write_text(json.dumps(rows))
    return analyze(directory, directory / name)


def test_cluster_pairing_and_order_invariance(tmp_path, monkeypatch):
    _, _, _, rows = branch_fixture(tmp_path, monkeypatch, quality="uncertain")
    result = paired_comparison(rows, "research-full", "model-only-v0", "low", 500, 42)
    assert result == paired_comparison(list(reversed(rows)), "research-full", "model-only-v0", "low", 500, 42)
    repeated = [dict(r, repeat=1) for r in rows]
    repeated[0]["score"] = 1 - repeated[0]["score"]
    cluster = paired_comparison(rows + repeated, "research-full", "model-only-v0", "low", 500, 42)
    assert cluster["paired_tasks"] == 4
    assert cluster["quality"]["delta"] == pytest.approx(-0.125)
    missing = paired_comparison(rows + repeated[:-1], "research-full", "model-only-v0", "low", 500, 42)
    assert missing["unpaired_tasks"] == 1 and missing["paired_tasks"] == 3
    one = paired_comparison(rows[:2], "research-full", "model-only-v0", "low", 500, 42)
    assert one["quality"]["ci"] is None


def test_hand_calculated_calibration_and_quantiles():
    rows = [{"score": y, "result": {"evaluations": [{"quality_hat": p}]}}
            for p, y in [(0, 0), (0.5, 1), (1, 1), (0.5, 0)]]
    result = calibration_metrics(rows)
    assert result["brier"] == pytest.approx(0.125)
    assert result["ece"] == 0
    assert result["bins"][-1]["bin"] == 9
    assert quantile([10, 20, 30, 40], 0.95) == pytest.approx(38.5)
    assert quantile([], 0.95) is None


def test_export_arithmetic_unknown_cost_and_overwrite_guard(tmp_path, monkeypatch):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    report = evaluate_fixture(directory, manifest, rows)
    assert report["table"][0]["known_cost_usd"] == pytest.approx(0.0004)
    assert report["table"][0]["mean_cost_usd"] == pytest.approx(0.0001)
    import csv
    with (directory / "unit-report" / "comparisons.csv").open() as stream:
        assert float(next(csv.DictReader(stream))["provider_token_delta"]) == -50
    with pytest.raises(ValueError, match="destination"):
        evaluate_fixture(directory, manifest, rows)
    rows[0]["result"]["usage"] = None
    unknown = analyze_again(directory, manifest, rows, "unknown")
    assert unknown["comparisons"][0]["provider_tokens"] == {"delta": None, "ci": None}


def test_provenance_content_must_match_identity(tmp_path, monkeypatch):
    directory, _, manifest, rows = branch_fixture(tmp_path, monkeypatch)
    manifest["source_sha256"] = "changed"
    with pytest.raises(ValueError, match="provenance identity"):
        evaluate_fixture(directory, manifest, rows)

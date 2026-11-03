"""Regression checks for feasible-action ordering and calibrated planning overhead."""

from itertools import permutations

import pytest

from computeflow.contracts import ComputeBudget, ModelDescriptor, PolicyConfig, TaskProfile
from computeflow.planner import estimate_cost, plan
from computeflow.research.quality import Cell, QualityArtifact, cell_key, select_action


def model(id, *, tier="small", context=1000, rate=1000):
    return ModelDescriptor(
        id=id, provider="mock", tier=tier, context_limit=context, output_limit=1000,
        input_micro_usd_per_1k=0, output_micro_usd_per_1k=rate,
        price_snapshot_id="synthetic-regression",
    )


TASK = TaskProfile(family="general", difficulty=0.1, context_tokens=10,
                   output_token_estimate=100)


@pytest.mark.parametrize("priority", ["cost", "speed"])
def test_ranks_actual_context_bounded_cost_independent_of_catalog_order(priority):
    # Full-request costs are 100 vs 200, but feasible reservations are 100 vs 20.
    models = (model("full"), model("bounded", context=20, rate=2000))
    for pool in permutations(models):
        selected = plan(TASK, ComputeBudget(), pool, routing_priority=priority)
        assert selected.model_id == "bounded"
        assert selected.max_output_tokens == 10
        assert selected.reserved_micro_usd == 20
        assert selected.reserved_tokens == 20


def test_token_cap_changes_cost_order_and_cold_speed_ignores_tier():
    small = model("small", rate=1000)
    large = model("large", tier="large", rate=2000).model_copy(update={
        "input_micro_usd_per_1k": 100, "output_micro_usd_per_1k": 0,
    })
    for priority in ("cost", "speed"):
        selected = plan(TASK, ComputeBudget(max_total_tokens=11), (small, large),
                        routing_priority=priority)
        # Equal actual costs resolve by tier, although full-output costs differ.
        assert selected.model_id == "small"
        selected = plan(TASK, ComputeBudget(), (small, large), routing_priority=priority)
        assert selected.model_id == "large"
        assert selected.reserved_micro_usd == 1


def test_feasible_ranking_preserves_caps_and_reports_all_rejections():
    models = (model("expensive", rate=100000), model("fits"),
              model("no-context", context=10), model("disabled").model_copy(
                  update={"enabled": False}))
    budget = ComputeBudget(max_cost_usd="0.0001", max_total_tokens=110)
    selected = plan(TASK, budget, models, routing_priority="cost")
    assert selected.model_id == "fits"
    assert selected.reserved_micro_usd == estimate_cost(models[1], 10, 100)
    assert selected.rejected_alternatives == [
        {"model_id": "expensive", "reason": "cost_cap"},
        {"model_id": "no-context", "reason": "context_limit"},
    ]
    assert plan(TASK, ComputeBudget(max_model_calls=0), models) is None


def test_quality_artifact_hashed_once_for_winner(monkeypatch):
    models = (model("a"), model("b"))
    cell = Cell(train_tasks=20, calibration_tasks=20, train_probability=0.8,
                probability=0.8, lower=0.6, upper=0.9, supported=True)
    artifact = QualityArtifact(
        synthetic=True, dataset_sha256="synthetic", model_snapshot_sha256="synthetic",
        source_rows_sha256="synthetic", minimum_cell_tasks=10, output_allowances=[20, 40],
        action_cells={cell_key(TASK.family, TASK.difficulty, m.id, allowance, "initial"): cell
                      for m in models for allowance in (20, 40)}, response_cells={},
    )
    original = QualityArtifact.sha256.fget
    hashes = []

    def counted(self):
        hashes.append(1)
        return original(self)

    monkeypatch.setattr(QualityArtifact, "sha256", property(counted))
    selected = select_action(artifact, TASK, ComputeBudget(), models, PolicyConfig(name="test"))
    assert selected.model_id == "b"
    assert selected.max_output_tokens == 20
    assert selected.quality_hat == 0.8
    assert selected.calibration_revision == original(artifact)
    assert len(hashes) == 1  # Four eligible actions, one full-artifact serialization.
    hashes.clear()
    assert select_action(artifact, TASK, ComputeBudget(max_model_calls=0), models,
                         PolicyConfig(name="test")) is None
    assert not hashes

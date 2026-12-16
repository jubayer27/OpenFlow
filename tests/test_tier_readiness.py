import math

import pytest

from computeflow.research.tier_readiness import (
    balanced_training_weights,
    class_diagnostics,
    readiness,
    wilson_lower,
)
from computeflow.tier_router import FrozenTierRouter


def test_balancing_gives_equal_class_mass_without_using_validation():
    targets = [0, 0, 0, 0, 1, 2, 3]
    weights = balanced_training_weights(targets, ["a", "a", "b", "c", "d", "e", "f"], [0, 1, 2, 3])
    mass = [sum(w for w, c in zip(weights, targets) if c == value) for value in range(4)]
    assert max(mass) - min(mass) < 1e-10
    assert sum(weights) == pytest.approx(len(weights))
    with pytest.raises(ValueError, match="Missing TRAIN"):
        balanced_training_weights([0, 0], ["a", "b"], [0, 1, 2, 3])


def test_cluster_support_is_not_inflated_by_correlated_rows():
    y = [0] * 100 + [1, 2, 3]
    groups = ["same-task"] * 100 + ["b", "c", "d"]
    diagnostic = class_diagnostics(y, y, groups, [0, 1, 2, 3])
    assert diagnostic["0"]["true_rows"] == 100
    assert diagnostic["0"]["predicted_groups"] == 1
    assert diagnostic["0"]["simultaneous_group_precision_lower"] < 0.5
    assert not readiness(diagnostic, 1, artifact_and_budget_tests_passed=True)["deployment_ready"]


def test_one_wrong_step_makes_cluster_unsuccessful():
    result = class_diagnostics([0, 1, 2, 3], [0, 0, 2, 3], ["a", "a", "b", "c"], [0, 1, 2, 3])
    assert result["0"]["all_correct_predicted_groups"] == 0
    assert result["1"]["predicted_rows"] == 0 and result["1"]["recall"] == 0


def test_missing_independent_worker_and_final_evidence_cannot_pass_gate():
    diagnostic = class_diagnostics(
        [c for c in range(4) for _ in range(100)],
        [c for c in range(4) for _ in range(100)],
        list(range(400)),
        [0, 1, 2, 3],
    )
    report = readiness(diagnostic, 1, artifact_and_budget_tests_passed=True)
    assert not report["deployment_ready"]
    assert report["reasons"] == [
        "independent_final_evaluation_not_performed",
        "current_worker_identity_cap_quality_transfer_unvalidated",
        "registry_and_workspace_accounting_acceptance_incomplete",
    ]
    assert 0 <= wilson_lower(0, 2, 2.24) < 1
    assert math.isfinite(wilson_lower(0, 0, 2.24))


def test_live_mode_rejected_before_artifact_or_numeric_loading():
    router = object.__new__(FrozenTierRouter)
    with pytest.raises(ValueError, match="Live tier routing blocked"):
        router.predict({"messages": []}, None, mode="live")

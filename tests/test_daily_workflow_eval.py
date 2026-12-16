import pytest

from computeflow.research.daily_workflow_eval import (
    ARMS,
    WorkflowOutcome,
    WorkflowPair,
    evaluate_daily_workflows,
)


def outcome(accepted, cost):
    return WorkflowOutcome(accepted=accepted, billed_micro_usd=cost, elapsed_ms=100)


def test_failed_calls_are_charged_and_pairing_is_preserved():
    accepted = WorkflowPair(
        task_id="a",
        group_id="a",
        outcomes={
            "fixed_strong": outcome(True, 5),
            "low_cost_fallback": outcome(True, 4),
            "openflow": outcome(True, 2),
        },
    )
    failed = WorkflowPair(
        task_id="b",
        group_id="b",
        outcomes={arm: outcome(False, 3) for arm in ARMS},
    )
    report = evaluate_daily_workflows([accepted, failed])
    assert report["arms"]["openflow"]["micro_usd_per_acceptable_completion"] == 5
    assert (
        report["openflow_minus_baseline"]["low_cost_fallback"][
            "cost_per_completion_delta_micro_usd"
        ]
        == -2
    )
    assert report["openflow_minus_baseline"]["fixed_strong"]["acceptance_rate_delta_95_ci"] == [
        0,
        0,
    ]


def test_unknown_charge_and_no_completions_leave_cost_undefined():
    paired = WorkflowPair(
        task_id="a",
        group_id="a",
        outcomes={
            "fixed_strong": outcome(True, 10),
            "low_cost_fallback": outcome(False, 0),
            "openflow": outcome(True, None),
        },
    )
    report = evaluate_daily_workflows([paired])
    arms = report["arms"]
    assert arms["openflow"]["total_billed_micro_usd"] is None
    assert arms["openflow"]["unknown_cost_count"] == 1
    assert arms["low_cost_fallback"]["total_billed_micro_usd"] == 0
    assert arms["low_cost_fallback"]["micro_usd_per_acceptable_completion"] is None
    assert (
        report["openflow_minus_baseline"]["fixed_strong"]["cost_per_completion_delta_micro_usd"]
        is None
    )


def test_missing_arm_or_duplicate_task_rejected():
    paired = WorkflowPair(
        task_id="a", group_id="a", outcomes={arm: outcome(True, 1) for arm in ARMS}
    )
    with pytest.raises(ValueError, match="unique"):
        evaluate_daily_workflows([paired, paired])
    incomplete = paired.model_copy(update={"outcomes": {"openflow": outcome(True, 1)}})
    with pytest.raises(ValueError, match="all three"):
        evaluate_daily_workflows([incomplete])

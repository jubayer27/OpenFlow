"""Reservation/accounting and accuracy regressions for the notebook lab."""

from pathlib import Path

import pytest

from computeflow.contracts import ComputeBudget, ModelDescriptor
from computeflow.ledger import BudgetLedger
from computeflow.research.notebook_lab import (
    metric_rows,
    parse_choice,
    reserved_decision,
    summarize_decisions,
)


@pytest.fixture
def descriptor():
    return ModelDescriptor(
        id="local-unit-model",
        provider="local",
        tier="local",
        context_limit=1024,
        output_limit=32,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="unit-no-api-charge",
        synthetic=False,
    )


def test_reservation_exists_before_local_generation(descriptor):
    ledger = BudgetLedger(ComputeBudget(max_model_calls=1, max_total_tokens=100, max_cost_usd=0))
    candidate = {
        "model_id": "historical-a",
        "generation_settings": None,
        "action_scope": "historical_model_only",
    }

    def generate():
        snapshot = ledger.snapshot()
        assert snapshot.model_calls == 1
        assert snapshot.reserved_tokens == 30
        return (
            '{"model_id":"historical-a","generation_settings":null,"action_scope":"historical_model_only"}',
            12,
        )

    row = reserved_decision(
        [{"role": "user", "content": "public prompt"}],
        [candidate],
        ledger=ledger,
        descriptor=descriptor,
        input_tokens=10,
        max_new_tokens=20,
        generate=generate,
        action_id="first",
    )
    assert row["choice"] == candidate
    assert ledger.snapshot().consumed_tokens == 22
    assert ledger.snapshot().violations == []
    blocked = reserved_decision(
        [],
        [candidate],
        ledger=ledger,
        descriptor=descriptor,
        input_tokens=10,
        max_new_tokens=20,
        generate=lambda: pytest.fail("unreserved call"),
        action_id="second",
    )
    assert blocked["status"] == "budget_exhausted"
    assert blocked["input_tokens"] == blocked["output_tokens"] == 0


def test_generation_failure_retains_unknown_usage(descriptor):
    ledger = BudgetLedger(ComputeBudget(max_model_calls=1, max_total_tokens=100))

    def fail():
        raise RuntimeError("must not be copied into a trace")

    row = reserved_decision(
        [],
        [],
        ledger=ledger,
        descriptor=descriptor,
        input_tokens=10,
        max_new_tokens=20,
        generate=fail,
        action_id="error",
    )
    assert row["status"] == "generation_error_unknown_usage"
    assert row["input_tokens"] is None
    assert ledger.snapshot().reserved_tokens == 30
    assert ledger.snapshot().consumed_tokens is None
    assert "must not" not in str(row)


def test_invalid_and_blocked_choices_remain_in_accuracy_denominator():
    rows = [
        {
            "arm": "adapter",
            "correct": True,
            "status": "valid_choice",
            "input_tokens": 10,
            "output_tokens": 5,
            "latency_ms": 10,
        },
        {
            "arm": "adapter",
            "correct": False,
            "status": "invalid_choice",
            "input_tokens": 10,
            "output_tokens": 5,
            "latency_ms": 10,
        },
        {
            "arm": "adapter",
            "correct": False,
            "status": "budget_exhausted",
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_ms": None,
        },
    ]
    summary = summarize_decisions(rows)[0]
    assert summary["model_choice_accuracy"] == 1 / 3
    assert summary["valid_output_rate"] == 1 / 3
    assert summary["total_tokens"] == 30
    assert summary["unknown_usage_actions"] == 0
    rows.append(
        {
            "arm": "adapter",
            "correct": False,
            "status": "generation_error_unknown_usage",
            "input_tokens": None,
            "output_tokens": None,
            "latency_ms": 10,
        }
    )
    assert summarize_decisions(rows)[0]["total_tokens"] is None
    assert summarize_decisions(rows)[0]["known_token_subtotal"] == 30


@pytest.mark.parametrize(
    "text", ['{"model_id":"unknown"}', "[]", "not JSON", '{"model_id":"a","score":1}']
)
def test_choices_must_match_full_candidate_action(text):
    assert parse_choice(text, [{"model_id": "a"}]) is None


def test_fenced_valid_choice_and_no_fabricated_history(tmp_path: Path):
    assert parse_choice('```json\n{"model_id":"a"}\n```', [{"model_id": "a"}]) == {"model_id": "a"}
    (tmp_path / "training_receipt.json").write_text('{"sft_train_metrics":{"train_loss":0.2}}')
    assert metric_rows(tmp_path) == []


def test_historical_prompt_names_the_same_fields_as_its_target():
    import json

    from computeflow.research.brain_dataset import routing_examples

    rows = [
        {
            "model_id": model,
            "generation_settings": None,
            "action_scope": "historical_model_only",
            "prompt": "unit request",
            "prompt_hash": "unit-hash",
            "dataset": "unit",
            "score_definition": "unit binary",
            "correct": correct,
            "cost_usd": None,
        }
        for model, correct in (("model-a", True), ("model-b", False))
    ]
    sft, _, _ = routing_examples(rows)
    messages = sft[0]["messages"]
    target = json.loads(messages[-1]["content"])
    assert set(target) == {"model_id", "generation_settings", "action_scope"}
    assert all('"' + field + '"' in messages[0]["content"] for field in target)


def test_interrupted_generation_marks_usage_unknown_before_reraising(descriptor):
    ledger = BudgetLedger(ComputeBudget(max_model_calls=1, max_total_tokens=100))

    def stop():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        reserved_decision(
            [],
            [],
            ledger=ledger,
            descriptor=descriptor,
            input_tokens=10,
            max_new_tokens=20,
            generate=stop,
            action_id="interrupt",
        )
    assert ledger.snapshot().consumed_tokens is None
    assert ledger.snapshot().reserved_tokens == 30


def test_observed_cap_overrun_is_recorded_not_changed_to_unknown(descriptor):
    ledger = BudgetLedger(ComputeBudget(max_model_calls=1, max_total_tokens=100))
    row = reserved_decision(
        [],
        [],
        ledger=ledger,
        descriptor=descriptor,
        input_tokens=10,
        max_new_tokens=20,
        generate=lambda: ("{}", 40),
        action_id="overrun",
    )
    assert row["status"] == "output_cap_violation"
    assert row["output_tokens"] == 40
    assert ledger.snapshot().consumed_tokens == 50
    assert ledger.snapshot().violations == ["actual_usage_exceeded_reservation:overrun"]


def test_constant_baseline_is_selected_from_training_not_development(tmp_path, monkeypatch):
    import json

    import computeflow.research.notebook_lab as lab

    actions = [{"model_id": "a"}, {"model_id": "b"}]
    rows = [
        {"messages": [{"content": json.dumps(action)}]}
        for action in [actions[0], actions[0], actions[1]]
    ]
    (tmp_path / "sft_train.jsonl").write_text("\n".join(json.dumps(row) for row in rows))
    monkeypatch.setattr(
        lab,
        "evaluation_cases",
        lambda *_: [
            {"task_hash": "first", "target": actions[1], "candidates": actions},
            {"task_hash": "second", "target": actions[1], "candidates": [actions[1]]},
        ],
    )
    predictions = lab.training_majority_decisions(tmp_path)
    assert predictions[0]["predicted_model"] == "a"
    assert not any(row["correct"] for row in predictions)
    assert predictions[1]["status"] == "invalid_choice"
    assert all(row["generated"] is False for row in predictions)

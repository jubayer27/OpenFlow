"""Tests for Milestone 1 (6D DurableBudgetLedger) and Milestone 2 (multi-domain verifiers)."""

from decimal import Decimal

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.storage import Store
from computeflow.verifiers import verify_step_structure


def _make_budget(**overrides) -> ComputeBudget:
    defaults = {
        "max_cost_usd": Decimal("0.05"),
        "max_latency_ms": 1000,
        "max_total_tokens": 2000,
        "max_model_calls": 3,
        "max_tool_calls": 2,
        "max_verification_calls": 2,
    }
    defaults.update(overrides)
    return ComputeBudget(**defaults)


def _make_plan(tokens: int = 200, cost: int = 100) -> Plan:
    return Plan(
        model_id="small",
        tier="small",
        estimated_input_tokens=72,
        max_output_tokens=128,
        reserved_tokens=tokens,
        reserved_micro_usd=cost,
        estimated_cost_usd=Decimal(cost) / Decimal(1_000_000),
        reason="test",
    )


def test_durable_ledger_6d_reservations_and_remaining_budget(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'ledger.db'}")
    store.create("req-6d", "hash-1")
    budget = _make_budget()
    ledger = DurableBudgetLedger(budget, store, "req-6d")

    assert ledger.can_admit_next_action() is True
    assert ledger.reserve("act-1", _make_plan(), estimated_latency_ms=400) is True
    assert ledger.reserve_tool(1, estimated_latency_ms=250) is True
    assert ledger.reserve_verification() is True

    # Exceeding remaining latency (400 + 250 + 500 > 1000) is rejected atomically.
    assert ledger.reserve("act-2", _make_plan(), estimated_latency_ms=500) is False
    # Within remaining latency (400 + 250 + 300 <= 1000) succeeds.
    assert ledger.reserve("act-2", _make_plan(), estimated_latency_ms=300) is True
    assert ledger.reserve_tool(1, estimated_latency_ms=10) is True
    # Third tool call exceeds max_tool_calls=2.
    assert ledger.reserve_tool(1, estimated_latency_ms=10) is False

    rem = ledger.remaining_budget()
    assert rem.max_model_calls == 1
    assert rem.max_tool_calls == 0
    assert rem.max_verification_calls == 1
    assert rem.max_latency_ms == 40
    assert rem.max_total_tokens == 1600

    snap = ledger.snapshot()
    assert snap.tool_calls == 2
    assert snap.verification_calls == 1
    assert snap.model_calls == 2


def test_durable_ledger_unknown_usage_blocks_further_admission(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'unknown.db'}")
    store.create("req-unk", "hash-2")
    ledger = DurableBudgetLedger(_make_budget(), store, "req-unk")
    model = ModelDescriptor(
        id="small",
        provider="mock",
        tier="small",
        context_limit=4096,
        output_limit=1024,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=100,
        price_snapshot_id="snap-test-1",
    )

    assert ledger.reserve("act-1", _make_plan()) is True
    ledger.settle("act-1", Usage(input_tokens=0, output_tokens=0, known=False), model)

    assert ledger.can_admit_next_action() is False
    assert ledger.reserve("act-2", _make_plan()) is False
    assert ledger.reserve_tool(1) is False
    assert ledger.reserve_verification() is False


def test_verifier_code_ast_states():
    valid_code = "```python\ndef add(a, b):\n    return a + b\n```"
    res_ok = verify_step_structure(
        "Write add(a, b)",
        valid_code,
        "stop",
        task_family="coding",
        required_symbol="add",
    )
    assert res_ok.state == "step_verified"
    assert res_ok.signal == "python_ast_valid"

    syntax_err = "```python\ndef add(a, b)\n    return a + b\n```"
    res_syn = verify_step_structure("Write add", syntax_err, "stop", task_family="coding")
    assert res_syn.state == "format_invalid"
    assert res_syn.signal == "python_ast_syntax_error"

    unclosed = "```python\ndef add(a, b):\n    return a"
    res_trunc = verify_step_structure("Write add", unclosed, "stop", task_family="coding")
    assert res_trunc.state == "truncated"
    assert res_trunc.signal == "unclosed_code_fence"

    stub = "```python\ndef add(a, b):\n    pass\n```"
    res_stub = verify_step_structure("Write add", stub, "stop", task_family="coding")
    assert res_stub.state == "unverified_bare"
    assert res_stub.signal == "python_ast_bare_stub"

    missing_sym = "```python\ndef mul(a, b):\n    return a * b\n```"
    res_sym = verify_step_structure(
        "Write add", missing_sym, "stop", task_family="coding", required_symbol="add"
    )
    assert res_sym.state == "format_invalid"
    assert res_sym.signal == "missing_required_symbol"


def test_verifier_json_required_keys():
    ok = verify_step_structure(
        "Extract",
        '{"total": 42, "currency": "USD"}',
        "stop",
        expected_format="json",
        required_keys=("total", "currency"),
    )
    assert ok.state == "step_verified"

    missing = verify_step_structure(
        "Extract",
        '{"total": 42}',
        "stop",
        expected_format="json",
        required_keys=("total", "currency"),
    )
    assert missing.state == "format_invalid"
    assert missing.signal == "json_missing_required_keys"

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from computeflow.contracts import ComputeBudget, ExecuteRequest, PolicyConfig
from computeflow.controller import create_request, execute
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.learned_selector import (
    HistoricalAction,
    InitialSelectorBridge,
    WorkerBinding,
    fingerprint,
    request_features,
)
from computeflow.planner import plan, profile
from computeflow.policies import checksum
from computeflow.registry import MODELS
from computeflow.storage import Store


class FixturePredictor:
    artifact_sha256 = "a" * 64
    actions = tuple(HistoricalAction(model_id="source-" + m.id) for m in MODELS)

    def __init__(self, fail=False):
        self.calls = 0
        self.seen = []
        self.fail = fail
        self.before = None

    def predict(self, request, actions):
        if self.before:
            self.before()
        self.calls += 1
        self.seen.append((request, tuple(a.model_id for a in actions)))
        if self.fail:
            raise RuntimeError("DO_NOT_TRACE_THIS_SECRET")
        return [
            {"source-mock-small": 0.2, "source-mock-medium": 0.6, "source-mock-large": 0.9}[
                a.model_id
            ]
            for a in actions
        ]


def bridge(predictor, models=MODELS):
    return InitialSelectorBridge(
        predictor,
        tuple(
            WorkerBinding(
                worker_model_id=m.id,
                descriptor_sha256=fingerprint(m.model_dump()),
                source_action=HistoricalAction(model_id="source-" + m.id),
            )
            for m in models
        ),
    )


def setup(tmp_path, predictor, *, fallback="abstain", models=MODELS):
    store = Store(f"sqlite:///{tmp_path / 'selector.db'}")
    adapter = bridge(predictor, models)
    config = PolicyConfig(
        name="Pinned learned compound fixture",
        routing_mode="compound",
        max_steps=2,
        initial_selector_sha256=adapter.artifact_sha256,
        initial_selector_bindings_sha256=adapter.bindings_sha256,
        initial_selector_fallback=fallback,
    )
    identifier = "fixture-" + checksum(config)[:16]
    store.add_policy(identifier, config.model_dump(), checksum(config))
    request = ExecuteRequest(
        prompt="Extract a JSON name.",
        expected_format="json",
        policy=identifier,
        constraints=ComputeBudget(
            max_model_calls=3,
            max_total_tokens=4096,
            max_cost_usd=Decimal(".05"),
            max_verification_calls=2,
        ),
    )
    return store, adapter, request


def test_policy_requires_pair_and_compound_mode():
    with pytest.raises(ValueError, match="both be pinned"):
        PolicyConfig(name="Invalid", initial_selector_sha256="a" * 64)
    with pytest.raises(ValueError, match="only by compound"):
        PolicyConfig(
            name="Invalid",
            initial_selector_sha256="a" * 64,
            initial_selector_bindings_sha256="b" * 64,
        )


def test_budget_feasibility_precedes_reserved_scoring(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor)
    request = request.model_copy(
        update={
            "constraints": request.constraints.model_copy(
                update={"max_cost_usd": Decimal(".00005")}
            )
        }
    )
    request_id = create_request(request, store)
    ledger = DurableBudgetLedger(request.constraints, store, request_id)
    predictor.before = lambda: (
        (_ for _ in ()).throw(AssertionError("Missing reservation"))
        if ledger.snapshot().model_calls != 1
        else None
    )
    events = []
    result = adapter.select(
        request.prompt,
        profile(request.prompt),
        request.constraints,
        MODELS,
        PolicyConfig.model_validate(store.get_policy(request.policy)["config"]),
        ledger,
        lambda kind, payload: events.append((kind, payload)),
    )
    assert result.plan.model_id == "mock-small"
    assert predictor.seen == [(request.prompt, ("source-mock-small",))]
    assert result.plan.quality_hat is None and result.plan.quality_lower is None
    assert ledger.snapshot().consumed_tokens == 0 and ledger.snapshot().model_calls == 1
    assert [e[0] for e in events] == ["selector_reserved", "selector_settled", "selector_chosen"]
    assert all("request" not in payload for _, payload in events)


def test_trained_choice_drives_compound_controller_without_changing_base_policy(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor)
    result = asyncio.run(execute(request, store, initial_selector=adapter))
    assert result.initial_plan.model_id == "mock-large"
    assert result.initial_plan.selection_basis == "historical-initial-selector-v1"
    assert result.budget["model_calls"] == len(result.plans) + 1
    events = store.events(result.request_id)
    types = [e["event_type"] for e in events]
    assert (
        types.index("selector_reserved") < types.index("selector_chosen") < types.index("reserved")
    )
    baseline = asyncio.run(execute(request.model_copy(update={"policy": "compound-v1"}), store))
    assert baseline.initial_plan.selection_basis != "historical-initial-selector-v1"
    assert predictor.calls == 1


def test_missing_or_wrong_artifact_rejected_before_request_creation(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor)
    with pytest.raises(ValueError, match="exact selector"):
        asyncio.run(execute(request, store))
    with pytest.raises(ValueError, match="explicitly pinned"):
        asyncio.run(
            execute(
                request.model_copy(update={"policy": "compound-v1"}),
                store,
                initial_selector=adapter,
            )
        )
    with pytest.raises(ValueError, match="offline-only"):
        asyncio.run(
            execute(
                request.model_copy(
                    update={
                        "execution_mode": "live",
                        "constraints": request.constraints.model_copy(
                            update={"accounting_mode": "best_effort"}
                        ),
                    }
                ),
                store,
                initial_selector=adapter,
            )
        )
    assert predictor.calls == 0


def test_unmapped_pool_abstains_and_explicit_fallback_is_visible(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor, models=(MODELS[0],))
    request = request.model_copy(update={"model_pool": ["mock-medium"]})
    result = asyncio.run(execute(request, store, initial_selector=adapter))
    assert (
        result.stop_reason == "no_bound_feasible_worker"
        and not result.plans
        and predictor.calls == 0
    )
    config = PolicyConfig(
        name="Explicit fallback",
        routing_mode="compound",
        initial_selector_sha256=adapter.artifact_sha256,
        initial_selector_bindings_sha256=adapter.bindings_sha256,
        initial_selector_fallback="rule",
    )
    store.add_policy("fallback", config.model_dump(), checksum(config))
    result = asyncio.run(
        execute(request.model_copy(update={"policy": "fallback"}), store, initial_selector=adapter)
    )
    assert result.plans and predictor.calls == 0
    assert any(e["event_type"] == "selector_rule_fallback" for e in store.events(result.request_id))


def test_selector_failure_keeps_unknown_and_forbids_worker_even_with_fallback(tmp_path):
    predictor = FixturePredictor(fail=True)
    store, adapter, request = setup(tmp_path, predictor, fallback="rule")
    result = asyncio.run(execute(request, store, initial_selector=adapter))
    assert result.stop_reason == "selector_failed_usage_unknown" and not result.plans
    assert result.usage is None and result.budget["usage_status"] == "unknown"
    assert result.budget["reserved_tokens"] == 1
    assert "DO_NOT_TRACE_THIS_SECRET" not in str(store.events(result.request_id))
    ledger = DurableBudgetLedger(request.constraints, store, result.request_id)
    worker = plan(profile(request.prompt), request.constraints, (MODELS[0],))
    assert not ledger.reserve("subsequent-worker", worker)


def test_changed_descriptor_and_insufficient_slots_never_score(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor)
    identifier = create_request(request, store)
    ledger = DurableBudgetLedger(request.constraints, store, identifier)
    config = PolicyConfig.model_validate(store.get_policy(request.policy)["config"])
    changed = tuple(m.model_copy(update={"price_snapshot_id": "changed"}) for m in MODELS)
    result = adapter.select(
        request.prompt,
        profile(request.prompt),
        request.constraints,
        changed,
        config,
        ledger,
        lambda *a: None,
    )
    assert result.plan is None and predictor.calls == 0
    result = adapter.select(
        request.prompt,
        profile(request.prompt),
        request.constraints.model_copy(update={"max_model_calls": 1}),
        MODELS,
        config,
        ledger,
        lambda *a: None,
    )
    assert result.plan is None and predictor.calls == 0


def test_durable_unknown_gate_survives_new_ledger_instance(tmp_path):
    predictor = FixturePredictor()
    store, _adapter, request = setup(tmp_path, predictor)
    request_id = create_request(request, store)
    ledger = DurableBudgetLedger(request.constraints, store, request_id)
    worker = plan(profile(request.prompt), request.constraints, (MODELS[0],))
    assert ledger.reserve("one", worker)
    ledger.settle("one", None, MODELS[0])
    reopened = DurableBudgetLedger(request.constraints, store, request_id)
    assert not reopened.reserve("two", worker)


def test_request_features_are_stable():
    assert request_features("Write 123 cases") == request_features("WRITE 456 CASES")


def test_default_policy_serialization_preserves_legacy_checksums():
    config = PolicyConfig(name="Legacy compound", routing_mode="compound")
    assert not any(key.startswith("initial_selector") for key in config.model_dump())
    assert PolicyConfig.model_validate_json(config.model_dump_json()) == config


@pytest.mark.parametrize("scores", [[float("nan")] * 3, [0.5], [1.1] * 3])
def test_invalid_scores_stop_without_worker(tmp_path, scores):
    predictor = FixturePredictor()
    predictor.predict = lambda request, actions: scores
    store, adapter, request = setup(tmp_path, predictor)
    result = asyncio.run(execute(request, store, initial_selector=adapter))
    assert not result.plans
    assert result.budget["usage_status"] == "unknown"
    assert result.stop_reason == "selector_failed_usage_unknown"


def test_cost_priority_requires_explicit_rule_fallback(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor, fallback="rule")
    request = request.model_copy(update={"routing_priority": "cost"})
    result = asyncio.run(execute(request, store, initial_selector=adapter))
    assert predictor.calls == 0
    assert result.initial_plan.model_id == "mock-small"
    assert result.initial_plan.selection_basis == "lowest_estimated_cost_among_feasible_models"


def test_binding_mismatch_rejected(tmp_path):
    predictor = FixturePredictor()
    store, adapter, request = setup(tmp_path, predictor)
    adapter.bindings_sha256 = "b" * 64
    with pytest.raises(ValueError, match="exact selector"):
        asyncio.run(execute(request, store, initial_selector=adapter))
    assert predictor.calls == 0


def test_api_rejects_selector_policy_without_artifact_injection(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from computeflow import api

    predictor = FixturePredictor()
    store, _adapter, request = setup(tmp_path, predictor)
    monkeypatch.setattr(api, "get_store", lambda: store)
    with pytest.raises(HTTPException) as error:
        api.validate_request(request)
    assert error.value.status_code == 409
    assert predictor.calls == 0

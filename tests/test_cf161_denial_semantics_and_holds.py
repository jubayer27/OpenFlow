"""CF-161: non-retryable typed budget denials and the unknown-usage hold lifecycle."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store, get_workflow_proxy
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.policies import ensure_defaults
from computeflow.provider import ProviderObservation
from computeflow.storage import Store
from computeflow.workflow_proxy import WorkflowProxy


def _model() -> ModelDescriptor:
    return ModelDescriptor(
        id="local:qwen-small",
        provider="local",
        provider_model_id="qwen3.5:0.8b",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="cf161-test",
        synthetic=True,
    )


async def _upstream(model, messages, max_tokens, tools, tool_choice, stream, preempt_tokens):
    text = str(messages[-1].content)
    if "FAIL_UNKNOWN" in text:
        return ProviderObservation(None, None, "error", "provider_missing_usage_metadata")
    return ProviderObservation(
        f"ok:{text}",
        Usage(input_tokens=20, output_tokens=30, reported_cost_micro_usd=0),
        "stop",
        reported_model_id=model.provider_model_id,
    )


def _call(proxy: WorkflowProxy, headers: dict[str, str], content: str, action: str, max_tokens=200):
    return asyncio.run(
        proxy.handle_chat_completions(
            {
                "model": "qwen3.5:0.8b",
                "messages": [{"role": "user", "content": content}],
                "max_tokens": max_tokens,
            },
            {**headers, "X-OpenFlow-Action-Id": action},
        )
    )


GH = {"X-OpenFlow-Workflow-Id": "wf-161", "X-OpenFlow-Budget-Tokens": "1200"}


def test_legacy_429_is_available_per_request_and_by_environment(tmp_path: Path, monkeypatch) -> None:
    store = Store(f"sqlite:///{tmp_path / 'p.db'}")
    ensure_defaults(store)
    proxy = WorkflowProxy(store, upstream=_upstream, models=(_model(),))
    assert _call(proxy, GH, "FAIL_UNKNOWN", "wf-161:a")[0] == 502

    status, body, headers = _call(proxy, {**GH, "X-OpenFlow-Denial-Status": "429"}, "x", "wf-161:b")
    assert status == 429
    assert body["error"]["denial_kind"] == "hold"
    assert headers["x-should-retry"] == "false"

    monkeypatch.setenv("OPENFLOW_PROXY_LEGACY_429", "1")
    assert _call(proxy, GH, "x", "wf-161:c")[0] == 429
    monkeypatch.delenv("OPENFLOW_PROXY_LEGACY_429")
    assert _call(proxy, GH, "x", "wf-161:d")[0] == 402


def test_model_call_cap_is_a_final_exhausted_denial(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'p.db'}")
    ensure_defaults(store)
    proxy = WorkflowProxy(store, upstream=_upstream, models=(_model(),))
    headers = {**GH, "X-OpenFlow-Budget-Calls": "1"}
    assert _call(proxy, headers, "first", "wf-161:1")[0] == 200
    status, body, _ = _call(proxy, headers, "second", "wf-161:2")
    assert status == 402
    assert body["error"]["denial_kind"] == "exhausted"
    assert body["error"]["retryable"] is False
    assert "1 model calls" in body["error"]["message"]
    assert body["openflow"]["spent_tokens_known"] == 50


def test_operator_release_settles_hold_at_reservation_and_unblocks_global_halt(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    for cached in (get_experiments, get_service, get_store, get_workflow_proxy):
        cached.cache_clear()
    proxy = WorkflowProxy(get_store(), upstream=_upstream, models=(_model(),))
    monkeypatch.setattr("computeflow.api.get_workflow_proxy", lambda: proxy)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        def post(content: str, action: str):
            return client.post(
                "/v1/workflow-proxy/chat/completions",
                headers={**GH, "X-OpenFlow-Action-Id": action},
                json={
                    "model": "qwen3.5:0.8b",
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": 200,
                },
            )

        assert post("FAIL_UNKNOWN", "wf-161:h1").status_code == 502
        denied = post("next", "wf-161:h2")
        assert denied.status_code == 402
        held = denied.json()["openflow"]["unknown_usage_hold_tokens"]
        assert held > 200

        # A release must be an explicit operator attestation.
        bad = client.post(
            "/v1/workflow-proxy/workflows/wf-161/reconcile",
            json={"action_id": "wf-161:h1", "settle_at_reservation": True},
        )
        assert bad.status_code == 422
        unknown = client.post(
            "/v1/workflow-proxy/workflows/wf-161/reconcile",
            json={"action_id": "nope", "input_tokens": 1, "output_tokens": 1},
        )
        assert unknown.status_code == 409

        released = client.post(
            "/v1/workflow-proxy/workflows/wf-161/reconcile",
            json={
                "action_id": "wf-161:h1",
                "settle_at_reservation": True,
                "source": "operator_attested",
                "note": "provider dashboard unavailable",
            },
        )
        assert released.status_code == 200, released.text
        info = released.json()
        assert info["snapshot"]["usage_status"] == "known"
        assert info["unknown_usage_holds"] == []
        # The full reservation now counts as spent, so the cap is never weakened.
        assert info["snapshot"]["consumed_tokens"] == held
        assert info["invariant"]["held_within_budget"] is True

        assert post("next", "wf-161:h3").status_code == 200
        events = [e for e in get_store().events("wf-161") if e["event_type"] == "late_usage_reconciled"]
        assert events[0]["payload"]["source"] == "operator_attested"
        assert events[0]["payload"]["settled_at_reservation"] is True


def test_trusted_late_usage_frees_surplus_and_restart_keeps_policy(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'p.db'}")
    ensure_defaults(store)
    headers = {**GH, "X-OpenFlow-Policy": "budgeted_continuation"}
    proxy = WorkflowProxy(store, upstream=_upstream, models=(_model(),))
    assert _call(proxy, headers, "FAIL_UNKNOWN", "wf-161:u1")[0] == 502

    restarted = WorkflowProxy(store, upstream=_upstream, models=(_model(),))
    info = restarted.inspect_workflow("wf-161")
    assert info is not None
    assert info["effective_policy"] == "budgeted_continuation"
    assert info["unknown_usage_holds"][0]["held_for_s"] is None  # age is lost on restart

    after = restarted.reconcile_late_usage(
        "wf-161", "wf-161:u1", Usage(input_tokens=10, output_tokens=15)
    )
    assert after["snapshot"]["usage_status"] == "known"
    assert after["snapshot"]["consumed_tokens"] == 25
    assert after["snapshot"]["reserved_tokens"] == 25


def test_surgical_repair_refuses_to_replay_external_side_effects() -> None:
    import pytest

    from computeflow.dag import SideEffectReplayError, SubTaskNode, SurgicalDAGState

    nodes = [
        SubTaskNode(node_id="A", kind="generate", description="draft"),
        SubTaskNode(node_id="B", kind="tool_normalize", depends_on=["A"], description="lookup",
                    side_effect="idempotent"),
        SubTaskNode(node_id="C", kind="synthesize", depends_on=["B"], description="send email",
                    side_effect="external"),
    ]
    dag = SurgicalDAGState(nodes)
    for nid in ("A", "B", "C"):
        dag.record_output(nid, f"{nid}0", verified=True)

    with pytest.raises(SideEffectReplayError) as err:
        dag.repair_node("A", "A1", verified=True)
    assert err.value.node_ids == ["C"]
    assert dag.outputs == {"A": "A0", "B": "B0", "C": "C0"}  # nothing changed

    # Repairing below the external node, or an unchanged output, is still allowed.
    assert dag.repair_node("C", "C0", verified=True) == set()
    assert dag.repair_node("A", "A1", verified=True, allow_external_replay=True) == {"B", "C"}


def test_stale_cloud_prices_are_flagged() -> None:
    from datetime import date

    from computeflow.connections import stale_price_aliases

    models = [
        {"alias": "fresh", "price_checked_on": "2026-11-30"},
        {"alias": "old", "price_checked_on": "2026-06-01"},
        {"alias": "broken", "price_checked_on": None},
    ]
    assert stale_price_aliases(models, today=date(2026, 12, 9)) == ["old", "broken"]

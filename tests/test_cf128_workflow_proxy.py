"""CF-128 tests for the drop-in OpenAI-compatible WorkflowProxy and FastAPI endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store, get_workflow_proxy
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.policies import ensure_defaults
from computeflow.provider import ProviderObservation
from computeflow.storage import Store
from computeflow.workflow_proxy import WorkflowProxy


def _clear_api_caches() -> None:
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()
    get_workflow_proxy.cache_clear()


def _test_model(model_id: str = "local:qwen-small") -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        provider="local",
        provider_model_id="qwen3.5:0.8b",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=0,
        output_micro_usd_per_1k=0,
        price_snapshot_id="cf128-test",
        synthetic=True,
        supports_tools=True,
    )


def test_workflow_proxy_global_halt_vs_budgeted_continuation_and_idempotency(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'proxy.db'}")
    ensure_defaults(store)
    m = _test_model()

    calls_seen: list[str] = []

    async def fake_upstream(model, messages, max_tokens, tools, tool_choice, stream, preempt_tokens):
        calls_seen.append(str(messages[-1].content))
        if "FAIL_UNKNOWN" in str(messages[-1].content):
            return ProviderObservation(None, None, "error", "provider_response_or_transport_error")
        return ProviderObservation(
            f"ok:{messages[-1].content}",
            Usage(input_tokens=20, output_tokens=30, reported_cost_micro_usd=0),
            "stop",
            reported_model_id=model.provider_model_id,
        )

    proxy = WorkflowProxy(store, upstream=fake_upstream, models=(m,))

    # 1. Global Halt: unknown usage on call 1 blocks call 2 with HTTP 429 and zero extra upstream calls
    h_gh = {
        "X-OpenFlow-Workflow-Id": "wf-gh-1",
        "X-OpenFlow-Budget-Tokens": "1200",
        "X-OpenFlow-Budget-Calls": "5",
        "X-OpenFlow-Policy": "global_halt",
    }
    st1, _body1, hdr1 = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "FAIL_UNKNOWN"}], "max_tokens": 200},
            {**h_gh, "X-OpenFlow-Action-Id": "wf-gh-1:b1"},
        )
    )
    assert st1 == 502
    assert hdr1["X-OpenFlow-Usage-Status"] == "unknown"
    assert int(hdr1["X-OpenFlow-Held-Tokens"]) > 200

    st2, body2, _hdr2 = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "retry step"}], "max_tokens": 200},
            {**h_gh, "X-OpenFlow-Action-Id": "wf-gh-1:b2"},
        )
    )
    # CF-161: denials are non-retryable 402s with a typed reason, not rate-limit 429s.
    assert st2 == 402
    assert _hdr2["x-should-retry"] == "false"
    assert body2["error"]["code"] == "usage_unknown_global_halt"
    assert body2["error"]["denial_kind"] == "hold"
    assert body2["error"]["retryable"] == "after_reconciliation"
    assert [h["action_id"] for h in body2["openflow"]["blocking_holds"]] == ["wf-gh-1:b1"]
    assert body2["openflow"]["blocking_holds"][0]["held_for_s"] is not None
    assert len(calls_seen) == 1  # Zero upstream dispatch after global_halt

    # 2. Budgeted Continuation: retains full uncertain reservation and allows repair ONLY if headroom fits
    h_bc = {
        "X-OpenFlow-Workflow-Id": "wf-bc-1",
        "X-OpenFlow-Budget-Tokens": "1200",
        "X-OpenFlow-Budget-Calls": "5",
        "X-OpenFlow-Policy": "budgeted_continuation",
    }
    st3, _, _ = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "FAIL_UNKNOWN"}], "max_tokens": 200},
            {**h_bc, "X-OpenFlow-Action-Id": "wf-bc-1:b1"},
        )
    )
    assert st3 == 502

    # Retry fits within 1200 - held -> admitted!
    st4, body4, _ = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "repair"}], "max_tokens": 200},
            {**h_bc, "X-OpenFlow-Action-Id": "wf-bc-1:b2"},
        )
    )
    assert st4 == 200
    assert body4["choices"][0]["message"]["content"] == "ok:repair"

    # Duplicate X-OpenFlow-Action-Id MUST be rejected cleanly (no double dispatch!) as an
    # idempotency conflict rather than a budget denial.
    st_dup, body_dup, _ = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "repair"}], "max_tokens": 200},
            {**h_bc, "X-OpenFlow-Action-Id": "wf-bc-1:b2"},
        )
    )
    assert st_dup == 409
    assert body_dup["error"]["code"] == "duplicate_action_id"

    # Tight retry exceeding remaining headroom MUST be rejected cleanly
    st_big, body_big, _ = asyncio.run(
        proxy.handle_chat_completions(
            {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "huge"}], "max_tokens": 1000},
            {**h_bc, "X-OpenFlow-Action-Id": "wf-bc-1:b3"},
        )
    )
    assert st_big == 402
    assert body_big["error"]["code"] == "budget_exhausted"
    # It would fit if the unknown-usage hold reconciled below its reservation, so it is a hold.
    assert body_big["error"]["denial_kind"] == "hold"

    info = proxy.inspect_workflow("wf-bc-1")
    assert info is not None
    assert info["invariant"]["held_within_budget"] is True
    assert info["invariant"]["accounting_identity_exact"] is True


def test_workflow_proxy_fastapi_routes_and_adaptive_conformal_trip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'api_proxy.db'}")
    _clear_api_caches()
    m = _test_model()

    async def overage_upstream(model, messages, max_tokens, tools, tool_choice, stream, preempt_tokens):
        content = str(messages[-1].content)
        if "OVERAGE" in content:
            # Exceeds reservation (> max_tokens + input)
            return ProviderObservation(
                "overage output",
                Usage(input_tokens=50, output_tokens=900, reported_cost_micro_usd=0),
                "stop",
                reported_model_id=model.provider_model_id,
            )
        return ProviderObservation(
            "clean output",
            Usage(input_tokens=20, output_tokens=20, reported_cost_micro_usd=0),
            "stop",
            reported_model_id=model.provider_model_id,
        )

    store = get_store()
    custom_proxy = WorkflowProxy(store, upstream=overage_upstream, models=(m,))
    monkeypatch.setattr("computeflow.api.get_workflow_proxy", lambda: custom_proxy)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Missing workflow id returns 400
        r_bad = client.post(
            "/v1/workflow-proxy/chat/completions",
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r_bad.status_code == 400

        # Workflow 1: adaptive_conformal observes overage -> flags violation & trips ACP to global_halt
        r1 = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={
                "X-OpenFlow-Workflow-Id": "wf-acp-1",
                "X-OpenFlow-Budget-Tokens": "1500",
                "X-OpenFlow-Policy": "adaptive_conformal",
            },
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "OVERAGE"}], "max_tokens": 100},
        )
        assert r1.status_code == 200
        assert r1.headers["X-OpenFlow-Usage-Status"] == "actual_exceeded_reservation"

        # Subsequent call on same workflow MUST be rejected with 429 actual_usage_exceeded_reservation
        r1b = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={
                "X-OpenFlow-Workflow-Id": "wf-acp-1",
                "X-OpenFlow-Budget-Tokens": "1500",
                "X-OpenFlow-Policy": "adaptive_conformal",
            },
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "next"}], "max_tokens": 100},
        )
        assert r1b.status_code == 402
        assert r1b.json()["error"]["code"] == "actual_usage_exceeded_reservation"
        assert r1b.json()["error"]["denial_kind"] == "violation"

        # Workflow 2 on same provider under adaptive_conformal MUST now start in global_halt!
        r2 = client.post(
            "/v1/workflow-proxy/chat/completions",
            headers={
                "X-OpenFlow-Workflow-Id": "wf-acp-2",
                "X-OpenFlow-Budget-Tokens": "2000",
                "X-OpenFlow-Policy": "adaptive_conformal",
            },
            json={"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "clean"}], "max_tokens": 100},
        )
        assert r2.status_code == 200
        assert r2.headers["X-OpenFlow-Policy"] == "global_halt"

        insp: dict[str, Any] = client.get("/v1/workflow-proxy/workflows/wf-acp-2").json()
        assert insp["effective_policy"] == "global_halt"
        assert insp["invariant"]["held_within_budget"] is True
        assert insp["invariant"]["accounting_identity_exact"] is True
    _clear_api_caches()

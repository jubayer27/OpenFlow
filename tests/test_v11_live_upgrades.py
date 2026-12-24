"""Tests for CF-114 Paper v1.1-aligned live system upgrades:
1. Reservation-safe SSE token streaming (chat completions + conversation turns + idempotency + unknown usage).
2. Native Anthropic & Gemini wire adapters (buffered + SSE + metadata checks + vision + tool calling).
3. Multimodal image token reservation & capability-aware 6D admission gate.
4. Paper v1.1 Revision r3 controllers, low_confidence_small transition, v11_router, and general_chat_eval.
"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from computeflow import live_provider
from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.contracts import (
    ChatMessage,
    ComputeBudget,
    ContentPart,
    ExecuteRequest,
    ImageUrlSpec,
    ModelDescriptor,
    PolicyConfig,
    TaskProfile,
    ToolDefinition,
    ToolFunctionSpec,
    context_text,
)
from computeflow.controller import execute
from computeflow.learned_controller import get_runtime_continuation_controller
from computeflow.micro_router import decide_micro_route
from computeflow.planner import plan
from computeflow.policies import ensure_defaults
from computeflow.research.general_chat_eval import ChatEvalItem, evaluate_general_chat_panel
from computeflow.storage import Store
from computeflow.v11_router import advise_routing_regime, v11_routing_evidence
from computeflow.verifiers import StepVerificationResult

TINY_PNG_DATA_URI = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _clear_api_caches():
    get_experiments.cache_clear()
    get_service.cache_clear()
    get_store.cache_clear()


def _parse_sse_data(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        if line.startswith("data:"):
            out.append(line[5:].strip())
    return out


def test_reservation_safe_sse_streaming_chat_and_idempotency(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'stream.db'}")
    _clear_api_caches()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = {"Idempotency-Key": "stream-key-v11-001"}
        body = {
            "model": "computeflow/auto",
            "messages": [{"role": "user", "content": "Solve 12 + 30 step by step"}],
            "max_tokens": 64,
            "stream": True,
            "computeflow": {"mode": "mock", "policy": "openflow-v1.1"},
        }
        resp = client.post("/v1/chat/completions", json=body, headers=headers)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        frames = _parse_sse_data(resp.text)
        assert frames[-1] == "[DONE]"
        chunks = [json.loads(f) for f in frames[:-1]]
        deltas = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
        assert "Mock response" in deltas
        final_chunk = chunks[-1]
        assert final_chunk["computeflow"]["status"] == "completed"
        assert final_chunk["computeflow"]["usage_status"] == "known"
        assert final_chunk["computeflow"]["v11_regime"]["externally_validated"] is True
        assert final_chunk["usage"]["total_tokens"] > 0

        # Idempotent replay must NOT dispatch a second request.
        replay = client.post("/v1/chat/completions", json=body, headers=headers)
        assert replay.status_code == 200
        assert "data: [DONE]" in replay.text
        reqs = client.get("/v1/requests").json()["requests"]
        assert len(reqs) == 1
        events = client.get(f"/v1/traces/{reqs[0]['request_id']}").json()["events"]
        assert any(e["event_type"] == "reserved" for e in events)
        assert any(e["event_type"] == "settled" for e in events)
    _clear_api_caches()


def test_conversation_turn_streaming_and_multimodal_images(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'conv_stream.db'}")
    _clear_api_caches()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        conv = client.post("/v1/conversations").json()
        resp = client.post(
            f"/v1/conversations/{conv['id']}/turns/stream",
            json={
                "turn_id": "turn-stream-0001",
                "revision": 0,
                "content": "Describe this attached image.",
                "images": [TINY_PNG_DATA_URI],
                "model": "computeflow/auto",
                "max_tokens": 64,
                "computeflow": {"mode": "mock", "policy": "openflow-v1.1"},
            },
        )
        assert resp.status_code == 200
        assert "event: started" in resp.text
        assert "event: delta" in resp.text
        assert "event: done" in resp.text
        # Multimodal request MUST route to vision-capable mock-large (not text-only mock-small)
        updated = client.get(f"/v1/conversations/{conv['id']}").json()
        assert updated["revision"] == 1
        turn = updated["turns"][0]
        assert turn["result"]["final_plan"]["model_id"] == "mock-large"
        assert turn["result"]["final_plan"]["estimated_input_tokens"] >= 512
    _clear_api_caches()


def test_tool_calling_dispatch_and_6d_tool_budget_reservation(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'tools.db'}")
    _clear_api_caches()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        tool_spec = [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Lookup city weather",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
                },
            }
        ]
        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "computeflow/auto",
                "messages": [{"role": "user", "content": "Check weather [mock:tool]"}],
                "tools": tool_spec,
                "tool_choice": "auto",
                "max_tokens": 64,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["model"] == "mock-large"  # capability-filtered to supports_tools=True
        assert data["choices"][0]["finish_reason"] == "tool_calls"
        tcs = data["choices"][0]["message"]["tool_calls"]
        assert len(tcs) == 1 and tcs[0]["function"]["name"] == "get_weather"
        req_rec = client.get(f"/v1/requests/{data['computeflow']['request_id']}").json()
        assert req_rec["result"]["budget"]["tool_calls"] == 1
    _clear_api_caches()


@pytest.mark.parametrize("kind", ["anthropic", "gemini"])
def test_native_anthropic_and_gemini_adapters_buffered_streaming_and_unknown_usage(
    tmp_path, monkeypatch, kind
):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    store = Store(f"sqlite:///{tmp_path / f'{kind}.db'}")
    ensure_defaults(store)
    model_name = "claude-sonnet-4-5" if kind == "anthropic" else "gemini-2.5-flash"
    conn = create_connection(
        store,
        ConnectionCreate.model_validate(
            {
                "name": f"Native {kind}",
                "kind": kind,
                "api_key": "secret-native-key-xyz",
                "models": [
                    {
                        "alias": "main",
                        "provider_model_id": model_name,
                        "tier": "large",
                        "context_limit": 200000,
                        "output_limit": 8192,
                        "input_micro_usd_per_1k": 3000,
                        "output_micro_usd_per_1k": 15000,
                        "price_source": "https://example.com/pricing",
                        "price_checked_on": "2026-11-25",
                        "supports_tools": True,
                        "supports_vision": True,
                        "max_tokens_per_image": 1600,
                    }
                ],
            }
        ),
    )
    model_id = conn["models"][0]
    seen_requests: list[tuple[str, dict, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body_json = json.loads(req.content.decode()) if req.content else {}
        seen_requests.append((str(req.url), dict(req.headers), body_json))
        if req.method == "GET" and req.url.path.endswith("/models"):
            if kind == "anthropic":
                return httpx.Response(200, json={"data": [{"id": model_name}]})
            return httpx.Response(200, json={"models": [{"name": f"models/{model_name}"}]})
        if kind == "anthropic":
            assert req.headers.get("x-api-key") == "secret-native-key-xyz"
            assert req.headers.get("anthropic-version") == live_provider.ANTHROPIC_VERSION
            if body_json.get("stream"):
                sse = (
                    f'data: {{"type":"message_start","message":{{"model":"{model_name}","usage":{{"input_tokens":14,"output_tokens":1}}}}}}\n\n'
                    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hello "}}\n\n'
                    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Anthropic"}}\n\n'
                    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":6}}\n\n'
                )
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            return httpx.Response(
                200,
                json={
                    "model": model_name,
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "text", "text": "Checking tool"},
                        {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {"k": "v"}},
                    ],
                    "usage": {"input_tokens": 20, "output_tokens": 12},
                },
            )
        # Gemini
        assert req.headers.get("x-goog-api-key") == "secret-native-key-xyz"
        assert "key=" not in str(req.url)  # API key never in URL query string
        if "streamGenerateContent" in str(req.url):
            sse = (
                'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n'
                'data: {"candidates":[{"content":{"parts":[{"text":"Gemini"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":12,"candidatesTokenCount":5,"thoughtsTokenCount":3}}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "modelVersion": model_name,
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"functionCall": {"name": "lookup", "args": {"k": "v"}}}
                            ]
                        },
                    }
                ],
                "usageMetadata": {"promptTokenCount": 18, "candidatesTokenCount": 9, "thoughtsTokenCount": 2},
            },
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        live_provider,
        "make_client",
        lambda: httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False),
    )

    async def run():
        # 1. Metadata check
        meta = await live_provider.check_connection(store, conn["id"])
        assert meta["health"] == "metadata_accessible"
        assert model_name in meta["model_ids"]

        # 2. Buffered multimodal + tool-calling execute
        msgs = [
            ChatMessage(role="system", content="You are helpful."),
            ChatMessage(
                role="user",
                content=[
                    ContentPart(type="text", text="Inspect image and call lookup"),
                    ContentPart(type="image_url", image_url=ImageUrlSpec(url=TINY_PNG_DATA_URI)),
                ],
            ),
        ]
        tool_def = ToolDefinition(function=ToolFunctionSpec(name="lookup", description="Look up value"))
        req = ExecuteRequest(
            prompt=context_text(msgs),
            messages=msgs,
            tools=[tool_def],
            tool_choice="auto",
            execution_mode="live",
            model_pool=[model_id],
            max_output_tokens=128,
            constraints=ComputeBudget(
                max_cost_usd=Decimal("0.05"),
                max_total_tokens=4096,
                max_model_calls=1,
                max_tool_calls=2,
                accounting_mode="best_effort",
            ),
        )
        res = await execute(req, store)
        assert res.status == "completed"
        assert res.stop_reason == "tool_calls_dispatched"
        assert len(res.tool_calls) == 1 and res.tool_calls[0].function.name == "lookup"
        assert res.budget["tool_calls"] == 1
        assert res.usage is not None and res.usage.known

        # 3. Reservation-safe live streaming execute
        deltas: list[str] = []

        async def collect(chunk: str) -> None:
            deltas.append(chunk)

        stream_req = ExecuteRequest(
            prompt="Say hello",
            execution_mode="live",
            model_pool=[model_id],
            max_output_tokens=64,
            constraints=ComputeBudget(
                max_cost_usd=Decimal("0.05"),
                max_total_tokens=4096,
                max_model_calls=1,
                accounting_mode="best_effort",
            ),
        )
        sres = await execute(stream_req, store, stream=True, on_delta=collect)
        assert sres.status == "completed"
        assert "".join(deltas) == ("Hello Anthropic" if kind == "anthropic" else "Hello Gemini")
        assert sres.usage is not None and sres.usage.known
        if kind == "gemini":
            assert sres.usage.reasoning_tokens == 3
            assert sres.usage.output_tokens == 8  # candidates + thoughts

    asyncio.run(run())


def test_v11_r3_controllers_low_confidence_transition_and_evidence_endpoint(tmp_path, monkeypatch):
    # Verify all 3 Paper v1.1 Revision r3 SHA-256-locked controllers load cleanly
    for fam in ("logistic", "mlp", "gbdt"):
        ctrl = get_runtime_continuation_controller(fam, "v3")
        assert ctrl is not None
        assert "v3" in ctrl.controller_id

    # Verify Paper v1.1 Section III.D low_confidence_small state transition
    models = (
        ModelDescriptor(
            id="fast-small",
            provider="mock",
            tier="small",
            context_limit=8192,
            output_limit=2048,
            input_micro_usd_per_1k=100,
            output_micro_usd_per_1k=200,
            price_snapshot_id="test",
        ),
        ModelDescriptor(
            id="strong-large",
            provider="mock",
            tier="large",
            context_limit=8192,
            output_limit=4096,
            input_micro_usd_per_1k=1000,
            output_micro_usd_per_1k=2000,
            price_snapshot_id="test",
        ),
    )
    policy = PolicyConfig(
        name="OpenFlow v3 r3",
        routing_mode="compound",
        continuation_controller_family="mlp",
        continuation_controller_revision="v3",
    )
    budget = ComputeBudget(max_cost_usd=Decimal("0.05"), max_total_tokens=8192, max_model_calls=2)
    prof = TaskProfile(family="math", difficulty=0.2, context_tokens=20, output_token_estimate=128)
    init_plan = plan(prof, budget, models, policy, desired_tier="small")
    assert init_plan is not None
    ver_ok = StepVerificationResult(
        state="step_verified",
        validity="valid",
        confidence=0.9,
        signal="math_steps_verified",
        strict_format_valid=True,
        normalized_format_valid=True,
        step_count=3,
        equations_checked=1,
        equation_mismatch_count=0,
        has_delimiter=True,
    )
    mlp_v3 = get_runtime_continuation_controller("mlp", "v3")
    # Small margin (<0.05) halts on step_verified; large margin (>=0.05) evaluates low_confidence_small
    dec_halt = decide_micro_route(
        prof,
        budget,
        models,
        policy,
        init_plan,
        ver_ok,
        learned_controller=mlp_v3,
        initial_selector_prob=0.80,
        escalation_selector_prob=0.82,
    )
    assert dec_halt.action == "stop"

    dec_margin = decide_micro_route(
        prof,
        budget,
        models,
        policy,
        init_plan,
        ver_ok,
        learned_controller=mlp_v3,
        initial_selector_prob=0.40,
        escalation_selector_prob=0.95,
    )
    assert dec_margin.estimated_signed_gain != -0.056  # Evaluated by learned r3 MLP, not static halt

    # Verify v11_router evidence endpoint & general-chat honesty
    evidence = v11_routing_evidence()
    assert evidence["paper_version"] == "v1.1"
    assert evidence["legacy_tier_router_status"]["deployment_ready"] is False
    assert evidence["general_chat_validation"]["externally_validated"] is False

    chat_advice = advise_routing_regime(
        TaskProfile(family="general", difficulty=0.3, context_tokens=20, output_token_estimate=128),
        ComputeBudget(max_total_tokens=4096, max_model_calls=1),
    )
    assert chat_advice.regime == "general_chat_unvalidated"
    assert chat_advice.externally_validated is False

    tight_advice = advise_routing_regime(
        TaskProfile(family="general", difficulty=0.3, context_tokens=20, output_token_estimate=128),
        ComputeBudget(max_total_tokens=1000, max_model_calls=1),
    )
    assert tight_advice.regime == "hard_budget_6d_gate"
    assert tight_advice.externally_validated is True

    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'ev.db'}")
    _clear_api_caches()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        r = client.get("/v1/routing/evidence")
        assert r.status_code == 200
        assert r.json()["paper_version"] == "v1.1"
        p = client.post("/v1/plan", json={"prompt": "Hello world"}).json()
        assert p["v11_advice"]["regime"] == "general_chat_unvalidated"
    _clear_api_caches()


def test_general_chat_paired_evaluation_harness():
    items = [
        ChatEvalItem(
            prompt_id=f"chat-{i}",
            group_id=f"grp-{i}",
            category="explanation" if i % 2 == 0 else "writing",
            baseline_passed=(i >= 10),
            candidate_passed=(i >= 2),
            baseline_score=0.6 if i < 10 else 0.85,
            candidate_score=0.88,
            baseline_tokens=600,
            candidate_tokens=420,
            baseline_micro_usd=900,
            candidate_micro_usd=500,
        )
        for i in range(32)
    ]
    report = evaluate_general_chat_panel(
        items, baseline_name="fixed-large", candidate_name="openflow-v1.1"
    )
    assert report["general_chat_validated"] is True
    assert report["paired_rescues"] == 8
    assert report["paired_harms"] == 0
    assert report["mcnemar_exact_p"] < 0.01
    assert len(report["receipt_sha256"]) == 64

    # Fewer than 30 independent groups must fail closed
    small = evaluate_general_chat_panel(
        items[:5], baseline_name="fixed-large", candidate_name="openflow-v1.1"
    )
    assert small["general_chat_validated"] is False
    assert any("insufficient_independent_groups" in b for b in small["readiness_blockers"])

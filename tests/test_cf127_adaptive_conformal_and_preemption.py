"""CF-127 tests for AdaptiveConformalPolicy and Mid-Stream SSE Budget Preemption."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from computeflow import live_provider
from computeflow.adaptive_policy import AdaptiveConformalPolicy
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.live_provider import StreamBudgetGuard
from computeflow.policies import ensure_defaults
from computeflow.registry import catalog
from computeflow.storage import Store


def test_adaptive_conformal_policy_clean_drift_trip_and_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "acp_state.sqlite3"
    acp = AdaptiveConformalPolicy(
        risk_alpha=0.05,
        conformal_alpha=0.10,
        window_size=32,
        ewma_decay=0.80,
        clean_streak_to_recover=8,
        max_token_buffer=800,
        state_db_path=db_path,
    )
    pkey = "groq:openai/gpt-oss-20b"

    # 1. Clean valid-cap regime -> stays in budgeted_continuation with 0 buffer
    d0 = acp.select_policy(pkey)
    assert d0.policy == "budgeted_continuation"
    assert d0.conformal_token_buffer == 0
    for _ in range(5):
        dec = acp.observe(pkey, reserved_tokens=400, actual_tokens=280)
        assert dec.policy == "budgeted_continuation"
        assert dec.conformal_token_buffer == 0

    # 2. Abrupt provider-cap drift (1 overage of +350 tok) -> IMMEDIATELY trips to global_halt
    #    and inflates conformal reservation buffer to cover the observed excess!
    tripped = acp.observe(pkey, reserved_tokens=400, actual_tokens=750)
    assert tripped.policy == "global_halt"
    assert tripped.reason == "drift_lockout_global_halt"
    assert tripped.conformal_token_buffer == 350
    assert acp.adjust_token_reservation(pkey, 400) == 750

    # 3. Persistence across process restart: reload from SQLite -> lockout & buffer MUST survive
    acp_reloaded = AdaptiveConformalPolicy(
        risk_alpha=0.05,
        conformal_alpha=0.10,
        window_size=32,
        ewma_decay=0.80,
        clean_streak_to_recover=8,
        max_token_buffer=800,
        state_db_path=db_path,
    )
    reloaded_dec = acp_reloaded.select_policy(pkey)
    assert reloaded_dec.policy == "global_halt"
    assert reloaded_dec.conformal_token_buffer == 350
    assert reloaded_dec.total_overages == 1

    # 4. Sustained clean streak cools EWMA risk below risk_alpha -> recovers to budgeted_continuation
    for _ in range(7):
        mid = acp_reloaded.observe(pkey, reserved_tokens=750, actual_tokens=300)
        assert mid.policy == "global_halt"
    # Continue clean observations until both clean_streak >= 8 AND ewma_risk <= 0.05 & win_rate <= 0.05
    recovered = acp_reloaded.select_policy(pkey)
    for _ in range(15):
        recovered = acp_reloaded.observe(pkey, reserved_tokens=750, actual_tokens=300)
        if recovered.policy == "budgeted_continuation":
            break
    assert recovered.policy == "budgeted_continuation"
    assert recovered.reason == "recovered_clean_streak_budgeted_continuation"


def test_stream_budget_guard_unit_counts_visible_and_reasoning_deltas() -> None:
    guard = StreamBudgetGuard(max_output_tokens=20, chars_per_token=4.0)
    assert guard.observe(content_piece="hello world!") is False  # 12 chars -> 3 tok
    assert guard.observe(reasoning_piece="r" * 40) is False  # 52 chars -> 13 tok
    assert guard.preempted is False
    assert guard.observe(reasoning_piece="r" * 32) is True  # 84 chars -> 21 tok >= 20
    assert guard.preempted is True
    assert guard.estimated_output_tokens == 21


def test_mid_stream_sse_preemption_aborts_runaway_reasoning_and_preserves_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    store = Store(f"sqlite:///{tmp_path / 'preempt.db'}")
    ensure_defaults(store)
    conn = create_connection(
        store,
        ConnectionCreate.model_validate(
            {
                "name": "Groq Preempt",
                "kind": "groq",
                "api_key": "secret-key-preempt",
                "models": [
                    {
                        "alias": "fast",
                        "provider_model_id": "openai/gpt-oss-20b",
                        "tier": "small",
                        "context_limit": 32768,
                        "output_limit": 4096,
                        "input_micro_usd_per_1k": 75,
                        "output_micro_usd_per_1k": 300,
                        "price_source": "https://groq.com/pricing",
                        "price_checked_on": "2026-11-28",
                    }
                ],
            }
        ),
    )

    chunks_yielded = 0

    class RunawayReasoningStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal chunks_yielded
            # First chunk emits visible prefix; subsequent 100 chunks emit runaway reasoning deltas
            first = (
                b'data: {"model":"openai/gpt-oss-20b","choices":[{"delta":{"content":"Partial answer: "}}]}\n\n'
            )
            chunks_yielded += 1
            yield first
            for i in range(100):
                chunks_yielded += 1
                payload = {
                    "model": "openai/gpt-oss-20b",
                    "choices": [{"delta": {"reasoning_content": f"step {i} " + ("thinking " * 8)}}],
                }
                yield f"data: {json.dumps(payload)}\n\n".encode()
            yield b"data: [DONE]\n\n"

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=RunawayReasoningStream(),
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        live_provider,
        "make_client",
        lambda: httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False),
    )

    model = next(m for m in catalog(store, "live") if m.id == conn["models"][0])
    seen_deltas: list[str] = []

    async def on_delta(piece: str) -> None:
        seen_deltas.append(piece)

    obs = asyncio.run(
        live_provider.generate(
            store,
            model,
            "Explain quantum error correction",
            512,
            stream=True,
            on_delta=on_delta,
            preempt_at_token_budget=60,
        )
    )
    assert obs.error == "stream_preempted_budget_cap"
    assert obs.finish_reason == "length"
    assert obs.answer == "Partial answer: "
    assert obs.usage is None  # Never fabricates usage when aborted before final usage frame
    assert seen_deltas == ["Partial answer: "]
    # Transport aborted early — consumed far fewer than the 101 runaway chunks!
    assert chunks_yielded < 15

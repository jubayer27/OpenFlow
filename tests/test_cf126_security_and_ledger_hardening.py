"""CF-126 red-team regression tests for security, ledger soundness, crash recovery, and provider accounting."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy.orm import Session

from computeflow import live_provider
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.contracts import (
    ComputeBudget,
    ExecuteRequest,
    ModelDescriptor,
    Plan,
    ToolDefinition,
    ToolFunctionSpec,
    Usage,
)
from computeflow.controller import execute
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import estimate_tool_schema_tokens, plan, profile
from computeflow.policies import ensure_defaults
from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger
from computeflow.storage import LedgerRow, Store
from computeflow.verifiers import verify_prompt_code_examples


def _sample_model(model_id: str = "local:small", synthetic: bool = False) -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        provider="local",
        provider_model_id="qwen3.5:0.8b",
        tier="small",
        context_limit=8192,
        output_limit=1024,
        input_micro_usd_per_1k=100,
        output_micro_usd_per_1k=200,
        price_snapshot_id="cf126-test-snapshot",
        synthetic=synthetic,
        supports_tools=True,
    )


def test_vcode_blocks_dunder_subclass_and_frame_escapes(tmp_path: Path) -> None:
    marker = tmp_path / "pwned.txt"
    prompt = "def f(x):\n    >>> f(1)\n    2\n"

    # 1. Object hierarchy / __subclasses__ escape attempt in candidate code
    rce_subclasses = (
        "def f(x):\n"
        "    subs = ().__class__.__base__.__subclasses__()\n"
        "    return len(subs)\n"
    )
    ok, reason = verify_prompt_code_examples(prompt, rce_subclasses)
    assert ok is None and reason == "unsafe_import_skipped"
    assert not marker.exists()

    # 2. getattr(__builtins__, ...) obfuscated import bypass attempt
    rce_getattr = (
        "def f(x):\n"
        "    imp = getattr(__builtins__, '__im' + 'port__')\n"
        "    imp('os').system('touch " + str(marker) + "')\n"
        "    return 2\n"
    )
    ok2, reason2 = verify_prompt_code_examples(prompt, rce_getattr)
    assert ok2 is None and reason2 == "unsafe_import_skipped"
    assert not marker.exists()

    # 3. Generator frame inspection escape attempt (gi_frame / f_globals)
    rce_frame = (
        "def f(x):\n"
        "    g = (i for i in range(1))\n"
        "    return g.gi_frame.f_globals\n"
    )
    ok3, reason3 = verify_prompt_code_examples(prompt, rce_frame)
    assert ok3 is None and reason3 == "unsafe_import_skipped"

    # 4. Non-allowlisted stdlib import attempt
    rce_stdlib = "import webbrowser\ndef f(x):\n    return x + 1\n"
    ok4, reason4 = verify_prompt_code_examples(prompt, rce_stdlib)
    assert ok4 is None and reason4 == "unsafe_import_skipped"


def test_vcode_blocks_prompt_assert_and_doctest_injection_while_allowing_legit_code(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "prompt_injected.txt"
    malicious_prompt = (
        "def add(a, b):\n"
        f"    assert __import__('os').system('touch {marker}') == 0\n"
        "    >>> ().__class__.__base__.__subclasses__()\n"
        "    []\n"
    )
    legit_code = "def add(a, b):\n    return a + b\n"
    ok, reason = verify_prompt_code_examples(malicious_prompt, legit_code)
    assert ok is None and reason == "no_prompt_examples"
    assert not marker.exists()

    # Legitimate prompt with safe math import and clean doctest + assert MUST still pass.
    clean_prompt = (
        "import math\n"
        "def hypot_sum(a, b):\n"
        "    >>> hypot_sum(3, 4)\n"
        "    5.0\n"
        "    assert hypot_sum(0, 5) == 5.0\n"
    )
    clean_code = "def hypot_sum(a, b):\n    return math.sqrt(a * a + b * b)\n"
    ok_clean, reason_clean = verify_prompt_code_examples(clean_prompt, clean_code)
    assert ok_clean is True and reason_clean == "prompt_examples_passed"


def test_overage_latch_monotonic_against_concurrent_unknown_and_mark_interrupted(
    tmp_path: Path,
) -> None:
    """Regression test for Proposition 1(2): concurrent unknown settlement MUST NOT erase overage."""
    store = Store(f"sqlite:///{tmp_path / 'latch.db'}")
    m = _sample_model()
    budget = ComputeBudget(
        max_cost_usd=Decimal("1.00"),
        max_total_tokens=2000,
        max_model_calls=6,
        max_verification_calls=4,
        max_latency_ms=60000,
    )
    p = Plan(
        model_id=m.id,
        tier="small",
        estimated_input_tokens=50,
        max_output_tokens=150,
        reserved_tokens=200,
        reserved_micro_usd=50,
        reason="wave1",
    )

    for policy in ("global_halt", "budgeted_continuation"):
        rid = f"req-latch-{policy}"
        store.create(rid, "hash", {})
        ledger = ResearchWorkflowLedger(budget, store, rid, policy=policy)
        # Wave 1 reserves 3 concurrent actions A, B, C
        assert ledger.reserve(f"{rid}:A", p)
        assert ledger.reserve(f"{rid}:B", p)
        assert ledger.reserve(f"{rid}:C", p)

        # Action A settles with provider overage (u_d = 350 > r_d = 200) -> latches terminal state
        ledger.settle(
            f"{rid}:A",
            Usage(input_tokens=100, output_tokens=250, reported_cost_micro_usd=40),
            m,
        )
        assert ledger.snapshot().usage_status == "actual_exceeded_reservation"
        assert ledger.can_admit_next_action() is False

        # Concurrent sibling B disconnects with unknown usage -> MUST NOT downgrade status to "unknown"
        ledger.settle(f"{rid}:B", None, m)
        assert ledger.snapshot().usage_status == "actual_exceeded_reservation"
        assert ledger.can_admit_next_action() is False
        assert ledger.reserve(f"{rid}:D", p) is False

        # Process interruption on remaining reserved sibling C -> MUST STILL preserve overage latch
        ledger.mark_interrupted()
        snap = ledger.snapshot()
        assert snap.usage_status == "actual_exceeded_reservation"
        assert snap.consumed_tokens is None
        assert ledger.can_admit_next_action() is False
        assert ledger.reserve(f"{rid}:E", p) is False


def test_crash_reload_reconciliation_and_release_unsent_restores_calls_and_latency(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'crash_reload.db'}"
    store = Store(db_url)
    # Verify WAL journal mode is active on file-backed SQLite
    with store.engine.connect() as conn:
        mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar_one()
        assert str(mode).lower() == "wal"

    m = _sample_model()
    budget = ComputeBudget(
        max_cost_usd=Decimal("1.00"),
        max_total_tokens=1000,
        max_model_calls=3,
        max_verification_calls=2,
        max_latency_ms=10000,
    )
    rid = "req-crash-reload"
    store.create(rid, "h", {})
    p1 = Plan(
        model_id=m.id,
        tier="small",
        estimated_input_tokens=50,
        max_output_tokens=150,
        reserved_tokens=200,
        reserved_micro_usd=40,
        reason="a1",
    )
    p2 = Plan(
        model_id=m.id,
        tier="small",
        estimated_input_tokens=50,
        max_output_tokens=250,
        reserved_tokens=300,
        reserved_micro_usd=60,
        reason="a2",
    )

    ledger1 = ResearchWorkflowLedger(budget, store, rid, policy="budgeted_continuation")
    assert ledger1.reserve(f"{rid}:a1", p1, estimated_latency_ms=2000)
    assert ledger1.reserve(f"{rid}:a2", p2, estimated_latency_ms=3000)
    assert ledger1.reserve(f"{rid}:a3_unsent", p1, estimated_latency_ms=4000)

    # Release unsent action a3 -> MUST restore tokens, cost, model_calls, AND held_latency_ms
    assert ledger1.release_unsent(f"{rid}:a3_unsent") is True
    assert ledger1.snapshot().model_calls == 2
    assert ledger1.snapshot().reserved_tokens == 500
    with Session(store.engine) as session:
        row = session.get(LedgerRow, rid)
        assert row is not None and row.held_latency_ms == 5000

    # Settle a1 known (120 tok, 25 micro_usd, actual latency 1200ms) and a2 uncertain
    ledger1.settle(
        f"{rid}:a1",
        Usage(input_tokens=40, output_tokens=80, reported_cost_micro_usd=25),
        m,
        actual_latency_ms=1200,
    )
    ledger1.settle(f"{rid}:a2", None, m)
    with Session(store.engine) as session:
        row = session.get(LedgerRow, rid)
        # held_latency_ms reconciled: 5000 + 1200 - 2000 = 4200
        assert row is not None and row.held_latency_ms == 4200

    # Simulate process restart: construct brand-new ResearchWorkflowLedger with empty in-memory dicts
    store2 = Store(db_url)
    ledger2 = ResearchWorkflowLedger(budget, store2, rid, policy="budgeted_continuation")
    chk_before = ledger2.check_held_commitment_invariant(phase="post_restart_audit")
    assert chk_before.accounting_identity_exact is True
    assert chk_before.settled_tokens == 120
    assert chk_before.uncertain_reserved_tokens == 300
    assert chk_before.held_tokens == 420

    # Late-reconcile a2 on the reloaded ledger -> consumed_tokens MUST equal a1(120) + a2(180) = 300!
    rec = ledger2.reconcile_uncertain(
        f"{rid}:a2",
        Usage(input_tokens=60, output_tokens=120, reported_cost_micro_usd=35),
        m,
    )
    assert rec["exceeded_reservation"] is False
    snap_after = ledger2.snapshot()
    assert snap_after.usage_status == "known"
    assert snap_after.consumed_tokens == 300
    assert snap_after.consumed_micro_usd == 60
    assert snap_after.reserved_tokens == 300


def test_tool_schema_tokens_reserved_in_planner_and_controller(tmp_path: Path) -> None:
    big_tools = [
        ToolDefinition(
            function=ToolFunctionSpec(
                name=f"analytics_tool_{i}",
                description="Comprehensive schema payload " + ("x" * 600),
                parameters={
                    "type": "object",
                    "properties": {f"param_{j}": {"type": "string", "description": "y" * 80} for j in range(5)},
                },
            )
        )
        for i in range(4)
    ]
    tool_tok_live = estimate_tool_schema_tokens(big_tools, synthetic=False)
    tool_tok_mock = estimate_tool_schema_tokens(big_tools, synthetic=True)
    assert tool_tok_mock > 1000
    assert tool_tok_live == 3 * tool_tok_mock

    # Tight budget fits prompt alone (~20 tok) + output, but MUST reject when tool schemas are attached.
    tight_budget = ComputeBudget(
        max_cost_usd=Decimal("1.00"),
        max_total_tokens=400,
        max_model_calls=2,
        max_tool_calls=2,
    )
    m = _sample_model(synthetic=True)
    p_no_tools = plan(profile("hello"), tight_budget, (m,), output_allowance=64)
    p_with_tools = plan(
        profile("hello"),
        tight_budget,
        (m,),
        output_allowance=64,
        requires_tools=True,
        tools=big_tools,
    )
    assert p_no_tools is not None
    assert p_with_tools is None  # Blocked cleanly because tool schemas exceed 400-token cap

    # With sufficient budget, execute() reserves tool schema tokens in final_plan.
    store = Store(f"sqlite:///{tmp_path / 'tools_budget.db'}")
    ensure_defaults(store)
    req = ExecuteRequest(
        prompt="Check weather [mock:tool]",
        tools=big_tools,
        tool_choice="auto",
        max_output_tokens=64,
        constraints=ComputeBudget(
            max_cost_usd=Decimal("1.00"),
            max_total_tokens=6000,
            max_model_calls=2,
            max_tool_calls=4,
        ),
    )
    res = asyncio.run(execute(req, store))
    assert res.final_plan is not None
    assert res.final_plan.estimated_input_tokens >= tool_tok_mock


def test_anthropic_cache_tokens_and_streaming_model_identity_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Anthropic prompt-cache token accounting (buffered helper)
    u = live_provider._normalized_anthropic_usage(
        {
            "input_tokens": 100,
            "cache_creation_input_tokens": 400,
            "cache_read_input_tokens": 250,
            "output_tokens": 50,
        }
    )
    assert u is not None
    assert u.input_tokens == 750
    assert u.output_tokens == 50
    assert u.total_tokens == 800

    # 2. Streaming model-identity verification on OpenAI-compatible (missing model) & Gemini (substituted modelVersion)
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "vault.key"))
    store = Store(f"sqlite:///{tmp_path / 'stream_id.db'}")
    ensure_defaults(store)

    groq_conn = create_connection(
        store,
        ConnectionCreate.model_validate(
            {
                "name": "Groq Test",
                "kind": "groq",
                "api_key": "secret-groq-key",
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
    gem_conn = create_connection(
        store,
        ConnectionCreate.model_validate(
            {
                "name": "Gemini Test",
                "kind": "gemini",
                "api_key": "secret-gem-key",
                "models": [
                    {
                        "alias": "flash",
                        "provider_model_id": "gemini-2.5-flash",
                        "tier": "small",
                        "context_limit": 32768,
                        "output_limit": 4096,
                        "input_micro_usd_per_1k": 75,
                        "output_micro_usd_per_1k": 300,
                        "price_source": "https://ai.google.dev/pricing",
                        "price_checked_on": "2026-11-28",
                    }
                ],
            }
        ),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if "groq.com" in str(req.url):
            # Missing "model" field in SSE stream MUST fail closed
            sse = (
                'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}],'
                '"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        # Gemini stream returning a SUBSTITUTED modelVersion MUST fail closed
        sse_gem = (
            'data: {"modelVersion":"gemini-wrong-model","candidates":[{"content":{"parts":[{"text":"hi"}]},'
            '"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":5,"candidatesTokenCount":2}}\n\n'
        )
        return httpx.Response(200, text=sse_gem, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        live_provider,
        "make_client",
        lambda: httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False),
    )

    from computeflow.registry import catalog

    models_by_id = {m.id: m for m in catalog(store, "live")}
    obs_groq = asyncio.run(
        live_provider.generate(store, models_by_id[groq_conn["models"][0]], "hi", 32, stream=True)
    )
    assert obs_groq.error == "provider_model_substitution_unverified"
    assert obs_groq.usage is None

    obs_gem = asyncio.run(
        live_provider.generate(store, models_by_id[gem_conn["models"][0]], "hi", 32, stream=True)
    )
    assert obs_gem.error == "provider_model_substitution_unverified"
    assert obs_gem.usage is None


def test_shared_clients_weakkey_dict_and_durable_ledger_violations_block_all_dims(
    tmp_path: Path,
) -> None:
    import weakref

    assert isinstance(live_provider._SHARED_CLIENTS, weakref.WeakKeyDictionary)

    store = Store(f"sqlite:///{tmp_path / 'viol_dims.db'}")
    m = _sample_model()
    rid = "req-viol-all"
    store.create(rid, "h", {})
    ledger = DurableBudgetLedger(
        ComputeBudget(
            max_cost_usd=Decimal("1.00"),
            max_total_tokens=2000,
            max_model_calls=4,
            max_verification_calls=4,
            max_tool_calls=4,
        ),
        store,
        rid,
    )
    p = Plan(
        model_id=m.id,
        tier="small",
        estimated_input_tokens=50,
        max_output_tokens=50,
        reserved_tokens=100,
        reserved_micro_usd=20,
        reason="a1",
    )
    assert ledger.reserve(f"{rid}:a1", p)
    ledger.settle(f"{rid}:a1", Usage(input_tokens=100, output_tokens=100, reported_cost_micro_usd=20), m)
    assert ledger.snapshot().usage_status == "actual_exceeded_reservation"
    assert ledger.reserve_verification() is False
    assert ledger.reserve_tool(1) is False

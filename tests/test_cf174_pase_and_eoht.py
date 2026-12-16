"""Unit tests for CF-174: multi-provider cache normalization, PASE, and EOHT."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.live_provider import (
    _normalized_anthropic_usage,
    _normalized_gemini_usage,
    normalized_usage,
)
from computeflow.planner import (
    billed_cost,
    estimate_cost,
    max_input_rate,
    plan,
    profile,
    with_billed_cost,
)
from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger
from computeflow.stateful_reservation import (
    WaveBranchSpec,
    apply_observational_tightening,
    calibrate_follower_plan,
    compute_observational_bound,
    execute_prefix_wave,
    extract_shared_prefix,
    plan_wave_schedule,
)
from computeflow.storage import Store


def _anthropic_model() -> ModelDescriptor:
    return ModelDescriptor(
        id="claude-sonnet-test",
        provider="anthropic",
        tier="large",
        context_limit=200_000,
        output_limit=8_192,
        input_micro_usd_per_1k=3_000,
        cached_input_micro_usd_per_1k=300,
        cache_write_micro_usd_per_1k=3_750,
        extended_cache_write_micro_usd_per_1k=6_000,
        output_micro_usd_per_1k=15_000,
        price_snapshot_id="test-2026-12-14",
        synthetic=False,
    )


def _openai_luna_model() -> ModelDescriptor:
    return ModelDescriptor(
        id="gpt-6-luna-test",
        provider="openai",
        tier="medium",
        context_limit=128_000,
        output_limit=8_192,
        input_micro_usd_per_1k=750,
        cached_input_micro_usd_per_1k=125,
        cache_write_micro_usd_per_1k=1_250,
        output_micro_usd_per_1k=4_500,
        price_snapshot_id="test-2026-12-14",
        synthetic=False,
    )


def test_extended_cache_write_pricing_and_normalization() -> None:
    model = _anthropic_model()
    assert max_input_rate(model) == 6_000
    # Pre-dispatch reservation bounds even 100% 1-hour extended cache writes.
    est = estimate_cost(model, input_tokens=10_000, output_tokens=500)
    assert est == 60_000 + 7_500

    # Anthropic raw usage with 1h extended cache creation + cached reads.
    raw_anth = {
        "input_tokens": 200,
        "output_tokens": 100,
        "cache_creation_input_tokens": 5_000,
        "cache_read_input_tokens": 4_800,
        "cache_creation": {
            "ephemeral_5m_input_tokens": 1_000,
            "ephemeral_1h_input_tokens": 4_000,
        },
    }
    u_anth = _normalized_anthropic_usage(raw_anth)
    assert u_anth is not None
    assert u_anth.input_tokens == 10_000
    assert u_anth.cached_input_tokens == 4_800
    assert u_anth.cache_write_tokens == 1_000
    assert u_anth.extended_cache_write_tokens == 4_000

    cost_anth = billed_cost(model, u_anth)
    # 200*3.0 + 4800*0.3 + 1000*3.75 + 4000*6.0 = 600 + 1440 + 3750 + 24000 = 29790 micro-USD
    # plus 100*15.0 = 1500 micro-USD => 31290 micro-USD <= 67500 reserved.
    assert cost_anth == 31_290
    assert cost_anth <= est

    # Gemini cachedContentTokenCount preservation.
    u_gem = _normalized_gemini_usage(
        {
            "promptTokenCount": 8_000,
            "candidatesTokenCount": 120,
            "thoughtsTokenCount": 30,
            "cachedContentTokenCount": 7_500,
        }
    )
    assert u_gem is not None
    assert u_gem.input_tokens == 8_000
    assert u_gem.output_tokens == 150
    assert u_gem.reasoning_tokens == 30
    assert u_gem.cached_input_tokens == 7_500

    # OpenAI nested 12h cache_write_12h_tokens normalization.
    u_oai = normalized_usage(
        {
            "prompt_tokens": 6_000,
            "completion_tokens": 80,
            "total_tokens": 6_080,
            "prompt_tokens_details": {
                "cached_tokens": 1_000,
                "cache_write_tokens": 4_500,
                "cache_write_12h_tokens": 3_000,
            },
        }
    )
    assert u_oai is not None
    assert u_oai.cached_input_tokens == 1_000
    assert u_oai.cache_write_tokens == 1_500
    assert u_oai.extended_cache_write_tokens == 3_000


def test_eoht_three_stage_lattice_and_late_class_reconciliation(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{tmp_path / 'eoht.db'}")
    model = _openai_luna_model()
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.060000"),
        max_total_tokens=40_000,
        max_model_calls=4,
    )
    ledger = ResearchWorkflowLedger(
        budget, store, "req-eoht-1", policy="budgeted_continuation"
    )

    long_prompt = ("Annual Financial Report Section:\n" + ("Revenue grew 12.4% YoY. " * 600)) + "\nQ1?"
    prof = profile(long_prompt)
    p1 = plan(prof, budget, (model,), output_allowance=1_500)
    assert p1 is not None
    assert ledger.reserve("act-1", p1)

    # Settle with missing usage (Stage 1 -> uncertain holding full r_pre).
    ledger.settle("act-1", None, model)
    snap_pre = ledger.snapshot()
    assert snap_pre.reserved_tokens == p1.reserved_tokens
    assert snap_pre.reserved_micro_usd == p1.reserved_micro_usd
    assert snap_pre.usage_status == "unknown"

    # Stage 2: EOHT ratchets output hold down immediately upon receiving 36-byte completed JSON.
    obs_text = '{"metric":"revenue_growth","val":12.4}'
    bound, receipt = apply_observational_tightening(
        ledger,
        "act-1",
        p1,
        model,
        termination_mode="completed_missing_usage",
        observed_output_text=obs_text,
        reasoning_cap_tokens=0,
    )
    assert bound.bounded_output_tokens == len(obs_text.encode("utf-8")) + 8
    assert receipt["released_tokens"] > 1_400
    assert receipt["released_micro_usd"] > 6_000
    assert receipt["accounting_identity_exact"] is True
    assert receipt["held_within_budget_strict"] is True

    # Stream-aborted bound adds drain-tail cushion ceil(v_max * drain_s).
    abort_bound = compute_observational_bound(
        p1,
        model,
        termination_mode="stream_aborted",
        observed_output_text=obs_text,
        max_decode_tokens_per_s=240.0,
        stream_drain_window_s=0.5,
    )
    assert abort_bound.drain_tail_tokens == 120
    assert abort_bound.bounded_output_tokens == bound.bounded_output_tokens + 120

    # Timeout with no response retains 100% of r_pre.
    timeout_bound = compute_observational_bound(
        p1,
        model,
        termination_mode="timeout_no_response",
        observed_output_text="",
    )
    assert timeout_bound.tightened_tokens == p1.reserved_tokens
    assert timeout_bound.tightened_micro_usd == p1.reserved_micro_usd

    # Stage 3: Late billing export arrives with cached_input_tokens; reconciles cleanly below r_obs.
    late_usage = Usage(
        input_tokens=3_920,
        output_tokens=14,
        cached_input_tokens=3_840,
        cache_write_tokens=0,
    )
    rec = ledger.reconcile_uncertain("act-1", late_usage, model)
    assert rec["exceeded_reservation"] is False
    assert rec["usage_status_after"] == "known"
    expected_cost = with_billed_cost(model, late_usage).reported_cost_micro_usd
    snap_post = ledger.snapshot()
    assert snap_post.consumed_tokens == 3_934
    assert snap_post.consumed_micro_usd == expected_cost
    assert snap_post.reserved_micro_usd == expected_cost
    assert all(chk.accounting_identity_exact for chk in ledger.invariant_checks)


def test_pase_collateral_budget_rescue_and_zero_overrun_under_cold_misses(
    tmp_path: Path,
) -> None:
    model = _openai_luna_model()
    shared_doc = (
        "FORM 10-K CONSOLIDATED FINANCIAL STATEMENTS\n"
        + ("Operating income, deferred tax assets, and lease liabilities table row.\n" * 240)
        + "\n---\n"
    )
    suffixes = [
        "Branch 1: Extract operating income.",
        "Branch 2: Extract deferred tax assets and valuation allowance.",
        "Branch 3: Extract current and non-current lease liabilities.",
        "Branch 4: Reconcile total operating lease commitments across 2025-2029.",
    ]
    prompts = [shared_doc + s for s in suffixes]
    decomp = extract_shared_prefix(prompts, min_prefix_bytes=3072)
    assert decomp.chunk_aligned is True
    assert decomp.leader_index == 0
    assert decomp.shared_prefix_utf8_bytes >= 16_000

    wide_budget = ComputeBudget(
        max_cost_usd=Decimal("0.200000"),
        max_total_tokens=120_000,
        max_model_calls=8,
    )
    initial_plans = [
        plan(profile(p), wide_budget, (model,), output_allowance=256) for p in prompts
    ]
    assert all(p is not None for p in initial_plans)
    stateless_tok = sum(p.reserved_tokens for p in initial_plans if p is not None)
    assert stateless_tok > 68_000

    # Set tight budget cap of 24,000 tokens and $0.040: stateless parallel wave needs >68,000 tokens
    # (admitting only 1 of 4 branches), whereas actual 4-branch consumption is ~18,000 tokens.
    tight_budget = ComputeBudget(
        max_cost_usd=Decimal("0.040000"),
        max_total_tokens=24_000,
        max_model_calls=6,
    )

    def _make_specs(tag: str) -> list[WaveBranchSpec]:
        return [
            WaveBranchSpec(
                branch_id=f"b{i}",
                action_id=f"{tag}-b{i}",
                prompt=prompts[i],
                initial_plan=initial_plans[i],  # type: ignore[arg-type]
                estimated_latency_ms=1_200,
            )
            for i in range(4)
        ]

    # Adversarial cold-miss dispatcher: even Wave-2 followers get 0 cached reads and 95% cache writes!
    async def _adversarial_cold_dispatch(spec: WaveBranchSpec, used_plan: Plan):
        suffix_tokens = (len(spec.prompt) - len(shared_doc)) // 3
        true_in = 4_250 + suffix_tokens
        u = Usage(
            input_tokens=true_in,
            output_tokens=64,
            cached_input_tokens=0,
            cache_write_tokens=4_224,
        )
        assert u.total_tokens <= used_plan.reserved_tokens
        return u, '{"ok":true}', "known_usage", 0.0

    # 1. Stateless parallel execution starves (only 1 of 4 branches admitted).
    store_stateless = Store(f"sqlite:///{tmp_path / 'stateless.db'}")
    ledger_stateless = ResearchWorkflowLedger(
        tight_budget, store_stateless, "req-stateless", policy="budgeted_continuation"
    )
    rep_stateless = asyncio.run(
        execute_prefix_wave(
            ledger_stateless,
            _make_specs("stateless"),
            model,
            _adversarial_cold_dispatch,
            enable_pase=False,
            enable_eoht=False,
        )
    )
    assert rep_stateless.admitted_count == 1
    assert rep_stateless.completed_count == 1

    # 2. PASE stages Wave-1 leader -> Wave-2 calibrated followers, rescuing 4/4 branches
    # with zero overruns even under 0% cache hits!
    store_pase = Store(f"sqlite:///{tmp_path / 'pase.db'}")
    ledger_pase = ResearchWorkflowLedger(
        tight_budget, store_pase, "req-pase", policy="budgeted_continuation"
    )
    rep_pase = asyncio.run(
        execute_prefix_wave(
            ledger_pase,
            _make_specs("pase"),
            model,
            _adversarial_cold_dispatch,
            enable_pase=True,
            enable_eoht=True,
        )
    )
    assert rep_pase.schedule.staged is True
    assert rep_pase.schedule.staging_reason == "collateral_budget_rescue"
    assert rep_pase.admitted_count == 4
    assert rep_pase.completed_count == 4
    assert rep_pase.actual_peak_held_tokens <= 24_000
    compression = rep_pase.stateless_peak_tokens / rep_pase.actual_peak_held_tokens
    assert compression > 3.4
    snap_pase = ledger_pase.snapshot()
    assert snap_pase.violations == []
    assert all(chk.held_within_budget_strict for chk in ledger_pase.invariant_checks)


def test_pase_schedule_latency_constraint_and_pinned_cache_calibration() -> None:
    model = _anthropic_model()
    shared = ("SYSTEM POLICY AND SCHEMA\n" + ("Clause detail line with definitions.\n" * 120)) + "\n"
    prompts = [shared + "Task A", shared + "Task B with extra constraint"]
    wide_budget = ComputeBudget(
        max_cost_usd=Decimal("0.500000"),
        max_total_tokens=100_000,
        max_model_calls=4,
    )
    plans = [plan(profile(p), wide_budget, (model,), output_allowance=200) for p in prompts]
    specs = [
        WaveBranchSpec(
            branch_id=f"s{i}",
            action_id=f"act-{i}",
            prompt=prompts[i],
            initial_plan=plans[i],  # type: ignore[arg-type]
            estimated_latency_ms=2_000,
        )
        for i in range(2)
    ]

    # Ample headroom and 5000 ms latency budget -> stages for cache-stampede avoidance.
    sched_ok, decomp = plan_wave_schedule(
        specs,
        model,
        remaining_token_headroom=80_000,
        remaining_micro_usd_headroom=400_000,
        remaining_latency_ms=5_000,
    )
    assert sched_ok.staged is True
    assert sched_ok.staging_reason == "cache_stampede_avoidance"

    # Tight 2500 ms latency budget (< 2000 + 2000 = 4000 ms) -> dispatches in parallel.
    sched_tight_lat, _ = plan_wave_schedule(
        specs,
        model,
        remaining_token_headroom=80_000,
        remaining_micro_usd_headroom=400_000,
        remaining_latency_ms=2_500,
    )
    assert sched_tight_lat.staged is False
    assert sched_tight_lat.staging_reason == "latency_constrained_parallel"

    # Contractual pinned cache handle compresses USD collateral further than max-class calibration.
    cal_max_class = calibrate_follower_plan(
        specs[1].initial_plan,
        model,
        leader_settled_input_tokens=1_150,
        follower_suffix=decomp.suffixes[1],
        contractual_pinned_prefix_tokens=0,
    )
    cal_pinned = calibrate_follower_plan(
        specs[1].initial_plan,
        model,
        leader_settled_input_tokens=1_150,
        follower_suffix=decomp.suffixes[1],
        contractual_pinned_prefix_tokens=1_100,
    )
    assert cal_pinned.reserved_tokens == cal_max_class.reserved_tokens
    assert cal_pinned.reserved_micro_usd < cal_max_class.reserved_micro_usd

    # EOHT preserves pinned-cache input pricing r_in^pre while tightening output slack (Eq. 8).
    pinned_obs = compute_observational_bound(
        cal_pinned,
        model,
        termination_mode="completed_missing_usage",
        observed_output_text='{"ok":1}',
        contractual_pinned_prefix_tokens=1_100,
    )
    assert pinned_obs.tightened_micro_usd < cal_pinned.reserved_micro_usd

    with pytest.raises(ValueError):
        calibrate_follower_plan(
            specs[1].initial_plan,
            model,
            leader_settled_input_tokens=0,
            follower_suffix="x",
        )

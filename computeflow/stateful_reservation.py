"""Stateful reservation compression and post-execution observational hold tightening (CF-174).

Implements two complementary budget-control mechanisms over ``ResearchWorkflowLedger``:

1. **PASE (Prefix-Coalesced Wave Scheduling & Leader-Calibrated Reservation)**:
   Eliminates parallel prompt-cache write stampedes and stateless byte-envelope collateral
   inflation across sibling DAG branches sharing a long UTF-8 prefix ``P``.
   - Elects the shortest-suffix sibling ``a_{i*}`` as Wave-1 write leader.
   - Stages Wave 1 -> Wave 2 automatically whenever either (a) simultaneous stateless
     reservations would exceed remaining budget headroom (collateral budget rescue), or
     (b) the target model declares prompt-cache billing classes and remaining latency budget
     permits two sub-waves (cache-stampede avoidance).
   - Once ``a_{i*}`` settles with known provider ``input_tokens``, calibrates every Wave-2
     follower's input token bound via BPE boundary-safe prefix transfer:
         n_in_cal(a_i) = min(n_in_pre(a_i), n_in(a_{i*}) + |S_i|_utf8 + delta_bdy),
     pricing input at ``max_input_rate(model)`` by default so zero-overrun safety holds even
     when best-effort provider replicas miss the cache (0% hit rate), while supporting explicit
     contractual pinned-cache handles when a verified server cache object is bound.

2. **EOHT (Three-Stage Post-Execution Observational Hold Tightening)**:
   Replaces binary ``r_pre -> {u_rec, full r_pre}`` uncertain holds with a monotone three-stage
   epistemic liability lattice ``r_pre(a) >= r_obs(a | omega) >= u_rec(a)``. At call termination,
   when usage telemetry is missing or an SSE stream is preempted/disconnected, tightens the
   retained uncertain hold immediately using observed UTF-8 response bytes, hidden-reasoning
   caps, and bounded server-side disconnect drain lag.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import ceil
from typing import Any, Literal

from computeflow.contracts import ModelDescriptor, Plan, Usage
from computeflow.planner import estimate_cost, max_input_rate, with_billed_cost
from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger

TerminationMode = Literal[
    "completed_missing_usage",
    "stream_aborted",
    "timeout_no_response",
]

SPECIAL_TOKEN_MARKERS: tuple[str, ...] = ("<|", "|>", "<think>", "</think>", "[INST]", "[/INST]")


@dataclass(frozen=True)
class SharedPrefixDecomposition:
    """UTF-8 prefix/suffix decomposition aligned to a pre-tokenizer chunk boundary."""

    shared_prefix: str
    shared_prefix_utf8_bytes: int
    suffixes: tuple[str, ...]
    suffix_utf8_bytes: tuple[int, ...]
    leader_index: int
    chunk_aligned: bool


@dataclass(frozen=True)
class WaveBranchSpec:
    """Single branch in a parallel wave targeting a shared model."""

    branch_id: str
    action_id: str
    prompt: str
    initial_plan: Plan
    estimated_latency_ms: int = 0
    contractual_pinned_prefix_tokens: int = 0


@dataclass(frozen=True)
class WaveSchedule:
    """Two-stage or single-stage execution schedule produced by PASE."""

    staged: bool
    staging_reason: Literal[
        "collateral_budget_rescue",
        "cache_stampede_avoidance",
        "prefix_below_threshold",
        "latency_constrained_parallel",
        "single_branch",
    ]
    leader_index: int
    wave1_indices: tuple[int, ...]
    wave2_indices: tuple[int, ...]
    prefix_utf8_bytes: int
    stateless_parallel_tokens: int
    stateless_parallel_micro_usd: int


@dataclass(frozen=True)
class BranchExecutionOutcome:
    """Execution receipt for a single branch dispatched under PASE / EOHT."""

    branch_id: str
    action_id: str
    wave_number: int
    admitted: bool
    reserved_plan: Plan
    usage: Usage | None
    output_text: str
    termination_mode: TerminationMode | Literal["known_usage", "denied_before_dispatch"]
    stream_drain_window_s: float = 0.0
    observational_tightening: dict[str, Any] | None = None
    calibrated_from_leader: bool = False


@dataclass(frozen=True)
class WaveExecutionReport:
    """Aggregate accounting and collateral metrics for a PASE wave execution."""

    schedule: WaveSchedule
    outcomes: tuple[BranchExecutionOutcome, ...]
    stateless_peak_tokens: int
    stateless_peak_micro_usd: int
    actual_peak_held_tokens: int
    actual_peak_held_micro_usd: int
    final_held_tokens: int
    final_held_micro_usd: int
    leader_settled_input_tokens: int | None
    admitted_count: int
    completed_count: int


@dataclass(frozen=True)
class ObservationalBound:
    """Stage-2 certified post-execution upper bound r_obs(a | omega)."""

    termination_mode: TerminationMode
    observed_output_utf8_bytes: int
    estimated_input_tokens: int
    bounded_output_tokens: int
    tightened_tokens: int
    tightened_micro_usd: int
    drain_tail_tokens: int
    reasoning_cap_tokens: int


def _longest_common_prefix(strings: tuple[str, ...]) -> str:
    if not strings:
        return ""
    shortest = min(strings, key=len)
    for idx, ch in enumerate(shortest):
        for other in strings:
            if other[idx] != ch:
                return shortest[:idx]
    return shortest


def extract_shared_prefix(
    prompts: tuple[str, ...] | list[str],
    *,
    min_prefix_bytes: int = 3072,
) -> SharedPrefixDecomposition:
    """Extract a boundary-aligned shared UTF-8 prefix across sibling prompts.

    Trims the raw character LCP back to the last canonical pre-tokenizer boundary
    (newline or ASCII whitespace followed by a non-whitespace character) when doing
    so keeps at least ``min_prefix_bytes`` UTF-8 bytes, preventing mid-word BPE splits.
    """
    prompt_tuple = tuple(prompts)
    if not prompt_tuple:
        raise ValueError("extract_shared_prefix requires at least one prompt")
    if len(prompt_tuple) == 1:
        b_len = len(prompt_tuple[0].encode("utf-8"))
        return SharedPrefixDecomposition(
            shared_prefix="",
            shared_prefix_utf8_bytes=0,
            suffixes=prompt_tuple,
            suffix_utf8_bytes=(b_len,),
            leader_index=0,
            chunk_aligned=True,
        )

    raw_lcp = _longest_common_prefix(prompt_tuple)
    raw_bytes = len(raw_lcp.encode("utf-8"))
    if raw_bytes < min_prefix_bytes:
        suffix_bytes = tuple(len(p.encode("utf-8")) for p in prompt_tuple)
        leader_idx = min(range(len(prompt_tuple)), key=lambda i: (suffix_bytes[i], i))
        return SharedPrefixDecomposition(
            shared_prefix="",
            shared_prefix_utf8_bytes=0,
            suffixes=prompt_tuple,
            suffix_utf8_bytes=suffix_bytes,
            leader_index=leader_idx,
            chunk_aligned=False,
        )

    aligned_lcp = raw_lcp
    chunk_aligned = False
    # Prefer cutting immediately after a newline, else after a space/tab boundary.
    nl_pos = raw_lcp.rfind("\n")
    if nl_pos >= 0:
        candidate = raw_lcp[: nl_pos + 1]
        if len(candidate.encode("utf-8")) >= min_prefix_bytes:
            aligned_lcp = candidate
            chunk_aligned = True
    if not chunk_aligned:
        for pos in range(len(raw_lcp) - 1, -1, -1):
            if raw_lcp[pos] in (" ", "\t"):
                candidate = raw_lcp[: pos + 1]
                if len(candidate.encode("utf-8")) >= min_prefix_bytes:
                    aligned_lcp = candidate
                    chunk_aligned = True
                break

    prefix_len = len(aligned_lcp)
    prefix_bytes = len(aligned_lcp.encode("utf-8"))
    suffixes = tuple(p[prefix_len:] for p in prompt_tuple)
    suffix_bytes = tuple(len(s.encode("utf-8")) for s in suffixes)
    leader_idx = min(range(len(prompt_tuple)), key=lambda i: (suffix_bytes[i], i))
    return SharedPrefixDecomposition(
        shared_prefix=aligned_lcp,
        shared_prefix_utf8_bytes=prefix_bytes,
        suffixes=suffixes,
        suffix_utf8_bytes=suffix_bytes,
        leader_index=leader_idx,
        chunk_aligned=chunk_aligned,
    )


def _estimate_pinned_cost(
    model: ModelDescriptor,
    calibrated_input_tokens: int,
    output_tokens: int,
    contractual_pinned_prefix_tokens: int,
) -> int:
    """Upper-bound cost when a server-verified cache handle pins ``n_pinned`` read tokens."""
    if contractual_pinned_prefix_tokens <= 0 or model.cached_input_micro_usd_per_1k is None:
        return estimate_cost(model, calibrated_input_tokens, output_tokens)
    pinned = min(calibrated_input_tokens, contractual_pinned_prefix_tokens)
    unpinned = calibrated_input_tokens - pinned
    input_nano = (
        pinned * model.cached_input_micro_usd_per_1k + unpinned * max_input_rate(model)
    )
    return (input_nano + 999) // 1000 + (
        output_tokens * model.output_micro_usd_per_1k + 999
    ) // 1000


def calibrate_follower_plan(
    follower_plan: Plan,
    model: ModelDescriptor,
    *,
    leader_settled_input_tokens: int,
    follower_suffix: str,
    boundary_margin_tokens: int = 16,
    chunk_aligned: bool = True,
    contractual_pinned_prefix_tokens: int = 0,
) -> Plan:
    """Calibrate a Wave-2 follower's pre-dispatch Plan from Wave-1 leader actual input tokens.

    Theorem 1a (Token Safety):
        For fixed model framing/tools and x_i = P || S_i, byte-fallback BPE tokenization
        satisfies n_in(a_i) <= n_in(a_{i*}) + |S_i|_utf8 + delta_bdy, where delta_bdy >= 16
        absorbs cross-boundary BPE merge perturbations (and doubled to >= 32 if P was not
        whitespace/newline chunk-aligned or if S_i contains special-token marker substrings).

    Theorem 1b (Billing-Class Safety):
        By default (contractual_pinned_prefix_tokens == 0), calibrated input tokens are priced
        at max_input_rate(model), guaranteeing zero cost overrun even if 100% of Wave-2
        followers experience best-effort replica cache misses or cache-write surcharges.
    """
    if leader_settled_input_tokens < 1:
        raise ValueError("leader_settled_input_tokens must be >= 1")
    if boundary_margin_tokens < 0:
        raise ValueError("boundary_margin_tokens must be >= 0")

    suffix_bytes = len(follower_suffix.encode("utf-8"))
    margin = boundary_margin_tokens if chunk_aligned else max(32, 2 * boundary_margin_tokens)
    if any(marker in follower_suffix for marker in SPECIAL_TOKEN_MARKERS):
        margin += 16

    calibrated_in = min(
        follower_plan.estimated_input_tokens,
        leader_settled_input_tokens + suffix_bytes + margin,
    )
    if calibrated_in >= follower_plan.estimated_input_tokens and contractual_pinned_prefix_tokens <= 0:
        return follower_plan

    reserved_tokens = calibrated_in + follower_plan.max_output_tokens
    reserved_micro_usd = _estimate_pinned_cost(
        model,
        calibrated_in,
        follower_plan.max_output_tokens,
        contractual_pinned_prefix_tokens=contractual_pinned_prefix_tokens,
    )
    reserved_micro_usd = min(follower_plan.reserved_micro_usd, reserved_micro_usd)
    return follower_plan.model_copy(
        update={
            "estimated_input_tokens": calibrated_in,
            "reserved_tokens": reserved_tokens,
            "reserved_micro_usd": reserved_micro_usd,
            "estimate_status": (
                "pase_leader_calibrated_pinned_cache_v1"
                if contractual_pinned_prefix_tokens > 0
                else "pase_leader_calibrated_max_class_v1"
            ),
            "reason": f"{follower_plan.reason};pase_calibrated",
        }
    )


def plan_wave_schedule(
    branches: tuple[WaveBranchSpec, ...] | list[WaveBranchSpec],
    model: ModelDescriptor,
    *,
    remaining_token_headroom: int | None,
    remaining_micro_usd_headroom: int | None,
    remaining_latency_ms: int | None = None,
    min_prefix_bytes: int = 3072,
) -> tuple[WaveSchedule, SharedPrefixDecomposition]:
    """Decide whether to coalesce a parallel wave into Wave-1 leader + Wave-2 followers."""
    branch_tuple = tuple(branches)
    if not branch_tuple:
        raise ValueError("plan_wave_schedule requires at least one branch")

    decomp = extract_shared_prefix(
        [b.prompt for b in branch_tuple], min_prefix_bytes=min_prefix_bytes
    )
    total_tok = sum(b.initial_plan.reserved_tokens for b in branch_tuple)
    total_usd = sum(b.initial_plan.reserved_micro_usd for b in branch_tuple)

    if len(branch_tuple) == 1:
        return (
            WaveSchedule(
                staged=False,
                staging_reason="single_branch",
                leader_index=0,
                wave1_indices=(0,),
                wave2_indices=(),
                prefix_utf8_bytes=decomp.shared_prefix_utf8_bytes,
                stateless_parallel_tokens=total_tok,
                stateless_parallel_micro_usd=total_usd,
            ),
            decomp,
        )

    if decomp.shared_prefix_utf8_bytes < min_prefix_bytes:
        all_idx = tuple(range(len(branch_tuple)))
        return (
            WaveSchedule(
                staged=False,
                staging_reason="prefix_below_threshold",
                leader_index=decomp.leader_index,
                wave1_indices=all_idx,
                wave2_indices=(),
                prefix_utf8_bytes=0,
                stateless_parallel_tokens=total_tok,
                stateless_parallel_micro_usd=total_usd,
            ),
            decomp,
        )

    exceeds_tokens = (
        remaining_token_headroom is not None and total_tok > remaining_token_headroom
    )
    exceeds_usd = (
        remaining_micro_usd_headroom is not None and total_usd > remaining_micro_usd_headroom
    )
    leader_idx = decomp.leader_index
    followers = tuple(i for i in range(len(branch_tuple)) if i != leader_idx)

    # Reason 1: Collateral Budget Rescue (simultaneous cold reservations do not fit).
    if exceeds_tokens or exceeds_usd:
        return (
            WaveSchedule(
                staged=True,
                staging_reason="collateral_budget_rescue",
                leader_index=leader_idx,
                wave1_indices=(leader_idx,),
                wave2_indices=followers,
                prefix_utf8_bytes=decomp.shared_prefix_utf8_bytes,
                stateless_parallel_tokens=total_tok,
                stateless_parallel_micro_usd=total_usd,
            ),
            decomp,
        )

    # Reason 2: Cache-Stampede Avoidance when cache billing classes exist and latency permits.
    has_cache_classes = (
        model.cached_input_micro_usd_per_1k is not None
        or model.cache_write_micro_usd_per_1k is not None
        or model.extended_cache_write_micro_usd_per_1k is not None
    )
    leader_lat = branch_tuple[leader_idx].estimated_latency_ms
    max_follower_lat = max((branch_tuple[i].estimated_latency_ms for i in followers), default=0)
    two_wave_lat = leader_lat + max_follower_lat
    latency_permits = (
        remaining_latency_ms is None
        or two_wave_lat == 0
        or two_wave_lat <= remaining_latency_ms
    )
    if has_cache_classes and latency_permits:
        return (
            WaveSchedule(
                staged=True,
                staging_reason="cache_stampede_avoidance",
                leader_index=leader_idx,
                wave1_indices=(leader_idx,),
                wave2_indices=followers,
                prefix_utf8_bytes=decomp.shared_prefix_utf8_bytes,
                stateless_parallel_tokens=total_tok,
                stateless_parallel_micro_usd=total_usd,
            ),
            decomp,
        )

    all_idx = tuple(range(len(branch_tuple)))
    return (
        WaveSchedule(
            staged=False,
            staging_reason="latency_constrained_parallel",
            leader_index=leader_idx,
            wave1_indices=all_idx,
            wave2_indices=(),
            prefix_utf8_bytes=decomp.shared_prefix_utf8_bytes,
            stateless_parallel_tokens=total_tok,
            stateless_parallel_micro_usd=total_usd,
        ),
        decomp,
    )


def compute_observational_bound(
    plan: Plan,
    model: ModelDescriptor,
    *,
    termination_mode: TerminationMode,
    observed_output_text: str,
    reasoning_cap_tokens: int = 0,
    max_decode_tokens_per_s: float = 250.0,
    stream_drain_window_s: float = 0.5,
    eos_framing_margin_tokens: int = 8,
    calibrated_input_tokens: int | None = None,
    contractual_pinned_prefix_tokens: int = 0,
) -> ObservationalBound:
    """Compute Stage-2 certified post-execution upper bound r_obs(a | omega).

    Theorem 2 (Monotone Epistemic Liability Lattice):
        Under Proposition 2 input-cost soundness (u_in^rec(a) <= r_in^pre(a)), byte-fallback
        BPE tokenization, and bounded post-disconnect server drain lag (cf. Zhang & Wang,
        arXiv:2611.08684), actual upstream consumption satisfies
            u_rec(a) <= r_obs(a | omega) <= r_pre(a)
        across all three transport termination modes, with cost bound
            r_cost^obs(a | omega) = r_in^pre(a) + ceil(n_out^obs(a | omega) * p_out / 1000).
    """
    if reasoning_cap_tokens < 0 or eos_framing_margin_tokens < 0:
        raise ValueError("Token safety margins must be nonnegative")
    if max_decode_tokens_per_s < 0 or stream_drain_window_s < 0:
        raise ValueError("Decode velocity and drain window must be nonnegative")

    obs_bytes = len(observed_output_text.encode("utf-8"))
    est_in = plan.estimated_input_tokens
    if calibrated_input_tokens is not None and calibrated_input_tokens > 0:
        est_in = min(est_in, calibrated_input_tokens)

    if termination_mode == "timeout_no_response":
        bounded_out = plan.max_output_tokens
        drain_tokens = 0
    elif termination_mode == "completed_missing_usage":
        drain_tokens = 0
        bounded_out = min(
            plan.max_output_tokens,
            obs_bytes + eos_framing_margin_tokens + reasoning_cap_tokens,
        )
    elif termination_mode == "stream_aborted":
        drain_tokens = ceil(max_decode_tokens_per_s * stream_drain_window_s)
        bounded_out = min(
            plan.max_output_tokens,
            obs_bytes + eos_framing_margin_tokens + reasoning_cap_tokens + drain_tokens,
        )
    else:
        raise ValueError(f"Unsupported termination_mode: {termination_mode!r}")

    tightened_tokens = min(plan.reserved_tokens, max(1, est_in + bounded_out))
    tightened_usd = min(
        plan.reserved_micro_usd,
        _estimate_pinned_cost(
            model,
            est_in,
            bounded_out,
            contractual_pinned_prefix_tokens=contractual_pinned_prefix_tokens,
        ),
    )
    return ObservationalBound(
        termination_mode=termination_mode,
        observed_output_utf8_bytes=obs_bytes,
        estimated_input_tokens=est_in,
        bounded_output_tokens=bounded_out,
        tightened_tokens=tightened_tokens,
        tightened_micro_usd=tightened_usd,
        drain_tail_tokens=drain_tokens,
        reasoning_cap_tokens=reasoning_cap_tokens,
    )


def apply_observational_tightening(
    ledger: ResearchWorkflowLedger,
    action_id: str,
    plan: Plan,
    model: ModelDescriptor,
    *,
    termination_mode: TerminationMode,
    observed_output_text: str,
    reasoning_cap_tokens: int = 0,
    max_decode_tokens_per_s: float = 250.0,
    stream_drain_window_s: float = 0.5,
    eos_framing_margin_tokens: int = 8,
    calibrated_input_tokens: int | None = None,
    contractual_pinned_prefix_tokens: int = 0,
) -> tuple[ObservationalBound, dict[str, Any]]:
    """Compute Stage-2 observational bound and atomically tighten an uncertain ledger hold."""
    bound = compute_observational_bound(
        plan,
        model,
        termination_mode=termination_mode,
        observed_output_text=observed_output_text,
        reasoning_cap_tokens=reasoning_cap_tokens,
        max_decode_tokens_per_s=max_decode_tokens_per_s,
        stream_drain_window_s=stream_drain_window_s,
        eos_framing_margin_tokens=eos_framing_margin_tokens,
        calibrated_input_tokens=calibrated_input_tokens,
        contractual_pinned_prefix_tokens=contractual_pinned_prefix_tokens,
    )
    receipt = ledger.tighten_uncertain_hold(
        action_id,
        bound.tightened_tokens,
        bound.tightened_micro_usd,
        reason_suffix=f"eoht_{termination_mode}",
    )
    return bound, receipt


DispatchResult = tuple[Usage | None, str, TerminationMode | Literal["known_usage"], float]
BranchDispatcher = Callable[[WaveBranchSpec, Plan], Awaitable[DispatchResult]]


async def execute_prefix_wave(
    ledger: ResearchWorkflowLedger,
    branches: tuple[WaveBranchSpec, ...] | list[WaveBranchSpec],
    model: ModelDescriptor,
    dispatch_fn: BranchDispatcher,
    *,
    enable_pase: bool = True,
    enable_staging_only: bool = False,
    enable_eoht: bool = True,
    min_prefix_bytes: int = 3072,
    boundary_margin_tokens: int = 16,
    reasoning_cap_tokens: int = 0,
    max_decode_tokens_per_s: float = 250.0,
    default_stream_drain_window_s: float = 0.5,
    remaining_latency_ms: int | None = None,
) -> WaveExecutionReport:
    """Execute a parallel branch wave over ``ResearchWorkflowLedger`` using PASE and EOHT."""
    branch_tuple = tuple(branches)
    snap0 = ledger.snapshot()
    rem_tok = (
        ledger.budget.max_total_tokens - snap0.reserved_tokens
        if ledger.budget.max_total_tokens is not None
        else None
    )
    rem_usd = (
        int(ledger.budget.max_cost_usd * 1_000_000) - snap0.reserved_micro_usd
        if ledger.budget.max_cost_usd is not None
        else None
    )

    if enable_pase or enable_staging_only:
        schedule, decomp = plan_wave_schedule(
            branch_tuple,
            model,
            remaining_token_headroom=rem_tok,
            remaining_micro_usd_headroom=rem_usd,
            remaining_latency_ms=remaining_latency_ms,
            min_prefix_bytes=min_prefix_bytes,
        )
    else:
        decomp = extract_shared_prefix(
            [b.prompt for b in branch_tuple], min_prefix_bytes=min_prefix_bytes
        )
        total_tok = sum(b.initial_plan.reserved_tokens for b in branch_tuple)
        total_usd = sum(b.initial_plan.reserved_micro_usd for b in branch_tuple)
        schedule = WaveSchedule(
            staged=False,
            staging_reason="latency_constrained_parallel",
            leader_index=decomp.leader_index,
            wave1_indices=tuple(range(len(branch_tuple))),
            wave2_indices=(),
            prefix_utf8_bytes=decomp.shared_prefix_utf8_bytes,
            stateless_parallel_tokens=total_tok,
            stateless_parallel_micro_usd=total_usd,
        )

    peak_tok = snap0.reserved_tokens
    peak_usd = snap0.reserved_micro_usd
    outcomes_by_idx: dict[int, BranchExecutionOutcome] = {}
    leader_settled_in: int | None = None

    def _record_peak() -> None:
        nonlocal peak_tok, peak_usd
        snap = ledger.snapshot()
        peak_tok = max(peak_tok, int(snap.reserved_tokens))
        peak_usd = max(peak_usd, int(snap.reserved_micro_usd))

    async def _run_subwave(
        indices: tuple[int, ...],
        wave_num: int,
        plans_for_idx: dict[int, tuple[Plan, bool]],
    ) -> None:
        admitted_indices: list[int] = []
        for idx in indices:
            spec = branch_tuple[idx]
            plan_to_use, calibrated = plans_for_idx[idx]
            ok = ledger.reserve(
                spec.action_id,
                plan_to_use,
                estimated_latency_ms=spec.estimated_latency_ms,
            )
            _record_peak()
            if ok:
                admitted_indices.append(idx)
            else:
                outcomes_by_idx[idx] = BranchExecutionOutcome(
                    branch_id=spec.branch_id,
                    action_id=spec.action_id,
                    wave_number=wave_num,
                    admitted=False,
                    reserved_plan=plan_to_use,
                    usage=None,
                    output_text="",
                    termination_mode="denied_before_dispatch",
                    calibrated_from_leader=calibrated,
                )

        if not admitted_indices:
            return

        results = await asyncio.gather(
            *(dispatch_fn(branch_tuple[idx], plans_for_idx[idx][0]) for idx in admitted_indices)
        )
        for idx, (raw_usage, text, term_mode, drain_s) in zip(
            admitted_indices, results, strict=True
        ):
            spec = branch_tuple[idx]
            plan_used, calibrated = plans_for_idx[idx]
            priced_usage = with_billed_cost(model, raw_usage) if raw_usage is not None else None
            ledger.settle(spec.action_id, priced_usage, model)
            _record_peak()

            tighten_receipt: dict[str, Any] | None = None
            effective_mode: TerminationMode | Literal["known_usage"] = "known_usage"
            if priced_usage is None or not priced_usage.known:
                effective_mode = (
                    "completed_missing_usage"
                    if term_mode == "known_usage"
                    else term_mode
                )
                if enable_eoht:
                    _, tighten_receipt = apply_observational_tightening(
                        ledger,
                        spec.action_id,
                        plan_used,
                        model,
                        termination_mode=effective_mode,
                        observed_output_text=text,
                        reasoning_cap_tokens=reasoning_cap_tokens,
                        max_decode_tokens_per_s=max_decode_tokens_per_s,
                        stream_drain_window_s=(
                            drain_s if drain_s > 0 else default_stream_drain_window_s
                        ),
                        contractual_pinned_prefix_tokens=(
                            spec.contractual_pinned_prefix_tokens
                            if (calibrated or spec.contractual_pinned_prefix_tokens > 0)
                            else 0
                        ),
                    )
                    _record_peak()

            outcomes_by_idx[idx] = BranchExecutionOutcome(
                branch_id=spec.branch_id,
                action_id=spec.action_id,
                wave_number=wave_num,
                admitted=True,
                reserved_plan=plan_used,
                usage=priced_usage,
                output_text=text,
                termination_mode=effective_mode,
                stream_drain_window_s=drain_s,
                observational_tightening=tighten_receipt,
                calibrated_from_leader=calibrated,
            )

    wave1_plans = {idx: (branch_tuple[idx].initial_plan, False) for idx in schedule.wave1_indices}
    await _run_subwave(schedule.wave1_indices, 1, wave1_plans)

    if schedule.staged and schedule.wave2_indices:
        leader_outcome = outcomes_by_idx[schedule.leader_index]
        if (
            enable_pase
            and leader_outcome.admitted
            and leader_outcome.usage is not None
            and leader_outcome.usage.known
        ):
            leader_settled_in = leader_outcome.usage.input_tokens

        wave2_plans: dict[int, tuple[Plan, bool]] = {}
        for idx in schedule.wave2_indices:
            spec = branch_tuple[idx]
            if leader_settled_in is not None:
                cal_plan = calibrate_follower_plan(
                    spec.initial_plan,
                    model,
                    leader_settled_input_tokens=leader_settled_in,
                    follower_suffix=decomp.suffixes[idx],
                    boundary_margin_tokens=boundary_margin_tokens,
                    chunk_aligned=decomp.chunk_aligned,
                    contractual_pinned_prefix_tokens=spec.contractual_pinned_prefix_tokens,
                )
                wave2_plans[idx] = (
                    cal_plan,
                    cal_plan.reserved_tokens < spec.initial_plan.reserved_tokens
                    or cal_plan.reserved_micro_usd < spec.initial_plan.reserved_micro_usd,
                )
            else:
                wave2_plans[idx] = (spec.initial_plan, False)
        await _run_subwave(schedule.wave2_indices, 2, wave2_plans)

    snap_end = ledger.snapshot()
    ordered_outcomes = tuple(outcomes_by_idx[i] for i in range(len(branch_tuple)))
    admitted_count = sum(1 for o in ordered_outcomes if o.admitted)
    completed_count = sum(
        1
        for o in ordered_outcomes
        if o.admitted
        and (
            (o.usage is not None and o.usage.known)
            or o.termination_mode == "completed_missing_usage"
        )
    )
    return WaveExecutionReport(
        schedule=schedule,
        outcomes=ordered_outcomes,
        stateless_peak_tokens=snap0.reserved_tokens + schedule.stateless_parallel_tokens,
        stateless_peak_micro_usd=snap0.reserved_micro_usd + schedule.stateless_parallel_micro_usd,
        actual_peak_held_tokens=peak_tok,
        actual_peak_held_micro_usd=peak_usd,
        final_held_tokens=int(snap_end.reserved_tokens),
        final_held_micro_usd=int(snap_end.reserved_micro_usd),
        leader_settled_input_tokens=leader_settled_in,
        admitted_count=admitted_count,
        completed_count=completed_count,
    )

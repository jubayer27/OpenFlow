"""CF-175 R1: Repaired Common-Random-Numbers late-usage study with EOHT (virtual clock, real WorkflowProxy).

Repairs three experimental defects identified in CF-165 R0 while evaluating Stage-2
Post-Execution Observational Hold Tightening (`observational_continuation` / EOHT):

1. **Strict Dispatch-Indexed Common Random Numbers (CRN)**:
   Fault records are pre-generated per `(condition, task, trial, dispatch_idx)` before execution.
   HTTP 402 hold denials never consume or advance `dispatch_idx`, guaranteeing that every arm
   encounters identical upstream draws on its k-th admitted call and preventing retry-induced
   RNG desynchronization.
2. **Arm-Independent Fixed Prompt Byte Geometry**:
   Prompts use fixed-width `f"{dispatch_idx:04d}|" + filler` independent of workflow/arm IDs,
   so every arm and the calibration probe share identical true and reserved token counts.
3. **Two Realistic Missing-Usage Transport Modes**:
   When a call omits trusted usage metadata (`p_unknown`), 50% are `completed_missing_usage`
   (HTTP 200 completed response text observed without a `usage` object) and 50% are
   `stream_aborted` (mid-stream disconnect after partial output bytes plus a bounded server-side
   post-disconnect drain tail, returning HTTP 502 and requiring a step retry).

Arms:
- `instant_usage`: oracle; true usage is settled immediately on every call.
- `naive_zero`: unsafe baseline; missing usage is booked as zero tokens.
- `global_halt`: fail-closed workflow halt while any reservation remains uncertain.
- `halt_lease`: `global_halt` plus an operator lease settling holds older than `lease_s` at `r_pre`.
- `budgeted_continuation`: static-hold continuation; uncertain calls retain full `r_pre`.
- `observational_continuation`: OpenFlow EOHT; uncertain calls atomically ratchet `r_pre -> r_obs`
  at call termination using observed UTF-8 response bytes and bounded drain-tail cushions.
"""

from __future__ import annotations

import asyncio
import math
import random
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from computeflow.contracts import ModelDescriptor, Plan, Usage
from computeflow.policies import ensure_defaults
from computeflow.provider import ProviderObservation
from computeflow.stateful_reservation import TerminationMode, apply_observational_tightening
from computeflow.storage import ReservationRow, Store
from computeflow.workflow_proxy import WorkflowProxy

ARMS = (
    "instant_usage",
    "naive_zero",
    "global_halt",
    "halt_lease",
    "budgeted_continuation",
    "observational_continuation",
)

MODEL = ModelDescriptor(
    id="sim:model-r1",
    provider="sim",
    provider_model_id="sim-model-r1",
    tier="small",
    context_limit=32768,
    output_limit=2048,
    input_micro_usd_per_1k=0,
    output_micro_usd_per_1k=0,
    price_snapshot_id="cf175-sim-r1",
    synthetic=True,
)


@dataclass(frozen=True)
class ConditionR1:
    name: str
    p_unknown: float
    delay_lo_s: float
    delay_hi_s: float
    p_lost: float = 0.0
    p_stream_abort_given_unknown: float = 0.50


@dataclass(frozen=True)
class SimConfigR1:
    tasks: int = 40
    trials: int = 8
    steps: int = 8
    max_tokens: int = 700
    prompt_chars: int = 2400
    clean_out_lo: int = 40
    clean_out_hi: int = 120
    abort_out_lo: int = 20
    abort_out_hi: int = 55
    server_drain_max_tokens: int = 35
    eoht_max_decode_tok_per_s: float = 200.0
    eoht_drain_window_s: float = 0.25
    bytes_per_output_token: int = 3
    call_latency_s: float = 2.0
    backoff_s: float = 5.0
    deadline_s: float = 300.0
    lease_s: float = 30.0
    budget_reservations: float = 9.0
    tight_multiple: float = 1.25
    regimes: tuple[str, ...] = ("loose", "tight")
    max_model_calls: int = 14
    seed: int = 175
    conditions: tuple[ConditionR1, ...] = (
        ConditionR1("p10_d1-60", 0.10, 1.0, 60.0, 0.0),
        ConditionR1("p10_d1-60_lost20", 0.10, 1.0, 60.0, 0.20),
        ConditionR1("p15_d180-600_lost10", 0.15, 180.0, 600.0, 0.10),
        ConditionR1("p25_d180-600_lost10", 0.25, 180.0, 600.0, 0.10),
    )


@dataclass
class TrialResultR1:
    success: bool = False
    failure: str | None = None
    steps_done: int = 0
    elapsed_s: float = 0.0
    idle_hold_s: float = 0.0
    denials: int = 0
    false_denials: int = 0
    unknown_events: int = 0
    completed_unknown_events: int = 0
    aborted_unknown_events: int = 0
    eoht_released_tokens: int = 0
    late_reconcile_violations: int = 0
    true_tokens: int = 0
    cap_tokens: int = 0
    over_cap: bool = False
    calls: int = 0


@dataclass(frozen=True)
class _DispatchFault:
    unknown: bool
    termination_mode: TerminationMode
    lost: bool
    delay_s: float
    visible_output_tokens: int
    server_drain_tokens: int

    @property
    def true_output_tokens(self) -> int:
        return self.visible_output_tokens + self.server_drain_tokens


@dataclass
class _UpstreamR1:
    active_fault: _DispatchFault | None = None
    naive: bool = False
    instant: bool = False
    bytes_per_output_token: int = 3
    last_observed_wire_text: str = ""

    async def __call__(self, model, messages, max_tokens, tools, tool_choice, stream, preempt):
        fault = self.active_fault
        if fault is None:
            raise RuntimeError("Upstream invoked without an active pre-generated CRN fault")
        prompt_str = str(messages[-1].content)
        in_tokens = int(len(prompt_str) / 3.2)
        wire_text = "a" * (fault.visible_output_tokens * self.bytes_per_output_token)
        self.last_observed_wire_text = wire_text
        true_usage = Usage(
            input_tokens=in_tokens,
            output_tokens=fault.true_output_tokens,
            reported_cost_micro_usd=0,
        )
        if not fault.unknown:
            return ProviderObservation(
                wire_text,
                true_usage,
                "stop",
                reported_model_id=model.provider_model_id,
            )

        zero_usage = Usage(input_tokens=0, output_tokens=0, reported_cost_micro_usd=0)
        booked = zero_usage if self.naive else true_usage if self.instant else None
        if fault.termination_mode == "completed_missing_usage":
            # Valid HTTP 200 completion body arrived, but the provider omitted `usage`.
            return ProviderObservation(
                wire_text,
                booked,
                "stop",
                "provider_missing_usage_metadata" if booked is None else None,
                reported_model_id=model.provider_model_id,
            )
        # Mid-stream SSE disconnect: partial wire bytes were observed, answer is incomplete (502).
        return ProviderObservation(
            None,
            booked,
            "error",
            "stream_interrupted_missing_usage",
        )


def _pregenerate_fault_tape(
    seed: int,
    cond_name: str,
    task: int,
    trial: int,
    cond: ConditionR1,
    cfg: SimConfigR1,
) -> tuple[_DispatchFault, ...]:
    rng = random.Random(f"cf175-r1|{seed}|{cond_name}|{task}|{trial}")
    tape: list[_DispatchFault] = []
    for _ in range(cfg.max_model_calls + 4):
        is_unk = rng.random() < cond.p_unknown
        is_abort = is_unk and (rng.random() < cond.p_stream_abort_given_unknown)
        is_lost = rng.random() < cond.p_lost
        delay_s = rng.uniform(cond.delay_lo_s, cond.delay_hi_s)
        clean_out = rng.randint(cfg.clean_out_lo, cfg.clean_out_hi)
        abort_out = rng.randint(cfg.abort_out_lo, cfg.abort_out_hi)
        drain_tok = rng.randint(0, cfg.server_drain_max_tokens)
        if not is_unk:
            tape.append(
                _DispatchFault(
                    unknown=False,
                    termination_mode="completed_missing_usage",
                    lost=False,
                    delay_s=0.0,
                    visible_output_tokens=clean_out,
                    server_drain_tokens=0,
                )
            )
        elif is_abort:
            tape.append(
                _DispatchFault(
                    unknown=True,
                    termination_mode="stream_aborted",
                    lost=is_lost,
                    delay_s=delay_s,
                    visible_output_tokens=abort_out,
                    server_drain_tokens=drain_tok,
                )
            )
        else:
            tape.append(
                _DispatchFault(
                    unknown=True,
                    termination_mode="completed_missing_usage",
                    lost=is_lost,
                    delay_s=delay_s,
                    visible_output_tokens=clean_out,
                    server_drain_tokens=0,
                )
            )
    return tuple(tape)


def _fixed_prompt(dispatch_idx: int, prompt_chars: int) -> str:
    return f"{dispatch_idx:04d}|" + ("x" * prompt_chars)


async def _run_trial(
    proxy: WorkflowProxy,
    upstream: _UpstreamR1,
    arm: str,
    cfg: SimConfigR1,
    workflow_id: str,
    fault_tape: tuple[_DispatchFault, ...],
    cap_tokens: int,
) -> TrialResultR1:
    res = TrialResultR1(cap_tokens=cap_tokens)
    policy = (
        "budgeted_continuation"
        if arm in ("budgeted_continuation", "observational_continuation")
        else "global_halt"
    )
    headers = {
        "X-OpenFlow-Workflow-Id": workflow_id,
        "X-OpenFlow-Policy": policy,
        "X-OpenFlow-Budget-Tokens": str(cap_tokens),
        "X-OpenFlow-Budget-Calls": str(cfg.max_model_calls),
    }
    t = 0.0
    step = 0
    attempt = 0
    dispatch_idx = 0
    pending: list[tuple[float, str, Usage]] = []
    held_since: dict[str, float] = {}

    while step < cfg.steps:
        if t > cfg.deadline_s:
            res.failure = "deadline"
            break
        for item in sorted(p for p in pending if p[0] <= t):
            pending.remove(item)
            if item[1] in held_since:
                rec = proxy.reconcile_late_usage(
                    workflow_id, item[1], item[2], source="provider_usage_api"
                )
                if rec.get("exceeded_reservation"):
                    res.late_reconcile_violations += 1
                held_since.pop(item[1])
        if arm == "halt_lease":
            for hold_id, since in list(held_since.items()):
                if t - since >= cfg.lease_s:
                    proxy.reconcile_late_usage(
                        workflow_id,
                        hold_id,
                        None,
                        source="operator_attested",
                        settle_at_reservation=True,
                        note="cf175 hold lease expired",
                    )
                    held_since.pop(hold_id)

        action_id = f"{workflow_id}:s{step}:a{attempt}"
        fault = fault_tape[dispatch_idx]
        upstream.active_fault = fault
        prompt_text = _fixed_prompt(dispatch_idx, cfg.prompt_chars)
        true_in_tokens = int(len(prompt_text) / 3.2)

        status, body, _ = await proxy.handle_chat_completions(
            {
                "model": MODEL.provider_model_id,
                "messages": [{"role": "user", "content": prompt_text}],
                "max_tokens": cfg.max_tokens,
            },
            {**headers, "X-OpenFlow-Action-Id": action_id},
        )
        attempt += 1

        if status in (200, 502):
            # Call was admitted and entered upstream transport: advance CRN dispatch_idx.
            dispatch_idx += 1
            res.calls += 1
            true_usage = Usage(
                input_tokens=true_in_tokens,
                output_tokens=fault.true_output_tokens,
                reported_cost_micro_usd=0,
            )
            res.true_tokens += true_usage.total_tokens
            t += cfg.call_latency_s

            if fault.unknown:
                res.unknown_events += 1
                if fault.termination_mode == "completed_missing_usage":
                    res.completed_unknown_events += 1
                else:
                    res.aborted_unknown_events += 1

                if arm not in ("naive_zero", "instant_usage"):
                    held_since[action_id] = t
                    if arm == "observational_continuation":
                        ledger = proxy._ledgers[workflow_id]
                        with Session(proxy.store.engine) as session:
                            r_row = session.get(ReservationRow, action_id)
                            if r_row is None:
                                raise RuntimeError(f"Missing reservation row for {action_id}")
                            plan_used = Plan.model_validate_json(r_row.plan_json)
                        _, receipt = apply_observational_tightening(
                            ledger,
                            action_id,
                            plan_used,
                            MODEL,
                            termination_mode=fault.termination_mode,
                            observed_output_text=upstream.last_observed_wire_text,
                            reasoning_cap_tokens=0,
                            max_decode_tokens_per_s=cfg.eoht_max_decode_tok_per_s,
                            stream_drain_window_s=cfg.eoht_drain_window_s,
                        )
                        res.eoht_released_tokens += int(receipt["released_tokens"])
                    if not fault.lost:
                        pending.append((t + fault.delay_s, action_id, true_usage))

            if status == 200:
                step += 1
            continue

        if status in (402, 429):
            err, info = body["error"], body["openflow"]
            res.denials += 1
            requested = info.get("requested_tokens")
            if (
                err["denial_kind"] == "hold"
                and requested is not None
                and res.true_tokens + requested <= cap_tokens
                and info["model_calls"] < cfg.max_model_calls
            ):
                res.false_denials += 1
            if err["denial_kind"] != "hold":
                res.failure = f"denied_{err['denial_kind']}"
                break
            t += cfg.backoff_s
            res.idle_hold_s += cfg.backoff_s
            continue

        res.failure = f"http_{status}"
        break

    # Audit any remaining pending reconciliations after completion to confirm zero EOHT violations.
    for _, hold_id, true_usage in pending:
        if hold_id in held_since:
            rec = proxy.reconcile_late_usage(
                workflow_id, hold_id, true_usage, source="provider_invoice"
            )
            if rec.get("exceeded_reservation"):
                res.late_reconcile_violations += 1
            held_since.pop(hold_id)

    res.steps_done = step
    res.elapsed_s = t
    res.over_cap = res.true_tokens > cap_tokens
    res.success = (
        step == cfg.steps
        and res.failure is None
        and not res.over_cap
        and res.late_reconcile_violations == 0
    )
    if step == cfg.steps and res.over_cap and res.failure is None:
        res.failure = "over_cap"
    return res


def pass_hat_k(successes: int, trials: int, k: int) -> float:
    """Unbiased pass^k estimator: C(successes, k) / C(trials, k)."""
    if k > trials:
        raise ValueError("k exceeds trials")
    return math.comb(successes, k) / math.comb(trials, k)


async def _run_cell(
    arm: str, cond: ConditionR1, cfg: SimConfigR1, root: Path, regime: str
) -> list[list[TrialResultR1]]:
    store = Store(f"sqlite:///{root / f'{regime}-{arm}-{cond.name}.db'}")
    ensure_defaults(store)
    upstream = _UpstreamR1(
        naive=arm == "naive_zero",
        instant=arm == "instant_usage",
        bytes_per_output_token=cfg.bytes_per_output_token,
    )
    proxy = WorkflowProxy(
        store,
        upstream=upstream,
        models=(MODEL,),
        state_db_path=root / f"{regime}-{arm}-{cond.name}.state.db",
    )

    probe_id = "probe:r1:0"
    upstream.active_fault = _DispatchFault(
        unknown=False,
        termination_mode="completed_missing_usage",
        lost=False,
        delay_s=0.0,
        visible_output_tokens=cfg.clean_out_lo,
        server_drain_tokens=0,
    )
    probe_prompt = _fixed_prompt(0, cfg.prompt_chars)
    _, body, _ = await proxy.handle_chat_completions(
        {
            "model": MODEL.provider_model_id,
            "messages": [{"role": "user", "content": probe_prompt}],
            "max_tokens": cfg.max_tokens,
        },
        {
            "X-OpenFlow-Workflow-Id": f"probe-{arm}-{cond.name}",
            "X-OpenFlow-Budget-Tokens": "100000",
            "X-OpenFlow-Action-Id": probe_id,
        },
    )
    with Session(store.engine) as session:
        row = session.get(ReservationRow, probe_id)
        if row is None:
            raise RuntimeError(f"probe was not reserved: {body}")
        reservation = Plan.model_validate_json(row.plan_json).reserved_tokens

    if regime == "loose":
        cap = int(cfg.budget_reservations * reservation)
    else:
        true_in = int(len(probe_prompt) / 3.2)
        mean_out = (cfg.clean_out_lo + cfg.clean_out_hi) / 2.0
        cap = int(cfg.tight_multiple * cfg.steps * (true_in + mean_out))

    out: list[list[TrialResultR1]] = []
    for task in range(cfg.tasks):
        row_results: list[TrialResultR1] = []
        for trial in range(cfg.trials):
            fault_tape = _pregenerate_fault_tape(cfg.seed, cond.name, task, trial, cond, cfg)
            wf = f"{regime}-{arm}-{cond.name}-t{task}-r{trial}"
            row_results.append(
                await _run_trial(proxy, upstream, arm, cfg, wf, fault_tape, cap)
            )
        out.append(row_results)
    return out


def summarize_r1(results: list[list[TrialResultR1]], cfg: SimConfigR1) -> dict:
    flat = [r for row in results for r in row]
    n = len(flat)
    total_time = sum(r.elapsed_s for r in flat)
    failures: dict[str, int] = {}
    for r in flat:
        if r.failure:
            failures[r.failure] = failures.get(r.failure, 0) + 1
    ks = [k for k in (1, 2, 4, 8) if k <= cfg.trials]
    return {
        "trials": n,
        "cap_tokens": flat[0].cap_tokens if flat else 0,
        "success_rate": round(sum(r.success for r in flat) / n, 4),
        "pass_hat_k": {
            str(k): round(
                sum(pass_hat_k(sum(r.success for r in row), cfg.trials, k) for row in results)
                / len(results),
                4,
            )
            for k in ks
        },
        "over_cap_rate": round(sum(r.over_cap for r in flat) / n, 4),
        "mean_over_cap_tokens": round(
            sum(max(0, r.true_tokens - r.cap_tokens) for r in flat) / n, 1
        ),
        "late_reconcile_violations": sum(r.late_reconcile_violations for r in flat),
        "denials_per_trial": round(sum(r.denials for r in flat) / n, 3),
        "false_denial_rate": round(
            sum(r.false_denials for r in flat) / max(1, sum(r.denials for r in flat)), 4
        ),
        "idle_hold_fraction": round(sum(r.idle_hold_s for r in flat) / max(1e-9, total_time), 4),
        "mean_elapsed_s": round(total_time / n, 1),
        "unknown_events_per_trial": round(sum(r.unknown_events for r in flat) / n, 3),
        "completed_unknown_per_trial": round(
            sum(r.completed_unknown_events for r in flat) / n, 3
        ),
        "aborted_unknown_per_trial": round(
            sum(r.aborted_unknown_events for r in flat) / n, 3
        ),
        "mean_eoht_released_tokens": round(
            sum(r.eoht_released_tokens for r in flat) / n, 1
        ),
        "failures": dict(sorted(failures.items())),
    }


def run_r1(cfg: SimConfigR1 | None = None) -> dict:
    cfg = cfg or SimConfigR1()
    report: dict = {"config": asdict(cfg), "cells": {}}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for regime in cfg.regimes:
            for cond in cfg.conditions:
                for arm in ARMS:
                    results = asyncio.run(_run_cell(arm, cond, cfg, root, regime))
                    report["cells"][f"{regime}/{cond.name}/{arm}"] = summarize_r1(results, cfg)
    return report

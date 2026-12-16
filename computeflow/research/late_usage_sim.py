"""CF-165: late provider-usage study through the real WorkflowProxy on a virtual clock.

Each simulated agent runs a fixed multi-step task through `WorkflowProxy` with a fake
upstream. Some calls lose their usage metadata; the true usage then arrives through the
real `reconcile_late_usage` path after a delay (or never). Time is virtual: the proxy and
ledger are real, only the provider and the clock are simulated, so results describe the
control logic, not any provider's latency.

Arms
- instant_usage: reference; a failed call's true usage is reported at once (no late usage).
- naive_zero: a failed call's missing usage is booked as zero (common practice).
- global_halt: the proxy's Global Halt policy; a hold blocks the workflow until reconciled.
- budgeted_continuation: holds count at their reservation and the workflow continues.
- halt_lease: Global Halt plus a hold lease; a hold older than `lease_s` is settled at its
  reservation via the operator release path (never weakens the cap), unblocking the agent.
"""

from __future__ import annotations

import asyncio
import math
import random
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from computeflow.contracts import ModelDescriptor, Plan, Usage
from computeflow.policies import ensure_defaults
from computeflow.provider import ProviderObservation
from computeflow.storage import ReservationRow, Store
from computeflow.workflow_proxy import WorkflowProxy

ARMS = ("instant_usage", "naive_zero", "global_halt", "budgeted_continuation", "halt_lease")
MODEL = ModelDescriptor(
    id="sim:model",
    provider="sim",
    provider_model_id="sim-model",
    tier="small",
    context_limit=32768,
    output_limit=1024,
    input_micro_usd_per_1k=0,
    output_micro_usd_per_1k=0,
    price_snapshot_id="cf165-sim",
    synthetic=True,
)


@dataclass(frozen=True)
class Condition:
    name: str
    p_unknown: float
    delay_lo_s: float
    delay_hi_s: float
    p_lost: float = 0.0


@dataclass(frozen=True)
class SimConfig:
    tasks: int = 40
    trials: int = 8
    steps: int = 8
    max_tokens: int = 300
    prompt_chars: int = 1200
    call_latency_s: float = 2.0
    backoff_s: float = 5.0
    deadline_s: float = 300.0
    lease_s: float = 30.0
    # Two budget regimes: "loose" caps tokens at this many first-call reservations;
    # "tight" caps at tight_multiple x the expected true usage of a fault-free task.
    budget_reservations: float = 9.0
    tight_multiple: float = 1.15
    regimes: tuple[str, ...] = ("loose", "tight")
    max_model_calls: int = 12
    seed: int = 165
    conditions: tuple[Condition, ...] = (
        Condition("p10_d1-10", 0.10, 1, 10),
        Condition("p10_d1-60", 0.10, 1, 60),
        Condition("p10_d1-60_lost20", 0.10, 1, 60, 0.20),
        Condition("p25_d1-60", 0.25, 1, 60),
    )


@dataclass
class TrialResult:
    success: bool = False
    failure: str | None = None
    steps_done: int = 0
    elapsed_s: float = 0.0
    idle_hold_s: float = 0.0
    denials: int = 0
    false_denials: int = 0
    unknown_events: int = 0
    true_tokens: int = 0
    cap_tokens: int = 0
    over_cap: bool = False
    calls: int = 0


@dataclass
class _Fault:
    unknown: bool
    lost: bool
    delay_s: float
    output_tokens: int


@dataclass
class _Upstream:
    faults: dict[str, _Fault] = field(default_factory=dict)
    naive: bool = False
    instant: bool = False

    async def __call__(self, model, messages, max_tokens, tools, tool_choice, stream, preempt):
        tag = str(messages[-1].content).split("|", 1)[0]
        fault = self.faults[tag]
        in_tokens = len(str(messages[-1].content)) // 4
        if fault.unknown:
            # The call failed without usage (e.g. a cut stream): the answer is lost either way.
            # naive_zero books it as zero tokens; the controlled arms keep it unknown.
            zero = Usage(input_tokens=0, output_tokens=0, reported_cost_micro_usd=0)
            true = Usage(
                input_tokens=in_tokens,
                output_tokens=fault.output_tokens,
                reported_cost_micro_usd=0,
            )
            booked = zero if self.naive else true if self.instant else None
            return ProviderObservation(None, booked, "error", "provider_missing_usage_metadata")
        return ProviderObservation(
            "ok",
            Usage(
                input_tokens=in_tokens, output_tokens=fault.output_tokens, reported_cost_micro_usd=0
            ),
            "stop",
            reported_model_id=model.provider_model_id,
        )


def _fault(rng: random.Random, cond: Condition, cfg: SimConfig) -> _Fault:
    return _Fault(
        unknown=rng.random() < cond.p_unknown,
        lost=rng.random() < cond.p_lost,
        delay_s=rng.uniform(cond.delay_lo_s, cond.delay_hi_s),
        output_tokens=rng.randint(cfg.max_tokens // 5, cfg.max_tokens),
    )


async def _run_trial(
    proxy: WorkflowProxy,
    upstream: _Upstream,
    arm: str,
    cond: Condition,
    cfg: SimConfig,
    workflow_id: str,
    rng: random.Random,
    cap_tokens: int,
) -> TrialResult:
    res = TrialResult(cap_tokens=cap_tokens)
    policy = "budgeted_continuation" if arm == "budgeted_continuation" else "global_halt"
    headers = {
        "X-OpenFlow-Workflow-Id": workflow_id,
        "X-OpenFlow-Policy": policy,
        "X-OpenFlow-Budget-Tokens": str(cap_tokens),
        "X-OpenFlow-Budget-Calls": str(cfg.max_model_calls),
    }
    t = 0.0
    step = attempt = 0
    pending: list[tuple[float, str, Usage]] = []  # (arrival, action_id, true usage)
    held_since: dict[str, float] = {}
    filler = "x" * cfg.prompt_chars
    while step < cfg.steps:
        if t > cfg.deadline_s:
            res.failure = "deadline"
            break
        for item in sorted(p for p in pending if p[0] <= t):
            pending.remove(item)
            if item[1] in held_since:
                proxy.reconcile_late_usage(
                    workflow_id, item[1], item[2], source="provider_usage_api"
                )
                held_since.pop(item[1])
        if arm == "halt_lease":
            for action_id, since in list(held_since.items()):
                if t - since >= cfg.lease_s:
                    proxy.reconcile_late_usage(
                        workflow_id,
                        action_id,
                        None,
                        source="operator_attested",
                        settle_at_reservation=True,
                        note="cf165 hold lease expired",
                    )
                    held_since.pop(action_id)
        action_id = f"{workflow_id}:s{step}:a{attempt}"
        tag = action_id
        upstream.faults[tag] = _fault(rng, cond, cfg)
        status, body, _ = await proxy.handle_chat_completions(
            {
                "model": MODEL.provider_model_id,
                "messages": [{"role": "user", "content": f"{tag}|{filler}"}],
                "max_tokens": cfg.max_tokens,
            },
            {**headers, "X-OpenFlow-Action-Id": action_id},
        )
        attempt += 1
        if status == 200:
            fault = upstream.faults[tag]
            res.calls += 1
            res.true_tokens += len(f"{tag}|{filler}") // 4 + fault.output_tokens
            res.unknown_events += fault.unknown
            t += cfg.call_latency_s
            step += 1
            continue
        if status == 502:
            fault = upstream.faults[tag]
            res.calls += 1
            res.unknown_events += 1
            true_usage = Usage(
                input_tokens=len(f"{tag}|{filler}") // 4,
                output_tokens=fault.output_tokens,
                reported_cost_micro_usd=0,
            )
            res.true_tokens += true_usage.total_tokens
            t += cfg.call_latency_s
            if arm in ("naive_zero", "instant_usage"):
                continue  # already booked (as zero or as true usage): nothing is held
            held_since[action_id] = t
            if not fault.lost:
                pending.append((t + fault.delay_s, action_id, true_usage))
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
    res.steps_done = step
    res.elapsed_s = t
    res.over_cap = res.true_tokens > cap_tokens
    res.success = step == cfg.steps and res.failure is None and not res.over_cap
    if step == cfg.steps and res.over_cap and res.failure is None:
        res.failure = "over_cap"
    return res


def pass_hat_k(successes: int, trials: int, k: int) -> float:
    """Unbiased pass^k: probability that k i.i.d. trials of a task all succeed."""
    if k > trials:
        raise ValueError("k exceeds trials")
    return math.comb(successes, k) / math.comb(trials, k)


async def _run_cell(
    arm: str, cond: Condition, cfg: SimConfig, root: Path, regime: str
) -> list[list[TrialResult]]:
    store = Store(f"sqlite:///{root / f'{regime}-{arm}-{cond.name}.db'}")
    ensure_defaults(store)
    upstream = _Upstream(naive=arm == "naive_zero", instant=arm == "instant_usage")
    proxy = WorkflowProxy(
        store,
        upstream=upstream,
        models=(MODEL,),
        state_db_path=root / f"{regime}-{arm}-{cond.name}.state.db",
    )
    # Reservation of one call, measured through the proxy itself (no faults on this probe).
    probe = "probe:0"
    upstream.faults[probe] = _Fault(False, False, 0.0, 1)
    _, body, _ = await proxy.handle_chat_completions(
        {
            "model": MODEL.provider_model_id,
            "messages": [{"role": "user", "content": f"{probe}|{'x' * cfg.prompt_chars}"}],
            "max_tokens": cfg.max_tokens,
        },
        {
            "X-OpenFlow-Workflow-Id": f"probe-{arm}-{cond.name}",
            "X-OpenFlow-Budget-Tokens": "100000",
            "X-OpenFlow-Action-Id": probe,
        },
    )
    with Session(store.engine) as session:
        row = session.get(ReservationRow, probe)
        if row is None:
            raise RuntimeError(f"probe was not reserved: {body}")
        reservation = Plan.model_validate_json(row.plan_json).reserved_tokens
    if regime == "loose":
        cap = int(cfg.budget_reservations * reservation)
    else:
        per_call = (cfg.prompt_chars + 40) // 4 + (cfg.max_tokens // 5 + cfg.max_tokens) / 2
        cap = int(cfg.tight_multiple * cfg.steps * per_call)
    out: list[list[TrialResult]] = []
    for task in range(cfg.tasks):
        row = []
        for trial in range(cfg.trials):
            # Same fault stream for every arm at a given (condition, task, trial).
            rng = random.Random(f"{cfg.seed}|{cond.name}|{task}|{trial}")
            wf = f"{regime}-{arm}-{cond.name}-t{task}-r{trial}"
            row.append(await _run_trial(proxy, upstream, arm, cond, cfg, wf, rng, cap))
        out.append(row)
    return out


def summarize(results: list[list[TrialResult]], cfg: SimConfig) -> dict:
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
        "denials_per_trial": round(sum(r.denials for r in flat) / n, 3),
        "false_denial_rate": round(
            sum(r.false_denials for r in flat) / max(1, sum(r.denials for r in flat)), 4
        ),
        "idle_hold_fraction": round(sum(r.idle_hold_s for r in flat) / max(1e-9, total_time), 4),
        "mean_elapsed_s": round(total_time / n, 1),
        "unknown_events_per_trial": round(sum(r.unknown_events for r in flat) / n, 3),
        "failures": dict(sorted(failures.items())),
    }


def run(cfg: SimConfig | None = None) -> dict:
    cfg = cfg or SimConfig()
    report: dict = {"config": asdict(cfg), "cells": {}}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for regime in cfg.regimes:
            for cond in cfg.conditions:
                for arm in ARMS:
                    results = asyncio.run(_run_cell(arm, cond, cfg, root, regime))
                    report["cells"][f"{regime}/{cond.name}/{arm}"] = summarize(results, cfg)
    return report

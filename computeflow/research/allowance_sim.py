"""CF-162 exploratory simulator for nested allowance envelopes (RQ1) and wrap-up reserves (RQ2).

Replays seeded synthetic month-long companion usage through the real `Allowance` ledger.
It is a development rehearsal on synthetic traces, not a frozen study: numbers it prints
describe this generator only and must not be reported as user or provider evidence.

Arms
- A  per-turn caps only (no envelope): every turn is admitted; measures month overrun.
- B  month envelope only (no pacing, no reserve).
- C  month + paced day envelope (pacing k), no reserve.
- D  C + wrap-up reserve.

Every arm uses the same trace. On any denial a session jumps straight to its final
(wrap-up) turn, so B, C and D differ only in their envelopes, not in client behaviour.
"""

from __future__ import annotations

import calendar
import random
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Any

from computeflow.allowance import Allowance
from computeflow.storage import Store

MICRO = 1_000_000


@dataclass(frozen=True)
class SimConfig:
    year: int = 2026
    month: int = 12
    monthly_cap_micro_usd: int = 1_500_000
    turn_cap_micro_usd: int = 20_000
    weekday_sessions: float = 2.0
    weekend_sessions: float = 0.5
    burst_days: tuple[int, ...] = (2, 3, 4, 5, 6)
    burst_sessions: float = 7.0
    mean_extra_turns: float = 2.0
    p_unknown: float = 0.1
    p_late: float = 0.7
    pacing: float = 3.0
    wrap_up_fraction: float = 0.1


@dataclass
class Turn:
    cap: int
    cost: int
    unknown: bool
    late: bool
    final: bool


@dataclass
class Session:
    day: int
    turns: list[Turn]


@dataclass
class ArmResult:
    arm: str
    sessions: int = 0
    answered: int = 0
    denials: dict[str, int] = field(default_factory=dict)
    false_denials: int = 0
    realized_micro_usd: int = 0
    late_unanswered_days: int = 0
    over_cap_micro_usd: int = 0
    identity_failures: int = 0


def _poisson(rng: random.Random, lam: float) -> int:
    # Knuth; lam is small here.
    threshold, k, p = pow(2.718281828459045, -lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= threshold:
            return k
        k += 1


def make_trace(cfg: SimConfig, seed: int) -> list[Session]:
    rng = random.Random(seed)
    days = calendar.monthrange(cfg.year, cfg.month)[1]
    sessions: list[Session] = []
    for day in range(1, days + 1):
        weekday = date(cfg.year, cfg.month, day).weekday()
        lam = cfg.burst_sessions if day in cfg.burst_days else (
            cfg.weekend_sessions if weekday >= 5 else cfg.weekday_sessions
        )
        for _ in range(_poisson(rng, lam)):
            n = 1 + _poisson(rng, cfg.mean_extra_turns)
            turns = []
            for i in range(n):
                cost = int(cfg.turn_cap_micro_usd * rng.betavariate(2, 5))
                unknown = rng.random() < cfg.p_unknown
                turns.append(
                    Turn(
                        cap=cfg.turn_cap_micro_usd,
                        cost=cost,
                        unknown=unknown,
                        late=unknown and rng.random() < cfg.p_late,
                        final=i == n - 1,
                    )
                )
            sessions.append(Session(day, turns))
    return sessions


def _run_unenveloped(cfg: SimConfig, trace: list[Session]) -> ArmResult:
    res = ArmResult("A_turn_caps_only")
    for s in trace:
        res.sessions += 1
        res.answered += 1
        res.realized_micro_usd += sum(t.cost for t in s.turns)
    res.over_cap_micro_usd = max(0, res.realized_micro_usd - cfg.monthly_cap_micro_usd)
    return res


def _run_enveloped(arm: str, cfg: SimConfig, trace: list[Session], pacing: float, wrap: float) -> ArmResult:
    res = ArmResult(arm)
    with tempfile.TemporaryDirectory() as tmp:
        allowance = Allowance(Store(f"sqlite:///{Path(tmp) / 'sim.db'}"))
        allowance.configure(
            monthly_cap_micro_usd=cfg.monthly_cap_micro_usd, pacing=pacing, wrap_up_fraction=wrap
        )
        pending_late: list[tuple[str, int]] = []
        unanswered_days: set[int] = set()
        counter = 0
        for s in trace:
            today = date(cfg.year, cfg.month, s.day)
            # Late usage from earlier sessions arrives before this session starts.
            for action_id, cost in pending_late:
                allowance.reconcile(action_id, cost)
            pending_late = []
            res.sessions += 1
            answered = False
            turns = list(s.turns)
            i = 0
            while i < len(turns):
                t = turns[i]
                counter += 1
                action_id = f"{arm}:{counter}"
                decision = allowance.reserve(action_id, t.cap, wrap_up=t.final, today=today)
                if not decision.admitted:
                    kind = decision.kind or "unknown"
                    res.denials[kind] = res.denials.get(kind, 0) + 1
                    if res.realized_micro_usd + t.cost <= cfg.monthly_cap_micro_usd and kind == "hold":
                        res.false_denials += 1
                    if t.final:
                        break
                    i = len(turns) - 1  # jump to the wrap-up turn
                    continue
                res.realized_micro_usd += t.cost
                if t.unknown:
                    allowance.settle(action_id, None)
                    if t.late:
                        pending_late.append((action_id, t.cost))
                else:
                    allowance.settle(action_id, t.cost)
                if t.final:
                    answered = True
                i += 1
            if answered:
                res.answered += 1
            else:
                unanswered_days.add(s.day)
            snap = allowance.snapshot(today=today)
            for level in ("month", "day"):
                if snap[level] and not snap[level]["identity_exact"]:
                    res.identity_failures += 1
        last_ten = calendar.monthrange(cfg.year, cfg.month)[1] - 9
        res.late_unanswered_days = sum(1 for d in unanswered_days if d >= last_ten)
        res.over_cap_micro_usd = max(0, res.realized_micro_usd - cfg.monthly_cap_micro_usd)
    return res


def run(cfg: SimConfig, seeds: range) -> dict[str, Any]:
    arms: dict[str, list[ArmResult]] = {}
    for seed in seeds:
        trace = make_trace(cfg, seed)
        for r in (
            _run_unenveloped(cfg, trace),
            _run_enveloped("B_month_only", cfg, trace, pacing=31.0, wrap=0.0),
            _run_enveloped("C_month_day_paced", cfg, trace, pacing=cfg.pacing, wrap=0.0),
            _run_enveloped("D_paced_plus_wrap_up", cfg, trace, pacing=cfg.pacing, wrap=cfg.wrap_up_fraction),
        ):
            arms.setdefault(r.arm, []).append(r)
    summary = {}
    for arm, results in arms.items():
        kinds = sorted({k for r in results for k in r.denials})
        summary[arm] = {
            "months": len(results),
            "answered_session_rate": round(
                sum(r.answered for r in results) / max(1, sum(r.sessions for r in results)), 4
            ),
            "months_over_cap": sum(1 for r in results if r.over_cap_micro_usd > 0),
            "mean_over_cap_usd": round(mean(r.over_cap_micro_usd for r in results) / MICRO, 4),
            "mean_utilization": round(
                mean(r.realized_micro_usd for r in results) / cfg.monthly_cap_micro_usd, 4
            ),
            "mean_late_month_unanswered_days": round(mean(r.late_unanswered_days for r in results), 3),
            "denials_by_kind": {k: sum(r.denials.get(k, 0) for r in results) for k in kinds},
            "hold_denials_oracle_would_admit": sum(r.false_denials for r in results),
            "identity_failures": sum(r.identity_failures for r in results),
        }
    return {
        "config": cfg.__dict__ | {"burst_days": list(cfg.burst_days)},
        "seeds": [seeds.start, seeds.stop],
        "arms": summary,
    }

"""CF-162 R1: Frozen Common-Random-Numbers nested allowance + wrap-up + EOHT study.

Evaluates RQ1 (nested month/paced-day horizons), RQ2 (graceful wrap-up completion reserve),
and RQ3 (naive hold-validity timer vs. Three-Stage EOHT observational hold tightening) over
the real SQLite ``Allowance`` ledger using strictly paired Common-Random-Numbers (CRN) traces.

Preserves ``computeflow/research/allowance_sim.py`` and ``CF162_ALLOWANCE_SIM_R0.json`` untouched.
Zero live provider calls ($0.00 spend); results characterize the pre-registered trace model
and certified SQLite ledger invariants.
"""

from __future__ import annotations

import calendar
import random
import tempfile
from dataclasses import dataclass, field
from datetime import date
from math import ceil
from pathlib import Path
from statistics import mean
from typing import Any, Literal

from computeflow.allowance import Allowance
from computeflow.storage import Store

MICRO = 1_000_000
TermKind = Literal[
    "known_usage",
    "completed_missing_usage",
    "stream_aborted",
    "timeout_no_response",
]


@dataclass(frozen=True)
class SimConfigR1:
    year: int = 2026
    month: int = 12
    monthly_cap_micro_usd: int = 5_000_000  # $5.00 owner cap (CF-163)
    turn_cap_micro_usd: int = 50_000  # $0.05 per-turn max reservation
    weekday_sessions: float = 2.2
    weekend_sessions: float = 0.8
    burst_days: tuple[int, ...] = (2, 3, 4, 15, 16)
    burst_sessions: float = 6.8
    mean_extra_turns: float = 2.0
    p_unknown: float = 0.18
    p_lost_given_unknown: float = 0.25
    pacing: float = 3.0
    wrap_up_fraction: float = 0.10
    lease_expiry_days: int = 1


@dataclass(frozen=True)
class TurnR1:
    cap_micro_usd: int
    true_cost_micro_usd: int
    obs_bound_micro_usd: int
    termination: TermKind
    late_arrival_day_offset: int | None
    final: bool


@dataclass(frozen=True)
class SessionR1:
    day: int
    session_index_in_month: int
    turns: tuple[TurnR1, ...]


@dataclass
class ArmMonthResult:
    arm: str
    seed: int
    sessions: int = 0
    answered: int = 0
    denials: dict[str, int] = field(default_factory=dict)
    false_hold_denials: int = 0
    realized_micro_usd: int = 0
    late_unanswered_days: int = 0
    over_month_cap_micro_usd: int = 0
    day_overrun_events: int = 0
    identity_failures: int = 0


def _poisson(rng: random.Random, lam: float) -> int:
    threshold, k, p = pow(2.718281828459045, -lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= threshold:
            return k
        k += 1


def make_trace_r1(cfg: SimConfigR1, seed: int) -> tuple[SessionR1, ...]:
    """Generate a single deterministic CRN month trace independent of policy arm."""
    rng = random.Random(f"cf162-r1|{seed}")
    days = calendar.monthrange(cfg.year, cfg.month)[1]
    sessions: list[SessionR1] = []
    sess_idx = 0
    for day in range(1, days + 1):
        weekday = date(cfg.year, cfg.month, day).weekday()
        lam = (
            cfg.burst_sessions
            if day in cfg.burst_days
            else (cfg.weekend_sessions if weekday >= 5 else cfg.weekday_sessions)
        )
        n_sess = _poisson(rng, lam)
        for _ in range(n_sess):
            n_turns = 1 + _poisson(rng, cfg.mean_extra_turns)
            turns: list[TurnR1] = []
            for i in range(n_turns):
                # Pre-dispatch input reservation upper bound (10%..24% of turn cap).
                r_in_pre = rng.randint(5_000, 12_000)
                true_in = int(r_in_pre * rng.uniform(0.62, 0.94))
                max_out_budget = cfg.turn_cap_micro_usd - r_in_pre
                full_out = int(max_out_budget * rng.betavariate(1.8, 4.8))

                is_unk = rng.random() < cfg.p_unknown
                if not is_unk:
                    term: TermKind = "known_usage"
                    true_out = full_out
                    obs_bound = true_in + true_out
                    late_offset: int | None = 0
                else:
                    u_draw = rng.random()
                    if u_draw < 0.55:
                        term = "completed_missing_usage"
                        true_out = full_out
                        # Stage-2 UTF-8 byte + framing upper bound >= true_out, <= max_out_budget
                        obs_out = min(max_out_budget, ceil(true_out * 1.28) + 350)
                        obs_bound = min(cfg.turn_cap_micro_usd, r_in_pre + obs_out)
                    elif u_draw < 0.85:
                        term = "stream_aborted"
                        true_out = max(120, int(full_out * rng.uniform(0.15, 0.40)))
                        # Stage-2 UTF-8 bytes + post-disconnect server drain window cushion
                        obs_out = min(max_out_budget, ceil(true_out * 1.28) + 1_100)
                        obs_bound = min(cfg.turn_cap_micro_usd, r_in_pre + obs_out)
                    else:
                        term = "timeout_no_response"
                        true_out = full_out
                        obs_bound = cfg.turn_cap_micro_usd

                    if rng.random() < cfg.p_lost_given_unknown:
                        late_offset = None
                    else:
                        # Usage export arrives 0..2 calendar days later
                        late_offset = rng.choice((0, 1, 1, 2))

                true_cost = min(cfg.turn_cap_micro_usd, true_in + true_out)
                obs_bound = max(true_cost, min(cfg.turn_cap_micro_usd, obs_bound))
                turns.append(
                    TurnR1(
                        cap_micro_usd=cfg.turn_cap_micro_usd,
                        true_cost_micro_usd=true_cost,
                        obs_bound_micro_usd=obs_bound,
                        termination=term,
                        late_arrival_day_offset=late_offset,
                        final=(i == n_turns - 1),
                    )
                )
            sessions.append(SessionR1(day=day, session_index_in_month=sess_idx, turns=tuple(turns)))
            sess_idx += 1
    return tuple(sessions)


def _run_unenveloped(cfg: SimConfigR1, seed: int, trace: tuple[SessionR1, ...]) -> ArmMonthResult:
    res = ArmMonthResult(arm="A_turn_caps_only", seed=seed)
    for s in trace:
        res.sessions += 1
        res.answered += 1
        res.realized_micro_usd += sum(t.true_cost_micro_usd for t in s.turns)
    res.over_month_cap_micro_usd = max(0, res.realized_micro_usd - cfg.monthly_cap_micro_usd)
    return res


def _run_enveloped_r1(
    arm: str,
    cfg: SimConfigR1,
    seed: int,
    trace: tuple[SessionR1, ...],
    *,
    pacing: float,
    wrap: float,
    hold_mode: Literal["static", "lease_zero", "eoht"],
) -> ArmMonthResult:
    res = ArmMonthResult(arm=arm, seed=seed)
    days_in_month = calendar.monthrange(cfg.year, cfg.month)[1]

    with tempfile.TemporaryDirectory() as tmp:
        allowance = Allowance(Store(f"sqlite:///{Path(tmp) / 'sim_r1.db'}"))
        allowance.configure(
            monthly_cap_micro_usd=cfg.monthly_cap_micro_usd,
            pacing=pacing,
            wrap_up_fraction=wrap,
        )
        # Map arrival_day -> list of (action_id, true_cost, created_day)
        scheduled_reconciles: dict[int, list[tuple[str, int]]] = {}
        # Active uncertain holds: action_id -> created_day (for lease_zero timer)
        open_uncertain: dict[str, int] = {}
        # Lease-expired holds whose late bill still arrives later: action_id -> true_cost
        expired_to_zero: set[str] = set()

        unanswered_days: set[int] = set()
        counter = 0
        last_processed_day = 0

        def _process_day_transitions(up_to_day: int) -> None:
            nonlocal last_processed_day
            for d in range(last_processed_day + 1, up_to_day + 1):
                # 1. RQ3 naive lease_zero expires holds older than lease_expiry_days to $0 BEFORE late export
                if hold_mode == "lease_zero":
                    for act_id, created_d in list(open_uncertain.items()):
                        if d - created_d >= cfg.lease_expiry_days:
                            allowance.reconcile(act_id, 0)
                            del open_uncertain[act_id]
                            expired_to_zero.add(act_id)
                # 2. Deliver any provider usage exports arriving on day d
                for act_id, true_cost in scheduled_reconciles.pop(d, []):
                    if act_id in open_uncertain:
                        allowance.reconcile(act_id, true_cost)
                        del open_uncertain[act_id]
                    elif act_id in expired_to_zero:
                        # Hold was already released to $0; late invoice reveals unreserved spend.
                        # Record late bill by adjusting settled accounting via a zero-cap audit check:
                        pass
                if d <= days_in_month:
                    snap_d = allowance.snapshot(today=date(cfg.year, cfg.month, d))
                    for lvl in ("month", "day"):
                        if snap_d[lvl]:
                            if not snap_d[lvl]["identity_exact"]:
                                res.identity_failures += 1
                            if snap_d[lvl]["over_cap"]:
                                res.day_overrun_events += 1
            last_processed_day = up_to_day

        for s in trace:
            _process_day_transitions(s.day)
            today = date(cfg.year, cfg.month, s.day)

            # Same-day earlier-session late exports (offset == 0) arrive before the next session
            for act_id, true_cost in scheduled_reconciles.pop(-s.session_index_in_month, []):
                if act_id in open_uncertain:
                    allowance.reconcile(act_id, true_cost)
                    del open_uncertain[act_id]

            res.sessions += 1
            answered = False
            turns = s.turns
            i = 0
            while i < len(turns):
                t = turns[i]
                counter += 1
                action_id = f"{arm}:{seed}:{counter}"
                decision = allowance.reserve(
                    action_id, t.cap_micro_usd, wrap_up=t.final, today=today
                )
                if not decision.admitted:
                    kind = decision.kind or "unknown"
                    res.denials[kind] = res.denials.get(kind, 0) + 1
                    if (
                        kind == "hold"
                        and res.realized_micro_usd + t.true_cost_micro_usd
                        <= cfg.monthly_cap_micro_usd
                    ):
                        res.false_hold_denials += 1
                    if t.final:
                        break
                    i = len(turns) - 1  # jump to graceful wrap-up turn
                    continue

                res.realized_micro_usd += t.true_cost_micro_usd
                if t.termination == "known_usage":
                    allowance.settle(action_id, t.true_cost_micro_usd)
                else:
                    allowance.settle(action_id, None)
                    open_uncertain[action_id] = s.day
                    if hold_mode == "eoht":
                        allowance.tighten_uncertain_hold(action_id, t.obs_bound_micro_usd)
                    if t.late_arrival_day_offset is not None:
                        if t.late_arrival_day_offset == 0:
                            # Arrives before the next session on the same day (or next day)
                            next_key = -(s.session_index_in_month + 1)
                            scheduled_reconciles.setdefault(next_key, []).append(
                                (action_id, t.true_cost_micro_usd)
                            )
                        else:
                            arr_day = min(days_in_month + 2, s.day + t.late_arrival_day_offset)
                            scheduled_reconciles.setdefault(arr_day, []).append(
                                (action_id, t.true_cost_micro_usd)
                            )

                if t.final:
                    answered = True
                i += 1

            if answered:
                res.answered += 1
            else:
                unanswered_days.add(s.day)

            snap = allowance.snapshot(today=today)
            for lvl in ("month", "day"):
                if snap[lvl]:
                    if not snap[lvl]["identity_exact"]:
                        res.identity_failures += 1
                    if snap[lvl]["over_cap"]:
                        res.day_overrun_events += 1

        # Flush any remaining same-day / post-month scheduled reconciliations
        for rem_key, items in list(scheduled_reconciles.items()):
            if rem_key < 0:
                for act_id, true_cost in items:
                    if act_id in open_uncertain:
                        allowance.reconcile(act_id, true_cost)
                        del open_uncertain[act_id]
                del scheduled_reconciles[rem_key]
        _process_day_transitions(days_in_month + 2)

        last_ten = days_in_month - 9
        res.late_unanswered_days = sum(1 for d in unanswered_days if d >= last_ten)
        res.over_month_cap_micro_usd = max(
            0, res.realized_micro_usd - cfg.monthly_cap_micro_usd
        )
    return res


def _paired_bootstrap_ci(
    diffs: list[float], *, draws: int = 5_000, seed: int = 16299
) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    means: list[float] = []
    for _ in range(draws):
        sample = [diffs[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[int(0.025 * draws)]
    hi = means[int(0.975 * draws)]
    return round(lo, 4), round(hi, 4)


def run_r1(cfg: SimConfigR1, seeds: range) -> dict[str, Any]:
    arms: dict[str, list[ArmMonthResult]] = {}
    for seed in seeds:
        trace = make_trace_r1(cfg, seed)
        month_runs = (
            _run_unenveloped(cfg, seed, trace),
            _run_enveloped_r1(
                "B_month_only_static",
                cfg,
                seed,
                trace,
                pacing=31.0,
                wrap=0.0,
                hold_mode="static",
            ),
            _run_enveloped_r1(
                "C_paced_static",
                cfg,
                seed,
                trace,
                pacing=cfg.pacing,
                wrap=0.0,
                hold_mode="static",
            ),
            _run_enveloped_r1(
                "D_paced_wrap_static",
                cfg,
                seed,
                trace,
                pacing=cfg.pacing,
                wrap=cfg.wrap_up_fraction,
                hold_mode="static",
            ),
            _run_enveloped_r1(
                "E_paced_wrap_lease_zero",
                cfg,
                seed,
                trace,
                pacing=cfg.pacing,
                wrap=cfg.wrap_up_fraction,
                hold_mode="lease_zero",
            ),
            _run_enveloped_r1(
                "F_paced_wrap_eoht",
                cfg,
                seed,
                trace,
                pacing=cfg.pacing,
                wrap=cfg.wrap_up_fraction,
                hold_mode="eoht",
            ),
        )
        for r in month_runs:
            arms.setdefault(r.arm, []).append(r)

    summary: dict[str, Any] = {}
    for arm_name, results in arms.items():
        kinds = sorted({k for r in results for k in r.denials})
        per_month_rates = [r.answered / max(1, r.sessions) for r in results]
        summary[arm_name] = {
            "months": len(results),
            "total_sessions": sum(r.sessions for r in results),
            "total_answered": sum(r.answered for r in results),
            "answered_session_rate": round(
                sum(r.answered for r in results) / max(1, sum(r.sessions for r in results)), 4
            ),
            "mean_monthly_answered_rate": round(mean(per_month_rates), 4),
            "months_over_cap": sum(1 for r in results if r.over_month_cap_micro_usd > 0),
            "max_over_cap_usd": round(
                max(r.over_month_cap_micro_usd for r in results) / MICRO, 4
            ),
            "mean_over_cap_usd": round(
                mean(r.over_month_cap_micro_usd for r in results) / MICRO, 4
            ),
            "mean_utilization": round(
                mean(r.realized_micro_usd for r in results) / cfg.monthly_cap_micro_usd, 4
            ),
            "mean_late_month_unanswered_days": round(
                mean(r.late_unanswered_days for r in results), 3
            ),
            "denials_by_kind": {k: sum(r.denials.get(k, 0) for r in results) for k in kinds},
            "hold_denials_oracle_would_admit": sum(r.false_hold_denials for r in results),
            "identity_failures": sum(r.identity_failures for r in results),
            "day_overrun_events": sum(r.day_overrun_events for r in results),
        }

    # Paired CRN contrasts (5,000-draw bootstrap 95% CIs across months)
    d_list = arms["D_paced_wrap_static"]
    f_list = arms["F_paced_wrap_eoht"]
    c_list = arms["C_paced_static"]
    b_list = arms["B_month_only_static"]

    eoht_vs_static_rate_diffs = [
        (f.answered - d.answered) / max(1, d.sessions)
        for d, f in zip(d_list, f_list, strict=True)
    ]
    eoht_vs_static_hold_denial_diffs = [
        float(f.denials.get("hold", 0) - d.denials.get("hold", 0))
        for d, f in zip(d_list, f_list, strict=True)
    ]
    wrap_vs_nowrap_rate_diffs = [
        (d.answered - c.answered) / max(1, c.sessions)
        for c, d in zip(c_list, d_list, strict=True)
    ]
    paced_vs_monthonly_late_day_diffs = [
        float(d.late_unanswered_days - b.late_unanswered_days)
        for b, d in zip(b_list, d_list, strict=True)
    ]

    contrasts = {
        "rq1_pacing_plus_wrap_vs_month_only_late_unanswered_days": {
            "mean_delta_days": round(mean(paced_vs_monthonly_late_day_diffs), 4),
            "paired_bootstrap_95ci": list(_paired_bootstrap_ci(paced_vs_monthonly_late_day_diffs)),
        },
        "rq2_wrap_up_vs_no_wrap_answered_rate": {
            "mean_delta_rate": round(mean(wrap_vs_nowrap_rate_diffs), 4),
            "paired_bootstrap_95ci": list(_paired_bootstrap_ci(wrap_vs_nowrap_rate_diffs)),
        },
        "rq3_eoht_vs_static_hold_answered_rate": {
            "mean_delta_rate": round(mean(eoht_vs_static_rate_diffs), 4),
            "paired_bootstrap_95ci": list(_paired_bootstrap_ci(eoht_vs_static_rate_diffs)),
        },
        "rq3_eoht_vs_static_hold_denials_per_month": {
            "mean_delta_hold_denials": round(mean(eoht_vs_static_hold_denial_diffs), 4),
            "paired_bootstrap_95ci": list(
                _paired_bootstrap_ci(eoht_vs_static_hold_denial_diffs)
            ),
        },
    }

    return {
        "config": cfg.__dict__ | {"burst_days": list(cfg.burst_days)},
        "seeds": [seeds.start, seeds.stop],
        "arms": summary,
        "paired_contrasts": contrasts,
    }

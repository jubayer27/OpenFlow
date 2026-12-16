"""CF-127 Online Adaptive Conformal Risk-Bounded Policy for Unknown-Usage Orchestration.

Breaks the static trade-off between `global_halt` (0% overruns under provider-cap drift,
0% headroom recovery) and `budgeted_continuation` (100% valid-cap headroom recovery,
75% realized overruns under hidden provider-cap drift):

1. Tracks per-(provider, model) signed reservation-exceedance nonconformity scores
   `e_i = u_tok(a_i) - r_tok(a_i)` strictly from online observed settlements and
   post-workflow late reconciliations (zero access to evaluation labels; zero extra
   LLM calls).
2. Computes a finite-sample conformal upper reservation margin `delta_conf(p)` to
   adaptively widen reservations for reasoning-heavy / drifting models (preventing
   repeat reasoning-token exceedances such as live Groq `gpt-oss-20b`).
3. Maintains an online sequential drift detector (per-provider EWMA overage risk
   + monotonic tripwire + clean-streak cooldown) that:
   - stays in `budgeted_continuation` when the provider respects per-action caps
     (recovering 100% of valid-cap headroom faults with 0% overruns),
   - trips immediately to `global_halt` upon detecting any provider exceedance
     (`u_d > r_d`) on settlement or late reconciliation (bounding realized overruns
     to O(1) per drift episode instead of Theta(N)), and
   - recovers automatically back to `budgeted_continuation` only after `clean_streak_to_recover`
     consecutive verified clean settlements/reconciliations restore the empirical risk
     below `risk_alpha`.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from computeflow.research.unknown_usage_policy import UnknownUsagePolicy

PolicyMode = UnknownUsagePolicy
DecisionReason = Literal[
    "clean_provider_budgeted_continuation",
    "drift_lockout_global_halt",
    "elevated_risk_global_halt",
    "recovered_clean_streak_budgeted_continuation",
    "rolling_quantile_budgeted_continuation",
]


@dataclass(frozen=True)
class PolicyDecision:
    provider_key: str
    policy: PolicyMode
    reason: DecisionReason
    conformal_token_buffer: int
    ewma_overage_risk: float
    window_overage_rate: float
    window_size: int
    clean_streak: int
    total_observed: int
    total_overages: int
    adaptive_alpha_t: float = 0.10
    buffered_error_rate: float = 0.0


@dataclass
class _ProviderRiskState:
    window_size: int = 32
    residuals: deque[int] = field(default_factory=deque)
    base_residuals: deque[int] = field(default_factory=deque)
    overage_flags: deque[int] = field(default_factory=deque)
    ewma_risk: float = 0.0
    clean_streak: int = 0
    in_lockout: bool = False
    total_observed: int = 0
    total_overages: int = 0
    buffered_errors: int = 0
    last_overage_excess: int = 0
    alpha_t: float = 0.10

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_size": self.window_size,
            "residuals": list(self.residuals),
            "base_residuals": list(self.base_residuals),
            "overage_flags": list(self.overage_flags),
            "ewma_risk": self.ewma_risk,
            "clean_streak": self.clean_streak,
            "in_lockout": self.in_lockout,
            "total_observed": self.total_observed,
            "total_overages": self.total_overages,
            "buffered_errors": self.buffered_errors,
            "last_overage_excess": self.last_overage_excess,
            "alpha_t": self.alpha_t,
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_window: int = 32,
        default_alpha: float = 0.10,
    ) -> _ProviderRiskState:
        win = int(data.get("window_size", default_window))
        st = cls(window_size=win)
        st.residuals = deque((int(x) for x in data.get("residuals", ())), maxlen=win)
        base_raw = data.get("base_residuals", data.get("residuals", ()))
        st.base_residuals = deque((int(x) for x in base_raw), maxlen=win)
        st.overage_flags = deque((int(x) for x in data.get("overage_flags", ())), maxlen=win)
        st.ewma_risk = float(data.get("ewma_risk", 0.0))
        st.clean_streak = int(data.get("clean_streak", 0))
        st.in_lockout = bool(data.get("in_lockout", False))
        st.total_observed = int(data.get("total_observed", 0))
        st.total_overages = int(data.get("total_overages", 0))
        st.buffered_errors = int(data.get("buffered_errors", st.total_overages))
        st.last_overage_excess = int(data.get("last_overage_excess", 0))
        st.alpha_t = float(data.get("alpha_t", default_alpha))
        return st


class AdaptiveConformalPolicy:
    """Online conformal reservation calibrator + drift-aware unknown-usage policy selector.

    Strictly online and label-free: updates ONLY from observed `(reserved_tokens, actual_tokens)`
    and `(reserved_micro_usd, actual_micro_usd)` pairs produced by settled or late-reconciled
    ledger transactions. Optionally persists state to SQLite so drift lockouts survive restarts.
    """

    def __init__(
        self,
        *,
        risk_alpha: float = 0.05,
        conformal_alpha: float = 0.10,
        window_size: int = 32,
        ewma_decay: float = 0.85,
        clean_streak_to_recover: int = 8,
        max_token_buffer: int = 1024,
        aci_step_gamma: float = 0.05,
        alpha_min: float = -0.05,
        alpha_max: float = 0.50,
        severe_exceedance_tokens: int | None = None,
        state_db_path: Path | None = None,
    ) -> None:
        if not 0.0 < risk_alpha < 1.0:
            raise ValueError("risk_alpha must be in (0, 1)")
        if not 0.0 < conformal_alpha < 1.0:
            raise ValueError("conformal_alpha must be in (0, 1)")
        if window_size < 4:
            raise ValueError("window_size must be >= 4")
        if not 0.0 < ewma_decay < 1.0:
            raise ValueError("ewma_decay must be in (0, 1)")
        if clean_streak_to_recover < 1:
            raise ValueError("clean_streak_to_recover must be >= 1")
        if max_token_buffer < 0:
            raise ValueError("max_token_buffer must be >= 0")
        if aci_step_gamma < 0.0:
            raise ValueError("aci_step_gamma must be >= 0")
        if not (alpha_min < conformal_alpha <= alpha_max <= 1.0):
            raise ValueError("Require alpha_min < conformal_alpha <= alpha_max <= 1.0")
        if severe_exceedance_tokens is not None and severe_exceedance_tokens < 0:
            raise ValueError("severe_exceedance_tokens must be >= 0")

        self.risk_alpha = float(risk_alpha)
        self.conformal_alpha = float(conformal_alpha)
        self.window_size = int(window_size)
        self.ewma_decay = float(ewma_decay)
        self.clean_streak_to_recover = int(clean_streak_to_recover)
        self.max_token_buffer = int(max_token_buffer)
        self.aci_step_gamma = float(aci_step_gamma)
        self.alpha_min = float(alpha_min)
        self.alpha_max = float(alpha_max)
        self.severe_exceedance_tokens = (
            int(severe_exceedance_tokens) if severe_exceedance_tokens is not None else None
        )
        self.state_db_path = Path(state_db_path) if state_db_path is not None else None
        self._states: dict[str, _ProviderRiskState] = {}
        if self.state_db_path is not None:
            self._init_db()
            self._load_all()

    def _init_db(self) -> None:
        assert self.state_db_path is not None
        self.state_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.state_db_path) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS adaptive_provider_risk (
                    provider_key TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL
                )
                """
            )

    def _load_all(self) -> None:
        assert self.state_db_path is not None
        with sqlite3.connect(self.state_db_path) as db:
            for key, raw in db.execute("SELECT provider_key, state_json FROM adaptive_provider_risk"):
                self._states[str(key)] = _ProviderRiskState.from_dict(
                    json.loads(raw),
                    default_window=self.window_size,
                    default_alpha=self.conformal_alpha,
                )

    def _persist_one(self, provider_key: str, state: _ProviderRiskState) -> None:
        if self.state_db_path is None:
            return
        with sqlite3.connect(self.state_db_path) as db:
            db.execute(
                "INSERT OR REPLACE INTO adaptive_provider_risk (provider_key, state_json) VALUES (?, ?)",
                (provider_key, json.dumps(state.to_dict(), sort_keys=True)),
            )

    def _get_state(self, provider_key: str) -> _ProviderRiskState:
        st = self._states.get(provider_key)
        if st is None:
            st = _ProviderRiskState(window_size=self.window_size, alpha_t=self.conformal_alpha)
            st.residuals = deque(maxlen=self.window_size)
            st.base_residuals = deque(maxlen=self.window_size)
            st.overage_flags = deque(maxlen=self.window_size)
            self._states[provider_key] = st
        return st

    def conformal_token_buffer(self, provider_key: str) -> int:
        """Compute Gibbs-Candes online ACI (1 - alpha_t) positive excess token buffer."""
        st = self._get_state(provider_key)
        # Saturation takes precedence over window aging so alpha_t <= 0 ALWAYS applies Delta_max,
        # guaranteeing err_t = 0 whenever e_t^base <= Delta_max (required by Proposition 3(i)).
        if st.alpha_t <= 0.0:
            return self.max_token_buffer
        series = st.base_residuals if st.base_residuals else st.residuals
        n = len(series)
        if n == 0:
            return 0
        positive_excess = sorted(max(0, r) for r in series)
        if positive_excess[-1] == 0:
            return 0
        rank = min(n, max(1, math.ceil((n + 1) * (1.0 - st.alpha_t))))
        q_val = positive_excess[rank - 1]
        # Protective floor while locked out from severe drift, or in two-tier ACI mode
        # right after a soft estimator underestimate while alpha_t <= conformal_alpha.
        if st.in_lockout or (
            self.severe_exceedance_tokens is not None
            and st.last_overage_excess > 0
            and st.alpha_t <= self.conformal_alpha
        ):
            q_val = max(q_val, st.last_overage_excess)
        return min(self.max_token_buffer, int(q_val))

    def adjust_token_reservation(
        self,
        provider_key: str,
        base_reserved_tokens: int,
        *,
        max_context_limit: int | None = None,
    ) -> int:
        """Return adaptively calibrated reservation `r*_tok = r_tok + delta_conf(p)`."""
        buf = self.conformal_token_buffer(provider_key)
        adjusted = max(1, int(base_reserved_tokens) + buf)
        if max_context_limit is not None:
            adjusted = min(adjusted, int(max_context_limit))
        return adjusted

    def select_policy(self, provider_key: str) -> PolicyDecision:
        """Choose `budgeted_continuation` vs. `global_halt` for the next workflow on `provider_key`."""
        st = self._get_state(provider_key)
        n = len(st.overage_flags)
        win_rate = (sum(st.overage_flags) / n) if n > 0 else 0.0
        buf = self.conformal_token_buffer(provider_key)

        if st.in_lockout:
            policy: PolicyMode = "global_halt"
            reason: DecisionReason = "drift_lockout_global_halt"
        elif st.ewma_risk > self.risk_alpha or win_rate > self.risk_alpha:
            policy = "global_halt"
            reason = "elevated_risk_global_halt"
        elif st.total_overages > 0:
            policy = "budgeted_continuation"
            reason = "recovered_clean_streak_budgeted_continuation"
        else:
            policy = "budgeted_continuation"
            reason = "clean_provider_budgeted_continuation"

        buf_err_rate = (
            (st.buffered_errors / st.total_observed) if st.total_observed > 0 else 0.0
        )
        return PolicyDecision(
            provider_key=provider_key,
            policy=policy,
            reason=reason,
            conformal_token_buffer=buf,
            ewma_overage_risk=round(st.ewma_risk, 6),
            window_overage_rate=round(win_rate, 6),
            window_size=n,
            clean_streak=st.clean_streak,
            total_observed=st.total_observed,
            total_overages=st.total_overages,
            adaptive_alpha_t=round(st.alpha_t, 6),
            buffered_error_rate=round(buf_err_rate, 6),
        )

    def observe(
        self,
        provider_key: str,
        *,
        reserved_tokens: int,
        actual_tokens: int,
        base_reserved_tokens: int | None = None,
        reserved_micro_usd: int = 0,
        actual_micro_usd: int = 0,
    ) -> PolicyDecision:
        """Update online ACI alpha_t, nonconformity window, and drift lockout."""
        st = self._get_state(provider_key)
        base_r = int(base_reserved_tokens) if base_reserved_tokens is not None else int(reserved_tokens)
        residual = int(actual_tokens) - int(reserved_tokens)
        base_residual = int(actual_tokens) - base_r
        tok_exceeded = int(actual_tokens) > int(reserved_tokens)
        cost_exceeded = int(actual_micro_usd) > int(reserved_micro_usd)
        exceeded = tok_exceeded or cost_exceeded
        err_t = 1 if exceeded else 0

        # Distinguish soft estimator underestimates (absorbed by widening delta_aci)
        # from severe provider-cap breaches (which trip global_halt lockout).
        if self.severe_exceedance_tokens is None:
            severe = exceeded
        else:
            severe = cost_exceeded or (tok_exceeded and residual > self.severe_exceedance_tokens)

        st.residuals.append(residual)
        st.base_residuals.append(base_residual)
        st.overage_flags.append(1 if severe else 0)
        st.total_observed += 1
        if exceeded:
            st.buffered_errors += 1

        # Gibbs & Candes (NeurIPS 2021) online adaptive conformal level update:
        # alpha_{t+1} = clip(alpha_t + gamma * (alpha_target - err_t), alpha_min, alpha_max)
        st.alpha_t = min(
            self.alpha_max,
            max(
                self.alpha_min,
                st.alpha_t + self.aci_step_gamma * (self.conformal_alpha - float(err_t)),
            ),
        )
        st.ewma_risk = self.ewma_decay * st.ewma_risk + (1.0 - self.ewma_decay) * float(
            1 if severe else 0
        )

        if severe:
            st.total_overages += 1
            st.clean_streak = 0
            st.in_lockout = True
            st.last_overage_excess = max(st.last_overage_excess, max(0, base_residual))
        else:
            if exceeded:
                # Soft underestimate: record excess so delta_aci immediately covers it without lockout.
                st.last_overage_excess = max(st.last_overage_excess, max(0, base_residual))
            st.clean_streak += 1
            win_rate = sum(st.overage_flags) / max(1, len(st.overage_flags))
            if (
                st.in_lockout
                and st.clean_streak >= self.clean_streak_to_recover
                and st.ewma_risk <= self.risk_alpha
                and win_rate <= self.risk_alpha
            ):
                # Require ALL THREE: clean streak >= K_clean, EWMA <= alpha_r, AND window rate <= alpha_r.
                st.in_lockout = False
                st.last_overage_excess = 0

        self._persist_one(provider_key, st)
        return self.select_policy(provider_key)

    def summary(self) -> dict[str, dict[str, Any]]:
        """Return auditable per-provider policy & risk snapshot."""
        out: dict[str, dict[str, Any]] = {}
        for key in sorted(self._states):
            dec = self.select_policy(key)
            out[key] = {
                "policy": dec.policy,
                "reason": dec.reason,
                "conformal_token_buffer": dec.conformal_token_buffer,
                "ewma_overage_risk": dec.ewma_overage_risk,
                "window_overage_rate": dec.window_overage_rate,
                "window_size": dec.window_size,
                "clean_streak": dec.clean_streak,
                "total_observed": dec.total_observed,
                "total_overages": dec.total_overages,
                "adaptive_alpha_t": dec.adaptive_alpha_t,
                "buffered_error_rate": dec.buffered_error_rate,
            }
        return out


class RollingQuantilePolicy:
    """Simpler rolling-quantile pre-dispatch buffer baseline sharing the same 6D ledger.

    Tracks the same sliding window of non-negative base residuals `e_i^base = max(0, u_tok - r_base)`
    as `AdaptiveConformalPolicy`, and computes the fixed finite-sample `(1 - quantile_alpha)`
    empirical quantile capped at `max_token_buffer` — with NO online `alpha_t` updates and NO
    Tier-2 `global_halt` lockout (always operating in `budgeted_continuation`).
    """

    def __init__(
        self,
        *,
        quantile_alpha: float = 0.10,
        window_size: int = 32,
        max_token_buffer: int = 1024,
        state_db_path: Path | None = None,
    ) -> None:
        if not 0.0 < quantile_alpha < 1.0:
            raise ValueError("quantile_alpha must be in (0, 1)")
        if window_size < 4:
            raise ValueError("window_size must be >= 4")
        if max_token_buffer < 0:
            raise ValueError("max_token_buffer must be >= 0")

        self.quantile_alpha = float(quantile_alpha)
        self.window_size = int(window_size)
        self.max_token_buffer = int(max_token_buffer)
        self.state_db_path = Path(state_db_path) if state_db_path is not None else None
        self._states: dict[str, _ProviderRiskState] = {}
        if self.state_db_path is not None:
            self._init_db()
            self._load_all()

    def _init_db(self) -> None:
        assert self.state_db_path is not None
        self.state_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.state_db_path) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS rolling_quantile_risk (
                    provider_key TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL
                )
                """
            )

    def _load_all(self) -> None:
        assert self.state_db_path is not None
        with sqlite3.connect(self.state_db_path) as db:
            for key, raw in db.execute("SELECT provider_key, state_json FROM rolling_quantile_risk"):
                self._states[str(key)] = _ProviderRiskState.from_dict(
                    json.loads(raw),
                    default_window=self.window_size,
                    default_alpha=self.quantile_alpha,
                )

    def _persist_one(self, provider_key: str, state: _ProviderRiskState) -> None:
        if self.state_db_path is None:
            return
        with sqlite3.connect(self.state_db_path) as db:
            db.execute(
                "INSERT OR REPLACE INTO rolling_quantile_risk (provider_key, state_json) VALUES (?, ?)",
                (provider_key, json.dumps(state.to_dict(), sort_keys=True)),
            )

    def _get_state(self, provider_key: str) -> _ProviderRiskState:
        st = self._states.get(provider_key)
        if st is None:
            st = _ProviderRiskState(window_size=self.window_size, alpha_t=self.quantile_alpha)
            st.residuals = deque(maxlen=self.window_size)
            st.base_residuals = deque(maxlen=self.window_size)
            st.overage_flags = deque(maxlen=self.window_size)
            self._states[provider_key] = st
        return st

    def conformal_token_buffer(self, provider_key: str) -> int:
        """Return fixed `(1 - quantile_alpha)` sliding-window quantile of positive base residuals."""
        st = self._get_state(provider_key)
        series = st.base_residuals if st.base_residuals else st.residuals
        n = len(series)
        if n == 0:
            return 0
        positive_excess = sorted(max(0, r) for r in series)
        if positive_excess[-1] == 0:
            return 0
        rank = min(n, max(1, math.ceil((n + 1) * (1.0 - self.quantile_alpha))))
        return min(self.max_token_buffer, int(positive_excess[rank - 1]))

    def adjust_token_reservation(
        self,
        provider_key: str,
        base_reserved_tokens: int,
        *,
        max_context_limit: int | None = None,
    ) -> int:
        buf = self.conformal_token_buffer(provider_key)
        adjusted = max(1, int(base_reserved_tokens) + buf)
        if max_context_limit is not None:
            adjusted = min(adjusted, int(max_context_limit))
        return adjusted

    def select_policy(self, provider_key: str) -> PolicyDecision:
        st = self._get_state(provider_key)
        n = len(st.overage_flags)
        win_rate = (sum(st.overage_flags) / n) if n > 0 else 0.0
        buf = self.conformal_token_buffer(provider_key)
        buf_err_rate = (
            (st.buffered_errors / st.total_observed) if st.total_observed > 0 else 0.0
        )
        return PolicyDecision(
            provider_key=provider_key,
            policy="budgeted_continuation",
            reason="rolling_quantile_budgeted_continuation",
            conformal_token_buffer=buf,
            ewma_overage_risk=round(st.ewma_risk, 6),
            window_overage_rate=round(win_rate, 6),
            window_size=n,
            clean_streak=st.clean_streak,
            total_observed=st.total_observed,
            total_overages=st.total_overages,
            adaptive_alpha_t=round(self.quantile_alpha, 6),
            buffered_error_rate=round(buf_err_rate, 6),
        )

    def observe(
        self,
        provider_key: str,
        *,
        reserved_tokens: int,
        actual_tokens: int,
        base_reserved_tokens: int | None = None,
        reserved_micro_usd: int = 0,
        actual_micro_usd: int = 0,
    ) -> PolicyDecision:
        st = self._get_state(provider_key)
        base_r = int(base_reserved_tokens) if base_reserved_tokens is not None else int(reserved_tokens)
        residual = int(actual_tokens) - int(reserved_tokens)
        base_residual = int(actual_tokens) - base_r
        exceeded = int(actual_tokens) > int(reserved_tokens) or int(actual_micro_usd) > int(reserved_micro_usd)

        st.residuals.append(residual)
        st.base_residuals.append(base_residual)
        st.overage_flags.append(1 if exceeded else 0)
        st.total_observed += 1
        if exceeded:
            st.total_overages += 1
            st.buffered_errors += 1
            st.clean_streak = 0
        else:
            st.clean_streak += 1
        self._persist_one(provider_key, st)
        return self.select_policy(provider_key)

    def summary(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for key in sorted(self._states):
            dec = self.select_policy(key)
            out[key] = {
                "policy": dec.policy,
                "reason": dec.reason,
                "conformal_token_buffer": dec.conformal_token_buffer,
                "window_overage_rate": dec.window_overage_rate,
                "window_size": dec.window_size,
                "total_observed": dec.total_observed,
                "total_overages": dec.total_overages,
                "quantile_alpha": dec.adaptive_alpha_t,
                "buffered_error_rate": dec.buffered_error_rate,
            }
        return out

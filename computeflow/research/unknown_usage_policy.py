"""Research-only unknown-usage admission policies for matched CF-124 studies.

Preserves production DurableBudgetLedger (strict global_halt) untouched while
providing an explicit research-only `budgeted_continuation` arm that shares the
identical SQLite/PostgreSQL schema, atomic reservation/settlement semantics,
and full retention of uncertain reservations, differing ONLY in whether new
reservations may be admitted from remaining headroom after `usage_status == "unknown"`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import estimate_cost, with_billed_cost
from computeflow.storage import LedgerRow, ReservationRow, Store

UnknownUsagePolicy = Literal["global_halt", "budgeted_continuation"]


@dataclass(frozen=True)
class InvariantCheck:
    phase: str
    action_id: str | None
    usage_status: str
    held_tokens: int
    settled_tokens: int
    active_reserved_tokens: int
    uncertain_reserved_tokens: int
    max_total_tokens: int | None
    held_micro_usd: int
    max_cost_micro_usd: int | None
    model_calls: int
    max_model_calls: int
    violations: tuple[str, ...]
    held_within_budget: bool
    accounting_identity_exact: bool
    held_within_budget_strict: bool = True
    pre_violation_invariant_ok: bool = True


class ResearchWorkflowLedger(DurableBudgetLedger):
    """Matched shared-budget ledger supporting explicit research arm policies.

    - `global_halt`: identical to production `DurableBudgetLedger`; rejects every
      new admission once any action settles with unknown usage.
    - `budgeted_continuation`: retains every uncertain reservation in full inside
      `held_tokens` / `held_micro_usd` (never recoding it as known usage), still
      rejects any admission after `actual_exceeded_reservation`, and admits a new
      action (with a fresh unique `action_id`) ONLY if it fits strictly within
      `B_{0,d} - H_d(t)`.
    """

    def __init__(
        self,
        budget: ComputeBudget,
        store: Store,
        request_id: str,
        *,
        policy: UnknownUsagePolicy = "global_halt",
    ):
        if policy not in ("global_halt", "budgeted_continuation"):
            raise ValueError(f"Unsupported research unknown-usage policy: {policy!r}")
        super().__init__(budget, store, request_id)
        self.policy: UnknownUsagePolicy = policy
        self._settled_tokens_by_action: dict[str, int] = {}
        self._settled_cost_by_action: dict[str, int] = {}
        self.invariant_checks: list[InvariantCheck] = []

    def _allowed_statuses(self) -> tuple[str, ...]:
        if self.policy == "budgeted_continuation":
            # Never admit after actual_exceeded_reservation; allow known or unknown
            # ONLY while held_d + reserved_d <= B_{0,d} holds atomically.
            return ("known", "unknown")
        return ("known",)

    def can_admit_next_action(self) -> bool:
        with Session(self.engine) as session:
            row = session.get(LedgerRow, self.request_id)
            if row is None:
                return False
            return (
                row.usage_status in self._allowed_statuses()
                and row.violations_json == "[]"
                and row.model_calls < self.budget.max_model_calls
            )

    def reserve(
        self, action_id: str, plan: Plan, *, estimated_latency_ms: int = 0
    ) -> bool:
        if plan.reserved_tokens < 1 or plan.reserved_micro_usd < 0 or estimated_latency_ms < 0:
            return False
        predicates = [
            LedgerRow.request_id == self.request_id,
            LedgerRow.usage_status.in_(self._allowed_statuses()),
            LedgerRow.violations_json == "[]",
            LedgerRow.model_calls < self.budget.max_model_calls,
        ]
        if self.budget.max_total_tokens is not None:
            predicates.append(
                LedgerRow.held_tokens + plan.reserved_tokens <= self.budget.max_total_tokens
            )
        if self.budget.max_cost_usd is not None:
            predicates.append(
                LedgerRow.held_micro_usd + plan.reserved_micro_usd
                <= int(self.budget.max_cost_usd * 1_000_000)
            )
        if self.budget.max_latency_ms is not None and estimated_latency_ms > 0:
            predicates.append(
                LedgerRow.held_latency_ms + estimated_latency_ms <= self.budget.max_latency_ms
            )
        try:
            with Session(self.engine) as session, session.begin():
                session.add(
                    ReservationRow(
                        action_id=action_id,
                        request_id=self.request_id,
                        plan_json=plan.model_dump_json(),
                        reserved_latency_ms=estimated_latency_ms,
                    )
                )
                session.flush()
                admitted = session.execute(
                    update(LedgerRow)
                    .where(*predicates)
                    .values(
                        model_calls=LedgerRow.model_calls + 1,
                        held_tokens=LedgerRow.held_tokens + plan.reserved_tokens,
                        held_micro_usd=LedgerRow.held_micro_usd + plan.reserved_micro_usd,
                        held_latency_ms=LedgerRow.held_latency_ms + estimated_latency_ms,
                    )
                    .returning(LedgerRow.request_id)
                ).scalar_one_or_none()
                if admitted is None:
                    session.rollback()
                    self.check_held_commitment_invariant(
                        phase="reserve_rejected", action_id=action_id
                    )
                    return False
            self.check_held_commitment_invariant(phase="reserve_admitted", action_id=action_id)
            return True
        except IntegrityError:
            self.check_held_commitment_invariant(phase="reserve_duplicate", action_id=action_id)
            return False

    def settle(
        self,
        action_id: str,
        usage: Usage | None,
        model: ModelDescriptor,
        *,
        actual_latency_ms: int | None = None,
    ) -> None:
        super().settle(action_id, usage, model, actual_latency_ms=actual_latency_ms)
        if usage is not None and usage.known:
            actual_cost = usage.reported_cost_micro_usd
            if actual_cost is None:
                actual_cost = estimate_cost(model, usage.input_tokens, usage.output_tokens)
            self._settled_tokens_by_action[action_id] = usage.total_tokens
            self._settled_cost_by_action[action_id] = actual_cost
        self.check_held_commitment_invariant(
            phase="settle_known" if (usage is not None and usage.known) else "settle_unknown",
            action_id=action_id,
        )

    def release_unsent(self, action_id: str) -> bool:
        """Explicitly release a pre-reserved action that NEVER started transport.

        Only valid while the reservation is still in state='reserved'. Records
        zero settled usage and returns the full reservation (tokens, cost,
        model_call slot, and reserved latency) back to headroom.
        """
        with Session(self.engine) as session, session.begin():
            res = session.execute(
                update(ReservationRow)
                .where(
                    ReservationRow.action_id == action_id,
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "reserved",
                )
                .values(state="released_unsent")
                .returning(ReservationRow.plan_json, ReservationRow.reserved_latency_ms)
            ).one_or_none()
            if res is None:
                return False
            plan_json, reserved_lat = res
            plan = Plan.model_validate_json(plan_json)
            wallet = session.scalars(
                select(LedgerRow).where(LedgerRow.request_id == self.request_id).with_for_update()
            ).one()
            wallet.held_tokens = max(0, wallet.held_tokens - plan.reserved_tokens)
            wallet.held_micro_usd = max(0, wallet.held_micro_usd - plan.reserved_micro_usd)
            wallet.model_calls = max(0, wallet.model_calls - 1)
            wallet.held_latency_ms = max(0, wallet.held_latency_ms - int(reserved_lat or 0))
        self.check_held_commitment_invariant(phase="release_unsent", action_id=action_id)
        return True

    def tighten_uncertain_hold(
        self,
        action_id: str,
        tightened_tokens: int,
        tightened_micro_usd: int,
        *,
        reason_suffix: str = "observational_hold_tightened",
    ) -> dict[str, Any]:
        """Monotonically ratchet an unresolved (`uncertain`) hold down to a certified post-execution bound.

        Implements Stage 2 of the Three-Stage Epistemic Liability Lattice:
            r_pre(a) >= r_obs(a | obs) >= u_rec(a).
        Leaves the reservation in `state='uncertain'` and workflow `usage_status='unknown'`
        (unless already in violation) while releasing provably unused output/envelope slack
        back into `held_tokens` / `held_micro_usd` atomically.
        """
        if tightened_tokens < 0 or tightened_micro_usd < 0:
            raise ValueError("Observational hold bounds must be nonnegative")
        with Session(self.engine) as session, session.begin():
            row = session.scalars(
                select(ReservationRow)
                .where(
                    ReservationRow.action_id == action_id,
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "uncertain",
                )
                .with_for_update()
            ).one_or_none()
            if row is None:
                raise ValueError(f"Reservation {action_id!r} is not in uncertain state")
            plan = Plan.model_validate_json(row.plan_json)
            new_tok = min(plan.reserved_tokens, max(1, int(tightened_tokens)))
            new_usd = min(plan.reserved_micro_usd, max(0, int(tightened_micro_usd)))
            released_tok = plan.reserved_tokens - new_tok
            released_usd = plan.reserved_micro_usd - new_usd
            if released_tok > 0 or released_usd > 0:
                updated_plan = plan.model_copy(
                    update={
                        "reserved_tokens": new_tok,
                        "reserved_micro_usd": new_usd,
                        "reason": f"{plan.reason};{reason_suffix}",
                    }
                )
                row.plan_json = updated_plan.model_dump_json()
                wallet = session.scalars(
                    select(LedgerRow)
                    .where(LedgerRow.request_id == self.request_id)
                    .with_for_update()
                ).one()
                wallet.held_tokens = max(0, wallet.held_tokens - released_tok)
                wallet.held_micro_usd = max(0, wallet.held_micro_usd - released_usd)
        chk = self.check_held_commitment_invariant(
            phase="observational_tighten", action_id=action_id
        )
        return {
            "action_id": action_id,
            "previous_reserved_tokens": plan.reserved_tokens,
            "tightened_reserved_tokens": new_tok,
            "released_tokens": released_tok,
            "previous_reserved_micro_usd": plan.reserved_micro_usd,
            "tightened_reserved_micro_usd": new_usd,
            "released_micro_usd": released_usd,
            "held_tokens_after": chk.held_tokens,
            "accounting_identity_exact": chk.accounting_identity_exact,
            "held_within_budget_strict": chk.held_within_budget_strict,
        }

    def reconcile_uncertain(
        self, action_id: str, actual_usage: Usage, model: ModelDescriptor
    ) -> dict[str, Any]:
        """Late-reconcile a previously uncertain reservation with trusted upstream usage."""
        if not actual_usage.known:
            raise ValueError("Late reconciliation requires known actual_usage")
        priced_usage = with_billed_cost(model, actual_usage) or actual_usage
        with Session(self.engine) as session, session.begin():
            actual_cost = priced_usage.reported_cost_micro_usd
            if actual_cost is None:
                actual_cost = estimate_cost(
                    model, priced_usage.input_tokens, priced_usage.output_tokens
                )
            reservation = session.execute(
                update(ReservationRow)
                .where(
                    ReservationRow.action_id == action_id,
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "uncertain",
                )
                .values(
                    state="settled",
                    settled_tokens=actual_usage.total_tokens,
                    settled_micro_usd=actual_cost,
                )
                .returning(ReservationRow.plan_json)
            ).scalar_one_or_none()
            if reservation is None:
                raise ValueError(f"Reservation {action_id!r} is not in uncertain state")
            plan = Plan.model_validate_json(reservation)
            wallet = session.scalars(
                select(LedgerRow).where(LedgerRow.request_id == self.request_id).with_for_update()
            ).one()
            wallet.held_tokens += actual_usage.total_tokens - plan.reserved_tokens
            wallet.held_micro_usd += actual_cost - plan.reserved_micro_usd
            self._settled_tokens_by_action[action_id] = actual_usage.total_tokens
            self._settled_cost_by_action[action_id] = actual_cost

            exceeded = (
                actual_usage.total_tokens > plan.reserved_tokens
                or actual_cost > plan.reserved_micro_usd
            )
            violations = json.loads(wallet.violations_json)
            if exceeded:
                wallet.usage_status = "actual_exceeded_reservation"
                violations.append(f"late_reconcile_exceeded_reservation:{action_id}")
                wallet.violations_json = json.dumps(violations)

            remaining_uncertain = session.scalars(
                select(ReservationRow.action_id).where(
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "uncertain",
                )
            ).all()
            if not remaining_uncertain and not exceeded and not violations:
                # Recompute durably from persisted ReservationRows so cross-process/crash reloads stay exact.
                settled_rows = session.scalars(
                    select(ReservationRow).where(
                        ReservationRow.request_id == self.request_id,
                        ReservationRow.state == "settled",
                    )
                ).all()
                wallet.usage_status = "known"
                wallet.consumed_tokens = sum(
                    r.settled_tokens
                    if r.settled_tokens is not None
                    else self._settled_tokens_by_action.get(r.action_id, 0)
                    for r in settled_rows
                )
                wallet.consumed_micro_usd = sum(
                    r.settled_micro_usd
                    if r.settled_micro_usd is not None
                    else self._settled_cost_by_action.get(r.action_id, 0)
                    for r in settled_rows
                )

        chk = self.check_held_commitment_invariant(phase="late_reconcile", action_id=action_id)
        return {
            "action_id": action_id,
            "reserved_tokens": plan.reserved_tokens,
            "reconciled_tokens": actual_usage.total_tokens,
            "released_tokens": plan.reserved_tokens - actual_usage.total_tokens,
            "exceeded_reservation": exceeded,
            "usage_status_after": chk.usage_status,
            "held_tokens_after": chk.held_tokens,
            "held_within_budget": chk.held_within_budget,
        }

    def reservation_breakdown(self) -> dict[str, Any]:
        """Return exact counts and token sums by reservation state from durable storage."""
        with Session(self.engine) as session:
            rows = session.scalars(
                select(ReservationRow).where(ReservationRow.request_id == self.request_id)
            ).all()
        return self._summarize_reservations(rows)

    def _summarize_reservations(self, rows: Iterable[ReservationRow]) -> dict[str, Any]:
        active_tok = 0
        uncertain_tok = 0
        settled_reserved_tok = 0
        settled_actual_tok = 0
        released_unsent_tok = 0
        by_state: dict[str, int] = {}
        for row in rows:
            by_state[row.state] = by_state.get(row.state, 0) + 1
            plan = Plan.model_validate_json(row.plan_json)
            if row.state == "reserved":
                active_tok += plan.reserved_tokens
            elif row.state == "uncertain":
                uncertain_tok += plan.reserved_tokens
            elif row.state == "settled":
                settled_reserved_tok += plan.reserved_tokens
                settled_actual_tok += (
                    row.settled_tokens
                    if row.settled_tokens is not None
                    else self._settled_tokens_by_action.get(row.action_id, 0)
                )
            elif row.state == "released_unsent":
                released_unsent_tok += plan.reserved_tokens
        return {
            "counts_by_state": by_state,
            "active_reserved_tokens": active_tok,
            "uncertain_reserved_tokens": uncertain_tok,
            "settled_original_reserved_tokens": settled_reserved_tok,
            "settled_actual_tokens": settled_actual_tok,
            "released_unsent_tokens": released_unsent_tok,
        }

    def check_held_commitment_invariant(
        self, *, phase: str = "audit", action_id: str | None = None
    ) -> InvariantCheck:
        """Audit H_d(t) = sum_{S_t} u_d + sum_{I_t U U_t} r_d <= B_{0,d} at a commit point."""
        # Read the wallet and its reservations in one SQL statement. Separate
        # reads can straddle another worker's commit and report a false mismatch.
        with Session(self.engine) as session:
            rows = session.execute(
                select(LedgerRow, ReservationRow)
                .outerjoin(ReservationRow, ReservationRow.request_id == LedgerRow.request_id)
                .where(LedgerRow.request_id == self.request_id)
            ).all()
            wallet = rows[0][0]
            br = self._summarize_reservations(row for _, row in rows if row is not None)
            held_tokens = wallet.held_tokens
            held_micro_usd = wallet.held_micro_usd
            model_calls = wallet.model_calls
            status = wallet.usage_status
            violations = tuple(json.loads(wallet.violations_json))
        max_cost_micro = (
            int(self.budget.max_cost_usd * 1_000_000)
            if self.budget.max_cost_usd is not None
            else None
        )
        expected_held = (
            br["settled_actual_tokens"]
            + br["active_reserved_tokens"]
            + br["uncertain_reserved_tokens"]
        )
        tok_strict = (
            self.budget.max_total_tokens is None
            or held_tokens <= self.budget.max_total_tokens
        )
        cost_strict = max_cost_micro is None or held_micro_usd <= max_cost_micro
        tok_ok = tok_strict or bool(violations)
        cost_ok = cost_strict or bool(violations)
        calls_ok = model_calls <= self.budget.max_model_calls
        check = InvariantCheck(
            phase=phase,
            action_id=action_id,
            usage_status=status,
            held_tokens=held_tokens,
            settled_tokens=br["settled_actual_tokens"],
            active_reserved_tokens=br["active_reserved_tokens"],
            uncertain_reserved_tokens=br["uncertain_reserved_tokens"],
            max_total_tokens=self.budget.max_total_tokens,
            held_micro_usd=held_micro_usd,
            max_cost_micro_usd=max_cost_micro,
            model_calls=model_calls,
            max_model_calls=self.budget.max_model_calls,
            violations=violations,
            held_within_budget=bool(tok_ok and cost_ok and calls_ok),
            accounting_identity_exact=(held_tokens == expected_held),
            held_within_budget_strict=bool(tok_strict and cost_strict and calls_ok),
            pre_violation_invariant_ok=bool(tok_ok and cost_ok and calls_ok),
        )
        self.invariant_checks.append(check)
        return check

"""Database-atomic reservations; admitted usage survives process interruption."""

import json
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from computeflow.contracts import ComputeBudget, ModelDescriptor, Plan, Usage
from computeflow.ledger import LedgerSnapshot
from computeflow.planner import estimate_cost
from computeflow.storage import LedgerRow, ReservationRow, Store


class DurableBudgetLedger:
    def __init__(self, budget: ComputeBudget, store: Store, request_id: str):
        self.budget = budget
        self.engine = store.engine
        self.request_id = request_id
        with Session(self.engine) as session:
            existing = session.get(LedgerRow, request_id)
            if existing:
                if ComputeBudget.model_validate_json(existing.budget_json) != budget:
                    raise ValueError("A persisted request budget cannot be changed")
            else:
                session.add(LedgerRow(request_id=request_id, budget_json=budget.model_dump_json()))
                session.commit()

    def reserve(self, action_id: str, plan: Plan) -> bool:
        if plan.reserved_tokens < 1 or plan.reserved_micro_usd < 0:
            return False
        predicates = [
            LedgerRow.request_id == self.request_id,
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
        try:
            with Session(self.engine) as session, session.begin():
                session.add(
                    ReservationRow(
                        action_id=action_id,
                        request_id=self.request_id,
                        plan_json=plan.model_dump_json(),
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
                    )
                    .returning(LedgerRow.request_id)
                ).scalar_one_or_none()
                if admitted is None:
                    session.rollback()
                    return False
            return True
        except IntegrityError:
            return False  # Action IDs are unique even after settlement.

    def settle(self, action_id: str, usage: Usage | None, model: ModelDescriptor) -> None:
        with Session(self.engine) as session, session.begin():
            reservation = session.execute(
                update(ReservationRow)
                .where(
                    ReservationRow.action_id == action_id,
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "reserved",
                )
                .values(state="settling")
                .returning(ReservationRow.plan_json)
            ).scalar_one_or_none()
            if reservation is None:
                raise ValueError("Unknown or already settled reservation")
            plan = Plan.model_validate_json(reservation)
            wallet = session.scalars(
                select(LedgerRow).where(LedgerRow.request_id == self.request_id).with_for_update()
            ).one()
            row = session.get(ReservationRow, action_id)
            if usage is None or not usage.known:
                wallet.consumed_tokens = None
                wallet.consumed_micro_usd = None
                wallet.usage_status = "unknown"
                row.state = "uncertain"
                return
            actual_cost = usage.reported_cost_micro_usd
            if actual_cost is None:
                actual_cost = estimate_cost(model, usage.input_tokens, usage.output_tokens)
            wallet.held_tokens += usage.total_tokens - plan.reserved_tokens
            wallet.held_micro_usd += actual_cost - plan.reserved_micro_usd
            if wallet.consumed_tokens is not None:
                wallet.consumed_tokens += usage.total_tokens
            if wallet.consumed_micro_usd is not None:
                wallet.consumed_micro_usd += actual_cost
            if usage.total_tokens > plan.reserved_tokens or actual_cost > plan.reserved_micro_usd:
                wallet.usage_status = "actual_exceeded_reservation"
                violations = json.loads(wallet.violations_json)
                violations.append(f"actual_usage_exceeded_reservation:{action_id}")
                wallet.violations_json = json.dumps(violations)
            row.state = "settled"

    def reserve_verification(self) -> bool:
        with Session(self.engine) as session, session.begin():
            return (
                session.execute(
                    update(LedgerRow)
                    .where(
                        LedgerRow.request_id == self.request_id,
                        LedgerRow.verification_calls < self.budget.max_verification_calls,
                    )
                    .values(verification_calls=LedgerRow.verification_calls + 1)
                    .returning(LedgerRow.request_id)
                ).scalar_one_or_none()
                is not None
            )

    def mark_interrupted(self) -> None:
        """Retain every unsettled allowance when execution ends unexpectedly."""
        with Session(self.engine) as session, session.begin():
            pending = session.execute(
                update(ReservationRow)
                .where(
                    ReservationRow.request_id == self.request_id,
                    ReservationRow.state == "reserved",
                )
                .values(state="uncertain")
                .returning(ReservationRow.action_id)
            ).all()
            if pending:
                session.execute(
                    update(LedgerRow)
                    .where(LedgerRow.request_id == self.request_id)
                    .values(
                        usage_status="unknown", consumed_tokens=None, consumed_micro_usd=None
                    )
                )

    def remaining_budget(self) -> ComputeBudget:
        snapshot = self.snapshot()
        remaining = self.budget.model_copy(deep=True)
        remaining.max_model_calls = max(0, remaining.max_model_calls - snapshot.model_calls)
        if remaining.max_total_tokens is not None:
            remaining.max_total_tokens = max(
                0, remaining.max_total_tokens - snapshot.reserved_tokens
            )
        if remaining.max_cost_usd is not None:
            remaining.max_cost_usd = max(
                Decimal(0),
                remaining.max_cost_usd - Decimal(snapshot.reserved_micro_usd) / 1_000_000,
            )
        return remaining

    def snapshot(self) -> LedgerSnapshot:
        with Session(self.engine) as session:
            row = session.get(LedgerRow, self.request_id)
            return LedgerSnapshot(
                row.held_tokens,
                row.consumed_tokens,
                row.held_micro_usd,
                row.consumed_micro_usd,
                row.model_calls,
                row.usage_status,
                row.verification_calls,
                0,
                json.loads(row.violations_json),
            )

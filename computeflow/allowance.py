"""CF-162: nested-horizon allowance envelopes with a graceful-completion reserve.

Research questions (see docs/DEVELOPMENT_STATE.md, CF-162):

- RQ1 nested horizons. A daily companion spends from one monthly allowance across many
  workflows. Each turn's full cap is reserved against every enclosing horizon (month and
  day) in one atomic step, before dispatch. A turn whose usage is unknown stays held at
  every level, so the paper's held-commitment boundary (Proposition 1) holds per level:
  for each scope s, settled usage + active and uncertain reservations <= cap_s, as long
  as realized usage does not exceed the reservation.
- Pacing. The day scope's cap is fixed when the day is first used, as
  ceil(pacing * (month cap - month held) / days left in the month), capped by the month's
  headroom. Unused days raise later days' caps, and early heavy use cannot drain the month.
  Changing the settings updates the current month and day at once. If the new cap is below
  what is already held, nothing is revoked: the scope reads over cap and admits no new turn.
- RQ2 graceful completion. Each scope keeps a fraction of its cap that only reservations
  marked `wrap_up` may use, so a user near a limit can still get a final answer instead
  of a bare denial.

Amounts are micro-USD (and optional tokens). Nothing here learns from evaluation labels.
"""

from __future__ import annotations

import calendar
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from sqlalchemy import Integer, Row, String, Text, case, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from computeflow.storage import Base, Store

PPM = 1_000_000
MILLI = 1_000
REASON_MARK = "\x1f"  # separates a hold's label from the reason its cost is unknown


class AllowanceSettingsRow(Base):
    __tablename__ = "allowance_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    monthly_cap_micro_usd: Mapped[int] = mapped_column(Integer)
    pacing_milli: Mapped[int] = mapped_column(Integer, default=3_000)
    wrap_up_ppm: Mapped[int] = mapped_column(Integer, default=100_000)
    updated_at: Mapped[str] = mapped_column(String(40))


class AllowanceScopeRow(Base):
    __tablename__ = "allowance_scopes"
    scope_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    cap_micro_usd: Mapped[int] = mapped_column(Integer)
    wrap_up_ppm: Mapped[int] = mapped_column(Integer)
    held_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[str] = mapped_column(String(40))


class AllowanceReservationRow(Base):
    __tablename__ = "allowance_reservations"
    action_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    scope_ids_json: Mapped[str] = mapped_column(Text)
    reserved_micro_usd: Mapped[int] = mapped_column(Integer)
    wrap_up: Mapped[int] = mapped_column(Integer, default=0)
    # reserved -> settled | uncertain -> settled ; reserved -> released
    state: Mapped[str] = mapped_column(String(12), default="reserved")
    settled_micro_usd: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True, default=None)
    created_at: Mapped[str] = mapped_column(String(40))
    settled_at: Mapped[str | None] = mapped_column(String(40), nullable=True, default=None)


_TABLES = [
    AllowanceSettingsRow.__table__,
    AllowanceScopeRow.__table__,
    AllowanceReservationRow.__table__,
]

DenialKind = Literal["hold", "pacing", "wrap_up_reserved", "exhausted"]


@dataclass(frozen=True)
class AllowanceDecision:
    admitted: bool
    action_id: str
    reserved_micro_usd: int
    kind: DenialKind | None = None
    blocking_scope: str | None = None
    message: str | None = None
    snapshot: dict[str, Any] | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def month_scope(day: date) -> str:
    return f"month:{day:%Y-%m}"


def day_scope(day: date) -> str:
    return f"day:{day:%Y-%m-%d}"


def days_left_in_month(day: date) -> int:
    return calendar.monthrange(day.year, day.month)[1] - day.day + 1


def usable(cap: int, wrap_up_ppm: int, wrap_up: bool) -> int:
    """Part of a scope's cap a reservation may use; the wrap-up slice is kept for wrap-up turns."""
    if wrap_up:
        return cap
    return cap - math.ceil(cap * wrap_up_ppm / PPM)


def paced_day_cap(month_cap: int, month_held: int, day: date, pacing_milli: int) -> int:
    """ceil(pacing * month headroom / days left), never above the month's headroom."""
    headroom = max(0, month_cap - month_held)
    share = math.ceil(headroom * pacing_milli / (MILLI * days_left_in_month(day)))
    return min(headroom, share)


class Allowance:
    """Durable month/day allowance envelopes shared by every turn of the companion."""

    def __init__(self, store: Store):
        self.store = store
        self.engine = store.engine
        Base.metadata.create_all(self.engine, tables=_TABLES)

    # Settings ---------------------------------------------------------------------------
    def settings(self) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.get(AllowanceSettingsRow, 1)
            if row is None:
                return None
            return {
                "monthly_cap_usd": str(row.monthly_cap_micro_usd / PPM),
                "monthly_cap_micro_usd": row.monthly_cap_micro_usd,
                "pacing": row.pacing_milli / MILLI,
                "wrap_up_fraction": row.wrap_up_ppm / PPM,
                "updated_at": row.updated_at,
            }

    def configure(
        self,
        *,
        monthly_cap_micro_usd: int,
        pacing: float = 3.0,
        wrap_up_fraction: float = 0.1,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Save the settings and apply them to the current month and day."""
        if monthly_cap_micro_usd < 0:
            raise ValueError("Monthly allowance must be nonnegative")
        if not 1.0 <= pacing <= 31.0:
            raise ValueError("Pacing must be between 1 and 31")
        if not 0.0 <= wrap_up_fraction <= 0.5:
            raise ValueError("Wrap-up fraction must be between 0 and 0.5")
        today = today or datetime.now().astimezone().date()
        with Session(self.engine) as session, session.begin():
            row = session.get(AllowanceSettingsRow, 1)
            if row is None:
                row = AllowanceSettingsRow(id=1, monthly_cap_micro_usd=0, updated_at=_now())
                session.add(row)
            row.monthly_cap_micro_usd = monthly_cap_micro_usd
            row.pacing_milli = round(pacing * MILLI)
            row.wrap_up_ppm = round(wrap_up_fraction * PPM)
            row.updated_at = _now()
            session.flush()
            self._apply_to_open_scopes(session, row, today)
        return self.settings() or {}

    # Scopes -----------------------------------------------------------------------------
    @staticmethod
    def _apply_to_open_scopes(session: Session, settings: AllowanceSettingsRow, today: date) -> None:
        """Give the month and day in progress the new caps; held amounts are never changed."""
        month = session.get(AllowanceScopeRow, month_scope(today), with_for_update=True)
        if month is None:
            return  # the first reservation creates both scopes from the new settings
        month.cap_micro_usd = settings.monthly_cap_micro_usd
        month.wrap_up_ppm = settings.wrap_up_ppm
        day = session.get(AllowanceScopeRow, day_scope(today), with_for_update=True)
        if day is not None:
            # Pace from what earlier days used, so today's own spending is not counted twice.
            day.cap_micro_usd = paced_day_cap(
                month.cap_micro_usd,
                month.held_micro_usd - day.held_micro_usd,
                today,
                settings.pacing_milli,
            )
            day.wrap_up_ppm = settings.wrap_up_ppm

    def _ensure_scopes(self, session: Session, today: date) -> list[str] | None:
        settings = session.get(AllowanceSettingsRow, 1)
        if settings is None:
            return None
        m_id, d_id = month_scope(today), day_scope(today)
        month = session.get(AllowanceScopeRow, m_id)
        if month is None:
            month = AllowanceScopeRow(
                scope_id=m_id,
                kind="month",
                cap_micro_usd=settings.monthly_cap_micro_usd,
                wrap_up_ppm=settings.wrap_up_ppm,
                held_micro_usd=0,
                created_at=_now(),
            )
            session.add(month)
            session.flush()
        if session.get(AllowanceScopeRow, d_id) is None:
            session.add(
                AllowanceScopeRow(
                    scope_id=d_id,
                    kind="day",
                    cap_micro_usd=paced_day_cap(
                        month.cap_micro_usd, month.held_micro_usd, today, settings.pacing_milli
                    ),
                    wrap_up_ppm=settings.wrap_up_ppm,
                    held_micro_usd=0,
                    created_at=_now(),
                )
            )
            session.flush()
        return sorted([m_id, d_id])  # fixed lock order

    # Reserve / settle -------------------------------------------------------------------
    def reserve(
        self,
        action_id: str,
        amount_micro_usd: int,
        *,
        wrap_up: bool = False,
        label: str | None = None,
        today: date | None = None,
    ) -> AllowanceDecision:
        """Atomically reserve `amount` in the month and day scopes, or reserve nothing."""
        if amount_micro_usd < 0:
            raise ValueError("Reservation must be nonnegative")
        today = today or datetime.now().astimezone().date()
        # Fix the month and day scopes (and the day's paced cap) in their own commit, so a
        # denied first turn of the day does not roll the day's cap back and recompute it.
        try:
            with Session(self.engine) as session, session.begin():
                scope_ids = self._ensure_scopes(session, today)
        except IntegrityError:  # another worker created the same scope first
            with Session(self.engine) as session, session.begin():
                scope_ids = self._ensure_scopes(session, today)
        if scope_ids is None:
            return AllowanceDecision(True, action_id, 0, message="No allowance configured")
        try:
            with Session(self.engine) as session, session.begin():
                # A call that was refused before it was sent may be tried again under its name.
                session.execute(
                    delete(AllowanceReservationRow).where(
                        AllowanceReservationRow.action_id == action_id,
                        AllowanceReservationRow.state == "released",
                    )
                )
                session.add(
                    AllowanceReservationRow(
                        action_id=action_id,
                        scope_ids_json=json.dumps(scope_ids),
                        reserved_micro_usd=amount_micro_usd,
                        wrap_up=int(wrap_up),
                        label=(label or "")[:120] or None,
                        created_at=_now(),
                    )
                )
                session.flush()
                for scope_id in scope_ids:
                    scope = session.get(AllowanceScopeRow, scope_id)
                    limit = usable(scope.cap_micro_usd, scope.wrap_up_ppm, wrap_up)
                    ok = session.execute(
                        update(AllowanceScopeRow)
                        .where(
                            AllowanceScopeRow.scope_id == scope_id,
                            AllowanceScopeRow.held_micro_usd + amount_micro_usd <= limit,
                        )
                        .values(held_micro_usd=AllowanceScopeRow.held_micro_usd + amount_micro_usd)
                        .returning(AllowanceScopeRow.scope_id)
                    ).scalar_one_or_none()
                    if ok is None:
                        session.rollback()
                        return self._denial(action_id, amount_micro_usd, scope_id, wrap_up, today)
        except IntegrityError:
            raise ValueError(f"Allowance action {action_id!r} already exists") from None
        return AllowanceDecision(
            True, action_id, amount_micro_usd, snapshot=self.snapshot(today=today)
        )

    def _denial(
        self, action_id: str, amount: int, scope_id: str, wrap_up: bool, today: date
    ) -> AllowanceDecision:
        snap = self.snapshot(today=today)
        level = snap["month"] if scope_id.startswith("month:") else snap["day"]
        uncertain = level["uncertain_micro_usd"]
        fits_full = level["held_micro_usd"] + amount <= level["cap_micro_usd"]
        fits_without_holds = level["held_micro_usd"] - uncertain + amount <= usable(
            level["cap_micro_usd"], round(snap["wrap_up_fraction"] * PPM), wrap_up
        )
        usd = amount / PPM
        if uncertain and fits_without_holds:
            kind: DenialKind = "hold"
            message = (
                f"Paused: ${uncertain / PPM:.4f} is held for earlier turns whose usage is unknown. "
                "Settle them, then try again."
            )
        elif not wrap_up and fits_full:
            kind = "wrap_up_reserved"
            message = (
                f"Only the wrap-up reserve is left in this {level['kind']}. Send this turn as a "
                "wrap-up to use it for a final answer, or use a local model."
            )
        elif scope_id.startswith("day:") and snap["month"]["remaining_micro_usd"] >= amount:
            kind = "pacing"
            message = (
                f"Today's share of the monthly allowance is used (this turn needs up to ${usd:.4f}). "
                "It refills tomorrow; local models stay free."
            )
        else:
            kind = "exhausted"
            message = (
                f"The monthly allowance cannot cover this turn (up to ${usd:.4f}). "
                "Raise the allowance, lower the turn's cap, or use a local model."
            )
        return AllowanceDecision(False, action_id, 0, kind, scope_id, message, snap)

    @staticmethod
    def _claim(session: Session, action_id: str, *states: str, **values: Any) -> Row | None:
        """Change a reservation only if it is still in one of `states`, and return it.

        The state check and the change are one statement, so of two callers that arrive
        together exactly one gets the row and may change the month and day totals.
        """
        return session.execute(
            update(AllowanceReservationRow)
            .where(
                AllowanceReservationRow.action_id == action_id,
                AllowanceReservationRow.state.in_(states),
            )
            .values(**values)
            .returning(
                AllowanceReservationRow.scope_ids_json,
                AllowanceReservationRow.reserved_micro_usd,
                AllowanceReservationRow.label,
            )
            .execution_options(synchronize_session=False)
        ).one_or_none()

    @staticmethod
    def _adjust(session: Session, scope_ids_json: str, delta: int) -> None:
        for scope_id in sorted(json.loads(scope_ids_json)):
            session.execute(
                update(AllowanceScopeRow)
                .where(AllowanceScopeRow.scope_id == scope_id)
                .values(held_micro_usd=AllowanceScopeRow.held_micro_usd + delta)
            )

    def settle(
        self, action_id: str, actual_micro_usd: int | None, *, reason: str | None = None
    ) -> str:
        """Settle known cost (reclaiming surplus) or keep the full hold when cost is unknown.

        `reason` is a short code for why the cost is unknown, shown next to the hold.
        """
        with Session(self.engine) as session, session.begin():
            values: dict[str, Any] = {"state": "uncertain", "settled_at": _now()}
            if actual_micro_usd is not None:
                values |= {"state": "settled", "settled_micro_usd": actual_micro_usd}
            row = self._claim(session, action_id, "reserved", **values)
            if row is None:
                current = session.get(AllowanceReservationRow, action_id)
                return current.state if current is not None else "missing"
            if actual_micro_usd is not None:
                self._adjust(
                    session, row.scope_ids_json, actual_micro_usd - row.reserved_micro_usd
                )
            elif reason:
                label = f"{(row.label or 'turn')[:70]}{REASON_MARK}{reason[:40]}"
                self._claim(session, action_id, "uncertain", label=label)
            return values["state"]

    def tighten_uncertain_hold(self, action_id: str, bounded_micro_usd: int) -> str:
        """Stage-2 EOHT: monotonically ratchet an uncertain hold down to certified r_obs <= r_pre."""
        if bounded_micro_usd < 0:
            raise ValueError("Observational bound must be nonnegative")
        with Session(self.engine) as session, session.begin():
            # Writing first locks the row, so the amount read back cannot change underneath.
            row = self._claim(session, action_id, "uncertain", state="uncertain")
            if row is None:
                raise ValueError(f"Allowance action {action_id!r} is not uncertain")
            if bounded_micro_usd > row.reserved_micro_usd:
                raise ValueError("Observational bound cannot exceed existing hold")
            if bounded_micro_usd != row.reserved_micro_usd:
                self._claim(session, action_id, "uncertain", reserved_micro_usd=bounded_micro_usd)
                self._adjust(
                    session, row.scope_ids_json, bounded_micro_usd - row.reserved_micro_usd
                )
            return "uncertain"

    def reconcile(self, action_id: str, actual_micro_usd: int) -> str:
        """Replace an uncertain hold with trusted late cost (or the reservation, by an operator)."""
        if actual_micro_usd < 0:
            raise ValueError("Cost must be nonnegative")
        with Session(self.engine) as session, session.begin():
            row = self._claim(
                session,
                action_id,
                "uncertain",
                state="settled",
                settled_micro_usd=actual_micro_usd,
                settled_at=_now(),
            )
            if row is None:
                raise ValueError(f"Allowance action {action_id!r} is not uncertain")
            self._adjust(session, row.scope_ids_json, actual_micro_usd - row.reserved_micro_usd)
            return "settled"

    def release_unsent(self, action_id: str) -> bool:
        """Return a reservation whose turn never reached a provider."""
        with Session(self.engine) as session, session.begin():
            row = self._claim(
                session, action_id, "reserved", state="released", settled_at=_now()
            )
            if row is None:
                return False
            self._adjust(session, row.scope_ids_json, -row.reserved_micro_usd)
            return True

    def mark_interrupted(self) -> int:
        """After a restart, any still-reserved turn may have dispatched: keep it as uncertain."""
        with Session(self.engine) as session, session.begin():
            return session.execute(
                update(AllowanceReservationRow)
                .where(AllowanceReservationRow.state == "reserved")
                .values(state="uncertain", settled_at=_now())
                .execution_options(synchronize_session=False)
            ).rowcount

    # Reads ------------------------------------------------------------------------------
    def snapshot(self, *, today: date | None = None) -> dict[str, Any]:
        """Quiet-meter view: spent (known), held for unknown usage, in flight, and remaining."""
        today = today or datetime.now().astimezone().date()
        settings = self.settings()
        out: dict[str, Any] = {
            "configured": settings is not None,
            "date": today.isoformat(),
            "pacing": settings["pacing"] if settings else None,
            "wrap_up_fraction": settings["wrap_up_fraction"] if settings else 0.0,
        }
        with Session(self.engine) as session:
            for kind, scope_id in (("month", month_scope(today)), ("day", day_scope(today))):
                scope = session.get(AllowanceScopeRow, scope_id)
                if scope is None:
                    cap = (
                        settings["monthly_cap_micro_usd"]
                        if settings and kind == "month"
                        else None
                    )
                    out[kind] = None if cap is None else self._level(kind, scope_id, cap, 0, {})
                    continue
                out[kind] = self._level(
                    kind,
                    scope_id,
                    scope.cap_micro_usd,
                    scope.held_micro_usd,
                    self._totals(session, scope_id),
                )
        return out

    @staticmethod
    def _totals(session: Session, scope_id: str) -> dict[str, int]:
        """Micro-USD per state in one month or day, added up by the database."""
        amount = case(
            (AllowanceReservationRow.state == "settled", AllowanceReservationRow.settled_micro_usd),
            else_=AllowanceReservationRow.reserved_micro_usd,
        )
        rows = session.execute(
            select(AllowanceReservationRow.state, func.coalesce(func.sum(amount), 0))
            .where(AllowanceReservationRow.scope_ids_json.contains(f'"{scope_id}"', autoescape=True))
            .group_by(AllowanceReservationRow.state)
        )
        return {state: int(total) for state, total in rows}

    @staticmethod
    def _level(
        kind: str, scope_id: str, cap: int, held: int, totals: dict[str, int]
    ) -> dict[str, Any]:
        spent = totals.get("settled", 0)
        uncertain = totals.get("uncertain", 0)
        active = totals.get("reserved", 0)
        return {
            "kind": kind,
            "scope_id": scope_id,
            "cap_micro_usd": cap,
            "held_micro_usd": held,
            "spent_micro_usd": spent,
            "uncertain_micro_usd": uncertain,
            "in_flight_micro_usd": active,
            "remaining_micro_usd": max(0, cap - held),
            "over_cap": held > cap,
            # Accounting identity checked in tests and by the simulator (RQ1 audit).
            "identity_exact": held == spent + uncertain + active,
        }

    def uncertain_actions(self) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            rows = session.scalars(
                select(AllowanceReservationRow).where(AllowanceReservationRow.state == "uncertain")
            ).all()
            return [
                {
                    "action_id": r.action_id,
                    "held_micro_usd": r.reserved_micro_usd,
                    "label": (r.label or "").partition(REASON_MARK)[0] or None,
                    "reason": (r.label or "").partition(REASON_MARK)[2] or None,
                    "since": r.settled_at or r.created_at,
                }
                for r in rows
            ]

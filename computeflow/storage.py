"""Small durable request and ordered trace store for local development."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

from sqlalchemy import ForeignKey, Index, Integer, String, Text, create_engine, event, or_, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

# Stamped into SQLite's user_version. Raise it with every change to the stored format, so that
# the launcher backs up first and an older OpenFlow refuses data it does not understand.
SCHEMA_VERSION = 2


class NewerDatabaseError(ValueError):
    """The database was last opened by a newer OpenFlow."""


class Base(DeclarativeBase):
    pass


class ConversationRow(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    data_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))


class RequestRow(Base):
    __tablename__ = "requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(32))
    prompt_hash: Mapped[str] = mapped_column(String(64))
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))


class ChatIdempotencyRow(Base):
    __tablename__ = "chat_idempotency"
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))


class EventRow(Base):
    __tablename__ = "trace_events"
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(60))
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))


class ConfigRow(Base):
    __tablename__ = "request_configs"
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"), primary_key=True)
    config_json: Mapped[str] = mapped_column(Text)


class PolicyRow(Base):
    __tablename__ = "policy_versions"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    config_json: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40))


class ModelSettingRow(Base):
    __tablename__ = "model_settings"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    enabled: Mapped[int] = mapped_column(Integer)


class ProviderConnectionRow(Base):
    __tablename__ = "provider_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    config_json: Mapped[str] = mapped_column(Text)
    encrypted_key: Mapped[str] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    health: Mapped[str] = mapped_column(String(40), default="not_checked")
    created_at: Mapped[str] = mapped_column(String(40))


class ExperimentRow(Base):
    __tablename__ = "experiments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(32))
    config_json: Mapped[str] = mapped_column(Text)
    manifest_json: Mapped[str] = mapped_column(Text)
    metrics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))


class ExperimentItemRow(Base):
    __tablename__ = "experiment_items"
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id"), primary_key=True)
    item_key: Mapped[str] = mapped_column(String(150), primary_key=True)
    payload_json: Mapped[str] = mapped_column(Text)


class LedgerRow(Base):
    __tablename__ = "budget_ledgers"
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"), primary_key=True)
    budget_json: Mapped[str] = mapped_column(Text)
    held_tokens: Mapped[int] = mapped_column(Integer, default=0)
    held_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    consumed_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    consumed_micro_usd: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    verification_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    held_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    usage_status: Mapped[str] = mapped_column(String(40), default="known")
    violations_json: Mapped[str] = mapped_column(Text, default="[]")


class ReservationRow(Base):
    __tablename__ = "budget_reservations"
    __table_args__ = (Index("ix_budget_reservations_request_state", "request_id", "state"),)
    action_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("budget_ledgers.request_id"))
    plan_json: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="reserved")
    settled_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    settled_micro_usd: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    reserved_latency_ms: Mapped[int] = mapped_column(Integer, default=0)


class Store:
    def __init__(self, database_url: str | None = None):
        url = database_url or os.getenv("COMPUTEFLOW_DATABASE_URL", "sqlite:///./computeflow.db")
        database = make_url(url).database if url.startswith("sqlite") else None
        if database and database != ":memory:" and not Path(database).exists():
            # Conversations are stored as plain text, so only this user may read the file.
            os.close(os.open(database, os.O_CREAT | os.O_WRONLY, 0o600))
        self.engine = create_engine(
            url,
            connect_args={"check_same_thread": False, "timeout": 15.0}
            if url.startswith("sqlite")
            else {},
        )
        self._lock = RLock()
        if url.startswith("sqlite"):
            # Overwrite deleted content instead of leaving it readable in free pages.
            event.listen(
                self.engine,
                "connect",
                lambda connection, _record: connection.execute("PRAGMA secure_delete=ON").close(),
            )
            with self.engine.connect() as conn:
                found = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
            if found > SCHEMA_VERSION:
                self.engine.dispose()
                raise NewerDatabaseError(
                    "This data was last used by a newer OpenFlow. Update OpenFlow to open it."
                )
        Base.metadata.create_all(self.engine)  # Replace with Alembic migrations at CF-006.
        if url.startswith("sqlite"):
            with self.engine.begin() as conn:
                if ":memory:" not in url:
                    conn.exec_driver_sql("PRAGMA journal_mode=WAL")
                conn.exec_driver_sql("PRAGMA busy_timeout=5000")
                cols = {
                    row[1]
                    for row in conn.exec_driver_sql("PRAGMA table_info(budget_ledgers)").all()
                }
                if "tool_calls" not in cols:
                    conn.exec_driver_sql(
                        "ALTER TABLE budget_ledgers ADD COLUMN tool_calls INTEGER DEFAULT 0"
                    )
                if "held_latency_ms" not in cols:
                    conn.exec_driver_sql(
                        "ALTER TABLE budget_ledgers ADD COLUMN held_latency_ms INTEGER DEFAULT 0"
                    )
                res_cols = {
                    row[1]
                    for row in conn.exec_driver_sql("PRAGMA table_info(budget_reservations)").all()
                }
                if "settled_tokens" not in res_cols:
                    conn.exec_driver_sql(
                        "ALTER TABLE budget_reservations ADD COLUMN settled_tokens INTEGER"
                    )
                if "settled_micro_usd" not in res_cols:
                    conn.exec_driver_sql(
                        "ALTER TABLE budget_reservations ADD COLUMN settled_micro_usd INTEGER"
                    )
                if "reserved_latency_ms" not in res_cols:
                    conn.exec_driver_sql(
                        "ALTER TABLE budget_reservations ADD COLUMN reserved_latency_ms INTEGER DEFAULT 0"
                    )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_budget_reservations_request_state "
                    "ON budget_reservations (request_id, state)"
                )
                conn.exec_driver_sql(f"PRAGMA user_version={SCHEMA_VERSION}")

    def check(self) -> None:
        """Raise when the database cannot be read."""
        with self.engine.connect() as conn:
            conn.execute(select(RequestRow.id).limit(1)).first()

    def create(self, request_id: str, prompt_hash: str, config: dict | None = None) -> None:
        with Session(self.engine) as session:
            session.add(
                RequestRow(
                    id=request_id,
                    status="queued",
                    prompt_hash=prompt_hash,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
            session.commit()
            if config is not None:
                session.add(ConfigRow(request_id=request_id, config_json=json.dumps(config)))
                session.commit()

    def has_chat_key(self, key_hash: str) -> bool:
        with Session(self.engine) as session:
            return session.get(ChatIdempotencyRow, key_hash) is not None

    def claim_chat(self, key_hash: str, payload_hash: str) -> tuple[bool, dict]:
        """Unique database claim precedes dispatch, including across Store instances.

        An orphan claim is deliberately retained: a crash is not proof of no spend.
        Raw keys and request bodies are never stored here.
        """
        with Session(self.engine) as session:
            try:
                session.add(ChatIdempotencyRow(
                    key_hash=key_hash, payload_hash=payload_hash,
                    created_at=datetime.now(UTC).isoformat(),
                ))
                session.commit()
                claimed = True
            except IntegrityError:
                session.rollback()
                claimed = False
            row = session.get(ChatIdempotencyRow, key_hash)
            if row is None:
                raise RuntimeError("Idempotency claim could not be read")
            return claimed, {
                "payload_hash": row.payload_hash, "request_id": row.request_id,
                "response": json.loads(row.response_json) if row.response_json else None,
                "created_at": row.created_at,
            }

    def link_chat(self, key_hash: str, request_id: str) -> None:
        with Session(self.engine) as session:
            row = session.get(ChatIdempotencyRow, key_hash)
            row.request_id = request_id
            session.commit()

    def release_chat_claim(self, key_hash: str) -> None:
        """Free a key whose request was refused before one was created, so nothing was sent."""
        with Session(self.engine) as session:
            row = session.get(ChatIdempotencyRow, key_hash)
            if row is not None and row.request_id is None:
                session.delete(row)
                session.commit()

    def finish_chat(self, key_hash: str, response: dict) -> None:
        with Session(self.engine) as session:
            row = session.get(ChatIdempotencyRow, key_hash)
            row.response_json = json.dumps(response)
            session.commit()

    def event(self, request_id: str, event_type: str, payload: dict) -> None:
        with self._lock, Session(self.engine) as session, session.begin():
            # Row-lock parent request so concurrent PostgreSQL workers serialize sequence numbers.
            session.scalars(
                select(RequestRow).where(RequestRow.id == request_id).with_for_update()
            ).first()
            latest = session.scalars(
                select(EventRow.sequence)
                .where(EventRow.request_id == request_id)
                .order_by(EventRow.sequence.desc())
                .limit(1)
            ).first()
            session.add(
                EventRow(
                    request_id=request_id,
                    sequence=(latest or 0) + 1,
                    event_type=event_type,
                    payload_json=json.dumps(payload),
                    created_at=datetime.now(UTC).isoformat(),
                )
            )

    def finish(self, request_id: str, status: str, result_json: str) -> None:
        with Session(self.engine) as session:
            row = session.get(RequestRow, request_id)
            row.status = status
            row.result_json = result_json
            session.commit()

    def get(self, request_id: str) -> dict | None:
        with Session(self.engine) as session:
            row = session.get(RequestRow, request_id)
            return self._request_record(row) if row else None

    @staticmethod
    def _request_record(row: RequestRow) -> dict:
        return {
            "request_id": row.id,
            "status": row.status,
            "result": json.loads(row.result_json) if row.result_json else None,
            "created_at": row.created_at,
        }

    def set_status(self, request_id: str, status: str) -> None:
        with Session(self.engine) as session:
            row = session.get(RequestRow, request_id)
            if row is None:
                raise KeyError(request_id)
            row.status = status
            session.commit()

    def list_requests(self, limit: int = 100, status: str | None = None) -> list[dict]:
        with Session(self.engine) as session:
            query = select(RequestRow).order_by(RequestRow.created_at.desc()).limit(limit)
            if status:
                query = query.where(RequestRow.status == status)
            return [self._request_record(row) for row in session.scalars(query)]

    def add_policy(self, policy_id: str, config: dict, checksum: str) -> dict:
        with Session(self.engine) as session:
            if session.get(PolicyRow, policy_id) is None:
                session.add(
                    PolicyRow(
                        id=policy_id,
                        config_json=json.dumps(config),
                        checksum=checksum,
                        created_at=datetime.now(UTC).isoformat(),
                    )
                )
                session.commit()
        return self.get_policy(policy_id)

    def get_policy(self, policy_id: str) -> dict | None:
        with Session(self.engine) as session:
            row = session.get(PolicyRow, policy_id)
            return (
                {
                    "id": row.id,
                    "config": json.loads(row.config_json),
                    "checksum": row.checksum,
                    "created_at": row.created_at,
                }
                if row
                else None
            )

    def list_policies(self) -> list[dict]:
        with Session(self.engine) as session:
            ids = list(session.scalars(select(PolicyRow.id).order_by(PolicyRow.created_at)))
        return [self.get_policy(policy_id) for policy_id in ids]

    def model_settings(self) -> dict[str, bool]:
        with Session(self.engine) as session:
            return {row.id: bool(row.enabled) for row in session.scalars(select(ModelSettingRow))}

    def set_model_enabled(self, model_id: str, enabled: bool) -> None:
        with Session(self.engine) as session:
            session.merge(ModelSettingRow(id=model_id, enabled=int(enabled)))
            session.commit()

    def recover_interrupted(self) -> int:
        # A workflow that already failed once can still have a call in flight at the next crash,
        # so look at the holds as well as at the request status.
        with Session(self.engine) as session:
            ids = list(
                session.scalars(
                    select(RequestRow.id).where(
                        or_(
                            RequestRow.status.in_(["queued", "planning", "executing"]),
                            RequestRow.id.in_(
                                select(ReservationRow.request_id).where(
                                    ReservationRow.state == "reserved"
                                )
                            ),
                        )
                    )
                )
            )
        for request_id in ids:
            self.event(
                request_id,
                "recovery_uncertain",
                {"reason": "process_restarted", "resubmitted": False, "usage_status": "unknown"},
            )
            self.set_status(request_id, "failed")
            with Session(self.engine) as session:
                wallet = session.get(LedgerRow, request_id)
                if wallet is not None:
                    pending = list(
                        session.scalars(
                            select(ReservationRow).where(
                                ReservationRow.request_id == request_id,
                                ReservationRow.state == "reserved",
                            )
                        )
                    )
                    if pending:
                        wallet.usage_status = "unknown"
                        wallet.consumed_tokens = None
                        wallet.consumed_micro_usd = None
                        for reservation in pending:
                            reservation.state = "uncertain"
                        session.commit()
        with Session(self.engine) as session:
            for experiment in session.scalars(
                select(ExperimentRow).where(ExperimentRow.status.in_(["queued", "running"]))
            ):
                experiment.status = "interrupted"
            session.commit()
        return len(ids)

    def create_experiment(self, experiment_id: str, config: dict, manifest: dict) -> None:
        with Session(self.engine) as session:
            session.add(
                ExperimentRow(
                    id=experiment_id,
                    status="queued",
                    config_json=json.dumps(config),
                    manifest_json=json.dumps(manifest),
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
            session.commit()

    def experiment(self, experiment_id: str) -> dict | None:
        with Session(self.engine) as session:
            row = session.get(ExperimentRow, experiment_id)
            if row is None:
                return None
            items = list(
                session.scalars(
                    select(ExperimentItemRow)
                    .where(ExperimentItemRow.experiment_id == experiment_id)
                    .order_by(ExperimentItemRow.item_key)
                )
            )
            return {
                "id": row.id,
                "status": row.status,
                "config": json.loads(row.config_json),
                "manifest": json.loads(row.manifest_json),
                "created_at": row.created_at,
                "metrics": json.loads(row.metrics_json) if row.metrics_json else None,
                "items": [json.loads(item.payload_json) for item in items],
            }

    def list_experiments(self) -> list[dict]:
        with Session(self.engine) as session:
            ids = list(
                session.scalars(select(ExperimentRow.id).order_by(ExperimentRow.created_at.desc()))
            )
        return [
            {k: v for k, v in self.experiment(exp_id).items() if k != "items"} for exp_id in ids
        ]

    def save_experiment_item(self, experiment_id: str, key: str, item: dict) -> None:
        with Session(self.engine) as session:
            session.merge(
                ExperimentItemRow(
                    experiment_id=experiment_id, item_key=key, payload_json=json.dumps(item)
                )
            )
            session.commit()

    def update_experiment(
        self, experiment_id: str, status: str, metrics: dict | None = None
    ) -> None:
        with Session(self.engine) as session:
            row = session.get(ExperimentRow, experiment_id)
            row.status = status
            if metrics is not None:
                row.metrics_json = json.dumps(metrics)
            session.commit()

    def events(self, request_id: str, after: int = 0) -> list[dict]:
        with Session(self.engine) as session:
            rows = session.scalars(
                select(EventRow)
                .where(EventRow.request_id == request_id, EventRow.sequence > after)
                .order_by(EventRow.sequence)
            ).all()
            return [
                {
                    "request_id": row.request_id,
                    "sequence": row.sequence,
                    "event_type": row.event_type,
                    "payload": json.loads(row.payload_json),
                    "created_at": row.created_at,
                }
                for row in rows
            ]

    def recent_model_latency_stats(self, limit: int = 500) -> dict[str, dict[str, float | int]]:
        with Session(self.engine) as session:
            rows = session.scalars(
                select(EventRow.payload_json)
                .where(EventRow.event_type == "settled")
                .order_by(EventRow.created_at.desc(), EventRow.sequence.desc())
                .limit(limit)
            )
            samples: dict[str, list[float]] = {}
            for payload_json in rows:
                payload = json.loads(payload_json)
                model_id, elapsed = payload.get("model_id"), payload.get("latency_ms")
                if (
                    isinstance(model_id, str)
                    and isinstance(elapsed, (int, float))
                    and not isinstance(elapsed, bool)
                    and elapsed > 0
                    and payload.get("error") is None
                ):
                    samples.setdefault(model_id, []).append(float(elapsed))
        return {
            model_id: {
                "median_ms": sorted(values)[len(values) // 2],
                "observations": len(values),
            }
            for model_id, values in samples.items()
            if len(values) >= 3
        }

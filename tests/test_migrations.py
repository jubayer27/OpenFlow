from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def test_initial_migration_creates_empty_development_database(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'migrated.db'}"
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", database_url)
    command.upgrade(Config("alembic.ini"), "head")
    engine = create_engine(database_url)
    assert {
        "requests",
        "budget_ledgers",
        "budget_reservations",
        "trace_events",
        "experiments",
        "provider_connections",
        "chat_idempotency",
        "conversations",
    }.issubset(set(inspect(engine).get_table_names()))
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == "0004"
        )

import hashlib
import json
import sqlite3

import pytest
from cryptography.fernet import Fernet, InvalidToken
from test_connections import connection_config

from computeflow.backup import create_backup, restore_backup
from computeflow.connections import (
    ConnectionCreate,
    create_connection,
    list_connections,
    load_connection,
)
from computeflow.storage import Store


def test_pair_restore_preserves_multiple_connections_and_traces(tmp_path, monkeypatch):
    key = tmp_path / "original.key"
    monkeypatch.delenv("COMPUTEFLOW_VAULT_KEY", raising=False)
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(key))
    database = tmp_path / "original.db"
    store = Store(f"sqlite:///{database}")
    connections = [
        create_connection(store, ConnectionCreate.model_validate(connection_config(kind)))
        for kind in ("groq", "openrouter")
    ]
    store.create("saved-request", "hash")
    store.event("saved-request", "test_event", {"synthetic": True})
    store.finish("saved-request", "completed", '{}')
    store.engine.dispose()
    backup, restored = tmp_path / "backup", tmp_path / "restored"
    create_backup(database, backup, key)
    assert "test-only-secret-key" not in (backup / "computeflow.db").read_bytes().decode(
        errors="ignore"
    )
    restore_backup(backup, restored)
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(restored / "provider.key"))
    recovered = Store(f"sqlite:///{restored / 'computeflow.db'}")
    assert {c["id"] for c in list_connections(recovered)} == {c["id"] for c in connections}
    for connection in connections:
        assert load_connection(recovered, connection["id"])[1] == "test-only-secret-key"
    assert recovered.get("saved-request")["status"] == "completed"
    assert recovered.events("saved-request")[0]["event_type"] == "test_event"
    recovered.engine.dispose()
    assert restored.stat().st_mode & 0o077 == 0
    assert all(path.stat().st_mode & 0o077 == 0 for path in restored.iterdir())
    with pytest.raises(ValueError, match="must not exist"):
        restore_backup(backup, restored)


@pytest.mark.parametrize("failure", ["checksum", "wrong_key", "permissions", "symlink"])
def test_invalid_restore_leaves_destination_absent(tmp_path, monkeypatch, failure):
    monkeypatch.delenv("COMPUTEFLOW_VAULT_KEY", raising=False)
    key = tmp_path / "original.key"
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(key))
    database = tmp_path / "original.db"
    store = Store(f"sqlite:///{database}")
    create_connection(store, ConnectionCreate.model_validate(connection_config()))
    store.engine.dispose()
    backup = tmp_path / "backup"
    create_backup(database, backup, key)
    if failure == "checksum":
        (backup / "provider.key").write_bytes(Fernet.generate_key())
    elif failure == "wrong_key":
        replacement = Fernet.generate_key()
        (backup / "provider.key").write_bytes(replacement)
        manifest = json.loads((backup / "manifest.json").read_text())
        manifest["files"]["provider.key"] = hashlib.sha256(replacement).hexdigest()
        (backup / "manifest.json").write_text(json.dumps(manifest))
    elif failure == "permissions":
        (backup / "provider.key").chmod(0o644)
    else:
        (backup / "provider.key").unlink()
        (backup / "provider.key").symlink_to(key)
    destination = tmp_path / "restored"
    with pytest.raises((ValueError, OSError, InvalidToken)):
        restore_backup(backup, destination)
    assert not destination.exists()


def test_backup_failure_cleans_partial_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_KEY", Fernet.generate_key().decode())
    destination = tmp_path / "backup"
    with pytest.raises(sqlite3.OperationalError):
        create_backup(tmp_path / "missing.db", destination, tmp_path / "unused.key")
    assert not destination.exists()
    destination.mkdir()
    marker = destination / "keep"
    marker.write_text("existing data")
    with pytest.raises(ValueError, match="must not exist"):
        create_backup(tmp_path / "missing.db", destination, tmp_path / "unused.key")
    assert marker.read_text() == "existing data"


def test_mock_only_installation_can_backup_without_creating_source_vault(tmp_path, monkeypatch):
    monkeypatch.delenv("COMPUTEFLOW_VAULT_KEY", raising=False)
    database = tmp_path / "mock.db"
    store = Store(f"sqlite:///{database}")
    store.engine.dispose()
    missing_key = tmp_path / "not-created.key"
    create_backup(database, tmp_path / "backup", missing_key)
    restore_backup(tmp_path / "backup", tmp_path / "restored")
    assert not missing_key.exists()

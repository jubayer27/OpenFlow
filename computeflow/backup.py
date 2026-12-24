"""Private paired SQLite/vault snapshots for a stopped, single-user installation."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from computeflow.storage import SCHEMA_VERSION

FILES = ("computeflow.db", "provider.key")
AUTOMATIC_BACKUPS_KEPT = 3


def _private_read(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Backup secrets must be owned by this user with mode 0600")
        return source.read()


def _write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as target:
        target.write(data)


def _validate(database: Path, key: bytes) -> None:
    cipher = Fernet(key)
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Database integrity check failed")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"requests", "provider_connections", "budget_reservations"}.issubset(tables):
            raise ValueError("Not a supported ComputeFlow database")
        for (encrypted,) in db.execute("SELECT encrypted_key FROM provider_connections"):
            cipher.decrypt(encrypted.encode())


def create_backup(database: Path, destination: Path, vault_path: Path) -> None:
    """Caller must stop API/dashboard first; snapshots never alter the source store."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("Destination must not exist")
    key = (
        os.environ["COMPUTEFLOW_VAULT_KEY"].encode()
        if os.getenv("COMPUTEFLOW_VAULT_KEY")
        else (
            _private_read(vault_path)
            if vault_path.exists() or vault_path.is_symlink()
            else Fernet.generate_key()
        )
    )
    destination.mkdir(mode=0o700, parents=False)
    try:
        target = destination / "computeflow.db"
        _write(target, b"")
        with (
            closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(target)) as snapshot,
        ):
            source.backup(snapshot)
        _validate(target, key)
        _write(destination / "provider.key", key)
        manifest = {
            "format": "computeflow-local-backup-v1",
            "created_at": datetime.now(UTC).isoformat(),
            "files": {
                name: hashlib.sha256((destination / name).read_bytes()).hexdigest()
                for name in FILES
            },
        }
        _write(destination / "manifest.json", json.dumps(manifest, indent=2).encode())
    except BaseException:
        shutil.rmtree(destination)
        raise


def backup_before_update(database: Path, vault_path: Path) -> Path | None:
    """Copy data written by an older OpenFlow before this version changes it."""
    if not database.exists():
        return None
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        found = db.execute("PRAGMA user_version").fetchone()[0]
        empty = db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
    if empty or found >= SCHEMA_VERSION:
        return None
    folder = vault_path.parent / "Backups"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    destination = folder / f"before-update-{stamp}"
    create_backup(database, destination, vault_path)
    for old in sorted(folder.glob("before-update-*"))[:-AUTOMATIC_BACKUPS_KEPT]:
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
    return destination


def restore_backup(source: Path, destination: Path) -> None:
    """Validate the pair before restoring into a new private directory; never overwrite."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("Destination must not exist")
    manifest = json.loads(_private_read(source / "manifest.json"))
    if manifest.get("format") != "computeflow-local-backup-v1":
        raise ValueError("Unsupported backup format")
    contents = {name: _private_read(source / name) for name in FILES}
    if manifest.get("files") != {
        name: hashlib.sha256(value).hexdigest() for name, value in contents.items()
    }:
        raise ValueError("Backup checksum mismatch")
    # Validate the exact checked bytes, rather than re-opening a mutable source database.
    with tempfile.TemporaryDirectory(prefix="computeflow-restore-check-") as work:
        database = Path(work) / "computeflow.db"
        _write(database, contents["computeflow.db"])
        _validate(database, contents["provider.key"])
    destination.mkdir(mode=0o700, parents=False)
    try:
        for name, value in contents.items():
            _write(destination / name, value)
    except BaseException:
        shutil.rmtree(destination)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "restore", "before-update"))
    parser.add_argument(
        "destination", type=Path, nargs="?", help="New directory; parent must exist"
    )
    parser.add_argument("--database", type=Path, default=Path("computeflow.db"))
    parser.add_argument(
        "--vault", type=Path,
        default=Path(os.getenv("COMPUTEFLOW_VAULT_PATH", ".computeflow/provider.key")),
    )
    parser.add_argument("--source", type=Path, help="Backup directory for restore")
    parser.add_argument("--services-stopped", action="store_true", required=True)
    args = parser.parse_args()
    if args.action != "before-update" and args.destination is None:
        parser.error(f"{args.action} requires a destination")
    try:
        if args.action == "before-update":
            saved = backup_before_update(args.database, args.vault)
            if saved is not None:
                print(f"Your data was backed up before the update: {saved}")
            return
        if args.action == "create":
            create_backup(args.database, args.destination, args.vault)
        else:
            if args.source is None:
                parser.error("restore requires --source")
            restore_backup(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error, InvalidToken):
        # Do not expose database contents, encrypted values, keys or exception details.
        parser.exit(1, "Backup operation failed. Check paths, permissions, checksums and vault pair.\n")
    print("Backup operation completed; keep this directory private.")


if __name__ == "__main__":
    main()

"""One OpenFlow process per local database."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from computeflow.storage import Store

# Set by run_dashboard.py, which takes the same lock before its update backup and keeps it.
HELD_BY_LAUNCHER = "COMPUTEFLOW_DATABASE_LOCK_HELD"


class DatabaseInUse(RuntimeError):
    """Another OpenFlow process is using this database."""


@contextmanager
def only_user_of(store: Store) -> Iterator[None]:
    """Hold the database's lock file, or raise when another process already does."""
    url = store.engine.url
    if (
        os.name != "posix"
        or url.get_backend_name() != "sqlite"
        or not url.database
        or url.database == ":memory:"
        or os.getenv(HELD_BY_LAUNCHER) == "1"
    ):
        yield
        return
    import fcntl

    database = Path(url.database).resolve()
    path = database.with_name(f".{database.name}.openflow.lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DatabaseInUse(
                "Another OpenFlow is using this database. Stop it, or set another "
                "COMPUTEFLOW_DATABASE_URL."
            ) from None
        yield
    finally:
        os.close(fd)

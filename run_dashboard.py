"""Install and run OpenFlow on loopback using the repository dependency locks."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
STARTUP_TIMEOUT_SECONDS = 240
# The API gives open answers 20 seconds to finish, so that their real cost is recorded, and then
# up to 10 seconds to calls whose reader has already left.
OPEN_ANSWER_SECONDS = 20
STOP_TIMEOUT_SECONDS = OPEN_ANSWER_SECONDS + 15


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def is_computeflow_api(url: str, key: str = "") -> bool:
    endpoint = urllib.request.Request(f"{url}/health/ready")
    if key:
        endpoint.add_header("Authorization", f"Bearer {key}")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(endpoint, timeout=1.5) as response:
            payload = json.load(response)
            return (
                isinstance(payload, dict)
                and payload.get("status") == "ready"
                and "version" in payload
            )
    except (OSError, ValueError):
        return False


def data_environment(directory: Path | None, env: dict[str, str]) -> dict[str, str]:
    overrides = {
        key: env[key]
        for key in ("COMPUTEFLOW_DATABASE_URL", "COMPUTEFLOW_VAULT_PATH")
        if key in env
    }
    if overrides:
        if directory is not None or len(overrides) != 2:
            raise ValueError("Set both database and vault overrides together, or use --data-dir.")
        return overrides
    if directory is None:
        legacy_database = ROOT / "computeflow.db"
        legacy_vault = ROOT / ".computeflow/provider.key"
        if legacy_database.exists() or legacy_vault.exists():
            database, vault = legacy_database, legacy_vault
        else:
            if sys.platform == "darwin":
                parent = Path.home() / "Library/Application Support"
            else:
                parent = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            directory = parent / "OpenFlow"
    if directory is not None:
        directory = directory.expanduser().resolve()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.stat().st_mode & 0o077 or directory.stat().st_uid != os.getuid():
            raise ValueError(f"Choose a data directory owned by you with mode 0700: {directory}")
        database, vault = directory / "computeflow.db", directory / "provider.key"
    return {
        "COMPUTEFLOW_DATABASE_URL": f"sqlite:///{database}",
        "COMPUTEFLOW_VAULT_PATH": str(vault),
    }


def lock_local_database(url: str) -> IO[bytes]:
    import fcntl

    prefix = "sqlite:///"
    if not url.startswith(prefix) or "?" in url or url == f"{prefix}:memory:":
        raise ValueError("The local launcher requires a file-backed SQLite database URL.")
    database = (ROOT / url.removeprefix(prefix)).resolve()
    path = database.with_name(f".{database.name}.openflow.lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    stream = os.fdopen(fd, "r+b")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        stream.close()
        raise ValueError(
            "OpenFlow is already using this database. Choose another data directory."
        ) from error
    except OSError:
        stream.close()
        raise
    return stream


def required_program(name: str, env: dict[str, str]) -> str:
    path = shutil.which(name, path=env.get("PATH"))
    if path is None:
        raise ValueError(f"{name} is required on PATH. See docs/LOCAL_HOSTING.md.")
    return path


def wait_ready(url: str, process: subprocess.Popen, key: str, *, label: str) -> None:
    # A first start can spend minutes loading cold dependency files (for example from iCloud Drive).
    started = time.monotonic()
    notified = False
    while (elapsed := time.monotonic() - started) < STARTUP_TIMEOUT_SECONDS:
        if process.poll() is not None:
            raise RuntimeError(
                f"{label} exited during startup ({process.returncode}). Check its output above."
            )
        if is_computeflow_api(url, key):
            return
        if elapsed > 15 and not notified:
            notified = True
            print(f"{label} is still starting. A first start can take a few minutes.", flush=True)
        time.sleep(0.25)
    raise RuntimeError(f"{label} did not become ready at {url}. Check its output above.")


def stop(processes: list[subprocess.Popen]) -> None:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
    for process in reversed(processes):
        try:
            process.wait(timeout=STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install", action="store_true", help="Install locked Python/Node dependencies"
    )
    parser.add_argument("--build", action="store_true", help="Rebuild the production dashboard")
    parser.add_argument(
        "--no-browser", action="store_true", help="Print the local address without opening it"
    )
    parser.add_argument("--data-dir", type=Path, help="Private SQLite and vault directory")
    parser.add_argument(
        "--workspace-dir", type=Path, help="Local folder available to the file companion"
    )
    parser.add_argument(
        "--skip-backup",
        action="store_true",
        help="Start even if data from an older version cannot be backed up first",
    )
    parser.add_argument("--port", type=int, default=3000, help="Dashboard loopback port")
    parser.add_argument("--api-port", type=int, default=8000, help="API loopback port")
    args = parser.parse_args(argv)
    if (
        not all(1024 <= port <= 65535 for port in (args.port, args.api_port))
        or args.port == args.api_port
    ):
        parser.error("--port and --api-port must be distinct ports between 1024 and 65535")
    if os.name != "posix":
        parser.exit(
            1, "Use macOS, Linux, or a Linux environment in WSL. See docs/LOCAL_HOSTING.md.\n"
        )

    dashboard_url = f"http://{HOST}:{args.port}"
    api_url = f"http://{HOST}:{args.api_port}"
    env = os.environ.copy()
    procs: list[subprocess.Popen] = []
    database_lock = None
    try:
        for port in (args.port, args.api_port):
            if is_port_open(HOST, port):
                raise ValueError(
                    f"Port {port} is in use. Stop the other process or choose another port."
                )
        env.update(data_environment(args.data_dir, env))
        database_lock = lock_local_database(env["COMPUTEFLOW_DATABASE_URL"])
        requested_workspace = args.workspace_dir or env.get("COMPUTEFLOW_COMPANION_ROOT")
        if requested_workspace is None:
            workspace = (ROOT / env["COMPUTEFLOW_VAULT_PATH"]).resolve().parent / "Workspace"
            workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            workspace = Path(requested_workspace).expanduser().resolve()
            if not workspace.is_dir():
                raise ValueError(f"The companion workspace must be an existing folder: {workspace}")
        env["COMPUTEFLOW_COMPANION_ROOT"] = str(workspace)
        key = env.get("COMPUTEFLOW_API_KEY") or secrets.token_urlsafe(32)
        env.update(
            COMPUTEFLOW_API_KEY=key,
            COMPUTEFLOW_DATABASE_LOCK_HELD="1",
            COMPUTEFLOW_API_URL=api_url,
            COMPUTEFLOW_ALLOWED_HOSTS="127.0.0.1,localhost",
            COMPUTEFLOW_DASHBOARD_HOSTS="127.0.0.1,localhost",
            COMPUTEFLOW_ALLOWED_ORIGINS=f"{dashboard_url},http://localhost:{args.port}",
            NEXT_TELEMETRY_DISABLED="1",
        )
        npm = required_program("npm", env)
        node = required_program("node", env)
        if args.install:
            uv = required_program("uv", env)
            subprocess.run([uv, "sync", "--locked", "--no-dev"], cwd=ROOT, env=env, check=True)
            subprocess.run([npm, "ci"], cwd=ROOT, env=env, check=True)
        next_bin = ROOT / "node_modules/next/dist/bin/next"
        python = ROOT / ".venv/bin/python"
        if not next_bin.is_file() or not python.is_file():
            raise ValueError("Dependencies are missing. Run the launcher with --install.")
        dashboard_dir = ROOT / "apps/dashboard"
        if args.install or args.build or not (dashboard_dir / ".next/BUILD_ID").is_file():
            subprocess.run([npm, "run", "build:dashboard"], cwd=ROOT, env=env, check=True)

        database = ROOT / env["COMPUTEFLOW_DATABASE_URL"].removeprefix("sqlite:///")
        vault = ROOT / env["COMPUTEFLOW_VAULT_PATH"]
        backup = [python, "-m", "computeflow.backup", "before-update", "--services-stopped"]
        saved = subprocess.run(
            [*backup, "--database", database, "--vault", vault], cwd=ROOT, env=env, check=False
        )
        if saved.returncode and not args.skip_backup:
            raise ValueError(
                "Your data could not be backed up before the update, so nothing was changed. "
                "Free some disk space or check the data folder, or add --skip-backup."
            )

        api_process = subprocess.Popen(
            [
                str(python),
                "-m",
                "uvicorn",
                "computeflow.api:app",
                "--host",
                HOST,
                "--port",
                str(args.api_port),
                "--limit-concurrency",
                "100",
                "--timeout-graceful-shutdown",
                str(OPEN_ANSWER_SECONDS),
            ],
            cwd=ROOT,
            env=env,
            pass_fds=(database_lock.fileno(),),
        )
        procs.append(api_process)
        wait_ready(api_url, api_process, key, label="OpenFlow API")
        dashboard_process = subprocess.Popen(
            [node, str(next_bin), "start", "--hostname", HOST, "--port", str(args.port)],
            cwd=dashboard_dir,
            env=env,
        )
        procs.append(dashboard_process)
        wait_ready(f"{dashboard_url}/api", dashboard_process, "", label="OpenFlow dashboard")
        print(f"OpenFlow is ready at {dashboard_url}. Press Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(dashboard_url)
        while all(process.poll() is None for process in procs):
            time.sleep(0.5)
        raise RuntimeError("An OpenFlow service exited. Check its output above.")
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"OpenFlow: {error}", file=sys.stderr)
        return 1
    finally:
        try:
            stop(procs)
        finally:
            if database_lock is not None:
                database_lock.close()


def _interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)
    raise SystemExit(main())

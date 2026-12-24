"""Install OpenFlow as a new user would, use it once, restart it, and stop it.

Uses only the standard library and a temporary home directory. Sends no model request.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = "http://127.0.0.1:13000"
START_LIMIT_SECONDS = 900


def call(path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{DASHBOARD}/api{path}", data, {"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        return json.load(response)


def start(home: Path, *options: str) -> subprocess.Popen:
    # Keep the package caches of the real home, so that only OpenFlow's data is new.
    env = {
        "UV_CACHE_DIR": str(Path.home() / ".cache/uv"),
        "npm_config_cache": str(Path.home() / ".npm"),
        **os.environ,
        "HOME": str(home),
        "XDG_DATA_HOME": str(home / "data"),
    }
    process = subprocess.Popen(
        ["./openflow", "--no-browser", "--port", "13000", "--api-port", "18000", *options],
        cwd=ROOT, env=env, start_new_session=True,
    )
    deadline = time.monotonic() + START_LIMIT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit(f"OpenFlow stopped during startup with code {process.returncode}")
        try:
            if call("/health/ready")["status"] == "ready":
                return process
        except (OSError, ValueError, urllib.error.URLError):
            time.sleep(1)
    os.killpg(process.pid, signal.SIGKILL)
    raise SystemExit("OpenFlow did not become ready in time")


def stop(process: subprocess.Popen) -> None:
    process.send_signal(signal.SIGTERM)
    code = process.wait(timeout=30)
    if code != 0:
        raise SystemExit(f"OpenFlow stopped with code {code}")


def main() -> None:
    if any((ROOT / name).exists() for name in ("computeflow.db", ".computeflow")):
        raise SystemExit("Run this in a checkout that holds no OpenFlow data")
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder).resolve()
        process = start(home, "--install")
        try:
            chat = call("/v1/conversations", {})["id"]
            answer = call(f"/v1/conversations/{chat}/turns", {
                "turn_id": "first-start-1", "revision": 0, "content": "Hello",
                "computeflow": {"mode": "mock"},
            })
            if answer["turns"][0]["status"] != "completed":
                raise SystemExit(f"The demo message did not complete: {answer}")
        finally:
            stop(process)
        process = start(home)
        try:
            saved = [item["id"] for item in call("/v1/conversations")["conversations"]]
            if saved != [chat]:
                raise SystemExit("The conversation was lost after a restart")
        finally:
            stop(process)
        databases = list(home.rglob("computeflow.db"))
        if len(databases) != 1 or databases[0].parent.stat().st_mode & 0o077:
            raise SystemExit(f"Expected one private data folder, found {databases}")
    print("First start, restart and stop work on", sys.platform)


if __name__ == "__main__":
    main()

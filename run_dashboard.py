"""Start OpenFlow API and Dashboard (port 3000) and open browser."""

import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def is_computeflow_api(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/v1/policies", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> None:
    os.chdir(ROOT)
    stray_vault = ROOT.parent / ".computeflow"
    if stray_vault.exists() and (ROOT / ".computeflow" / "provider.key").exists():
        shutil.rmtree(stray_vault, ignore_errors=True)

    env = os.environ.copy()
    env["PATH"] = f"/opt/homebrew/opt/node@24/bin:/opt/homebrew/bin:{env.get('PATH', '')}"
    env["COMPUTEFLOW_VAULT_PATH"] = str(ROOT / ".computeflow" / "provider.key")
    env["COMPUTEFLOW_DATABASE_URL"] = f"sqlite:///{ROOT / 'computeflow.db'}"

    from computeflow.policies import ensure_defaults
    from computeflow.storage import Store

    ensure_defaults(Store())

    procs: list[subprocess.Popen] = []

    api_port = 8000
    if is_port_open("127.0.0.1", 8000) and not is_computeflow_api("http://127.0.0.1:8000"):
        api_port = 8001

    api_url = f"http://127.0.0.1:{api_port}"
    env["COMPUTEFLOW_API_URL"] = api_url

    if not is_computeflow_api(api_url):
        print(f"Starting ComputeFlow API on {api_url} ...")
        api_proc = subprocess.Popen(
            [
                str(ROOT / ".venv" / "bin" / "uvicorn"),
                "computeflow.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            cwd=str(ROOT),
            env=env,
        )
        procs.append(api_proc)
    else:
        print(f"ComputeFlow API already running on {api_url}")

    for _ in range(20):
        if is_computeflow_api(api_url):
            break
        time.sleep(0.3)

    if not is_port_open("127.0.0.1", 3000):
        print("Starting ComputeFlow Dashboard on http://127.0.0.1:3000 ...")
        dash_proc = subprocess.Popen(
            [
                "/opt/homebrew/opt/node@24/bin/node",
                str(ROOT / "node_modules" / ".bin" / "next"),
                "dev",
                "--hostname",
                "127.0.0.1",
                "--port",
                "3000",
            ],
            cwd=str(ROOT / "apps" / "dashboard"),
            env=env,
        )
        procs.append(dash_proc)
    else:
        print("ComputeFlow Dashboard already listening on http://127.0.0.1:3000")

    for _ in range(30):
        if is_port_open("127.0.0.1", 3000) and is_computeflow_api(api_url):
            break
        time.sleep(0.5)

    try:
        with urllib.request.urlopen("http://127.0.0.1:3000/api/v1/policies", timeout=3) as resp:
            print("Dashboard -> API proxy /api/v1/policies status:", resp.status)
    except Exception as exc:
        print("Dashboard proxy check note:", exc)

    subprocess.run(["/usr/bin/open", "http://127.0.0.1:3000"], check=False)
    print(f"Dashboard opened at http://127.0.0.1:3000 (backed by API {api_url})")

    for proc in procs:
        proc.wait()


if __name__ == "__main__":
    main()

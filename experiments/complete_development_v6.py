"""Continue the active v6 development through verification, fit and fresh paired calls.

No official-test dispatch. Stop on incomplete collection or any failed command.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "experiments/runs/nvidia-development-v6"


def step(script, *args):
    print(json.dumps({"step": script, "args": args}), flush=True)
    environment = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.run([sys.executable, str(ROOT / "experiments" / script), *args],
                   cwd=ROOT, env=environment, check=True)


def main():
    manifest_path = RUN / "development/0/collection/manifest.json"
    checksums_path = manifest_path.with_name("checksums.json")
    deadline = time.monotonic() + 7200
    while not (manifest_path.is_file() and checksums_path.is_file()):
        if time.monotonic() > deadline:
            raise TimeoutError("Development continuation stopped waiting; inspect original process and admissions")
        time.sleep(5)
    manifest = json.loads(manifest_path.read_text())
    if manifest["status"] != "completed" or manifest["unresolved_admissions"]:
        raise ValueError("Original collection is incomplete; no fitting or new dispatch is allowed")
    step("verify_development_v6.py")
    step("development_v6.py", "fit")
    step("development_v6.py", "evaluate")
    step("development_v6.py", "summarize")
    step("report_development_v6.py")
    step("confirmatory_readiness_v02.py")
    print(json.dumps({"development_workflow": "completed", "official_test_calls": 0,
                      "confirmatory_dispatch": "not attempted; independent review remains required"}), flush=True)


if __name__ == "__main__":
    main()

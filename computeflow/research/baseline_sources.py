"""Pin official comparison sources/licenses. Never import or execute upstream models."""

import argparse
import json
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.request import urlopen

from computeflow.research.data import file_hash
from computeflow.research.runner import write_json

METHODS = {
    "routellm": {"repo": "lm-sys/RouteLLM", "paper": "https://arxiv.org/abs/2406.18665",
        "files": ["LICENSE", "README.md", "pyproject.toml", "routellm/controller.py",
                  "routellm/routers/routers.py", "routellm/routers/matrix_factorization/model.py",
                  "routellm/calibrate_threshold.py"]},
    "automix": {"repo": "automix-llm/automix", "paper": "https://arxiv.org/abs/2310.12963",
        "files": ["LICENSE", "README.md", "requirements.txt", "setup.py",
                  "automix/automix_methods.py", "automix/main.py"]},
    "cascade-routing": {"repo": "eth-sri/cascade-routing", "paper": "https://arxiv.org/abs/2410.10347",
        "files": ["LICENSE", "README.md", "pyproject.toml", "requirements.txt",
                  "src/selection/api.py", "src/selection/cascade_router.py",
                  "src/selection/baseline_cascader.py", "src/selection/router.py",
                  "src/selection/cost_computer.py", "src/selection/quality_computer.py",
                  "src/selection/lambda_strategy.py"]},
}


def validate_snapshot(directory: Path, method: str, revision: str) -> dict:
    if method not in METHODS or not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Known method and exact source revision required")
    specification = METHODS[method]
    license_text = (directory / "LICENSE").read_text()
    if "Apache License" not in license_text or "Version 2.0" not in license_text:
        raise ValueError("Unexpected license: review before reuse")
    return {"method": method, "origin": "https://github.com/" + specification["repo"],
        "revision": revision, "paper": specification["paper"], "code_license": "Apache-2.0",
        "files_sha256": {name: file_hash(directory / name) for name in specification["files"]},
        "execution_status": "NOT_INTEGRATED_NOT_REPRODUCED",
        "remaining": ["paper/code-version alignment", "dependency environment lock and compatibility",
                      "checkpoint/data/embedding-model licenses", "model-pool-specific training/adaptation",
                      "development-only thresholds", "full router/verifier/provider cost accounting",
                      "reservation-backed runner adapter and offline trace checks", "independent sign-off"]}


def prepare_sources(destination: Path, verified_on: str) -> dict:
    if destination.exists():
        raise ValueError("Source package must not exist; preserve earlier revisions")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", verified_on):
        raise ValueError("Verification date must be YYYY-MM-DD")
    destination.mkdir(mode=0o700, parents=True)
    snapshots = []
    for method, specification in METHODS.items():
        repo = specification["repo"]
        revision = subprocess.check_output(["git", "ls-remote", f"https://github.com/{repo}.git", "HEAD"], text=True).split()[0]
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError("Could not resolve official HEAD")
        directory = destination / method
        directory.mkdir(mode=0o700)
        for name in specification["files"]:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with urlopen(f"https://raw.githubusercontent.com/{repo}/{revision}/{name}", timeout=30) as response:
                path.write_bytes(response.read())
        snapshots.append(validate_snapshot(directory, method, revision))
    manifest = {"version": "published-baseline-sources-v1", "verified_on": verified_on,
        "status": "SOURCES_PINNED_ADAPTERS_PENDING", "methods": snapshots,
        "upstream_code_executed": False, "provider_calls": 0,
        "notice": "Code-license checks do not approve checkpoint/data terms or establish reproduction"}
    write_json(destination / "SOURCES.json", manifest)
    return manifest


def verify_sources(directory: Path) -> dict:
    manifest = json.loads((directory / "SOURCES.json").read_text())
    if manifest.get("version") != "published-baseline-sources-v1":
        raise ValueError("Unexpected source manifest")
    methods = manifest.get("methods", [])
    if {m["method"] for m in methods} != set(METHODS) or len(methods) != len(METHODS):
        raise ValueError("Baseline method set mismatch")
    for method in methods:
        expected = validate_snapshot(directory / method["method"], method["method"], method["revision"])
        for field in ("origin", "paper", "code_license", "files_sha256", "execution_status"):
            if method[field] != expected[field]:
                raise ValueError("Baseline source/license identity mismatch")
        for name in method["files_sha256"]:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unsafe baseline artifact path")
    return {"sources_verified": True, "method_count": len(methods),
        "status": "SOURCES_PINNED_ADAPTERS_PENDING", "provider_calls": 0,
        "reproductions_completed": 0, "verified_on": manifest["verified_on"],
        "notice": "Internal source consistency only; adapters, model-specific artifacts and independent review pending"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verified-on")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.check_only:
        result = verify_sources(args.destination)
    else:
        if args.verified_on is None:
            parser.error("Acquisition requires --verified-on YYYY-MM-DD")
        result = prepare_sources(args.destination, args.verified_on)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

"""Offline source-pin checks; never upstream inference or published reproduction."""

import io
import json

import pytest

from computeflow.research.baseline_sources import (
    METHODS,
    prepare_sources,
    validate_snapshot,
    verify_sources,
)


@pytest.fixture
def source_package(tmp_path):
    snapshots = []
    for name, specification in METHODS.items():
        directory = tmp_path / name
        for filename in specification["files"]:
            path = directory / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Apache License\nVersion 2.0" if filename == "LICENSE"
                            else "Synthetic upstream fixture; must not be executed")
        snapshots.append(validate_snapshot(directory, name, "a" * 40))
    manifest = {"version": "published-baseline-sources-v1", "verified_on": "2026-10-07", "methods": snapshots}
    (tmp_path / "SOURCES.json").write_text(json.dumps(manifest))
    return tmp_path


def test_sources_do_not_claim_completed_reproductions(source_package):
    report = verify_sources(source_package)
    assert report["sources_verified"] and report["method_count"] == 3
    assert report["provider_calls"] == 0 and report["reproductions_completed"] == 0
    assert report["status"] == "SOURCES_PINNED_ADAPTERS_PENDING"


@pytest.mark.parametrize("case", ["file", "origin", "license", "revision", "false_reproduction", "extra_method"])
def test_tamper_and_wrong_identity_rejected(source_package, case):
    path = source_package / "SOURCES.json"
    data = json.loads(path.read_text())
    if case == "file":
        (source_package / "routellm/README.md").write_text("changed")
    elif case == "license":
        (source_package / "routellm/LICENSE").write_text("Unknown terms")
    elif case == "origin":
        data["methods"][0]["origin"] = "https://unrelated.example"
    elif case == "revision":
        data["methods"][0]["revision"] = "main"
    elif case == "false_reproduction":
        data["methods"][0]["execution_status"] = "REPRODUCED"
    else:
        data["methods"].append(data["methods"][0])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        verify_sources(source_package)


def test_download_pins_exact_urls_without_executing_upstream(tmp_path, monkeypatch):
    urls = []
    monkeypatch.setattr("computeflow.research.baseline_sources.subprocess.check_output",
                        lambda *args, **kwargs: "a" * 40 + "\tHEAD\n")

    def fetch(url, **kwargs):
        urls.append(url)
        return io.BytesIO(b"Apache License\nVersion 2.0" if url.endswith("/LICENSE")
                          else b"raise RuntimeError('Must never execute upstream fixture')")

    monkeypatch.setattr("computeflow.research.baseline_sources.urlopen", fetch)
    destination = tmp_path / "pins"
    manifest = prepare_sources(destination, "2026-10-07")
    assert len(urls) == 24 and all("/" + "a" * 40 + "/" in url for url in urls)
    assert not manifest["upstream_code_executed"]
    assert verify_sources(destination)["sources_verified"]
    with pytest.raises(ValueError, match="must not exist"):
        prepare_sources(destination, "2026-10-07")

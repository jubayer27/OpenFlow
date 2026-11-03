"""Offline provenance cross-checks: synthetic fixtures, not independent sign-off."""

import asyncio
import json
import tarfile
from pathlib import Path

import pytest

from computeflow.contracts import Usage
from computeflow.planner import estimate_tokens
from computeflow.provider import ProviderObservation
from computeflow.research.__main__ import init_demo
from computeflow.research.retained import audit_retained
from computeflow.research.review_receipts import exact_empirical_interval
from computeflow.research.runner import fit_study, run_study


@pytest.fixture
def retained(tmp_path, monkeypatch):
    async def generate(self, prompt, max_output_tokens, **kwargs):
        answer = '{"name":"ComputeFlow","category":"router"}'
        return ProviderObservation(answer, Usage(input_tokens=estimate_tokens(prompt),
                                   output_tokens=estimate_tokens(answer)), "stop")

    monkeypatch.setattr("computeflow.provider.MockProvider.generate", generate)
    init_demo(tmp_path / "demo")
    protocol = tmp_path / "demo/protocol.json"
    data = json.loads(protocol.read_text())
    data["systems"] = ["research-full", "model-only-v0"]
    protocol.write_text(json.dumps(data))
    collection, study, quality = tmp_path / "collect", tmp_path / "study", tmp_path / "quality.json"
    asyncio.run(run_study(protocol, collection, "collect"))
    fit_study(collection, quality)
    asyncio.run(run_study(protocol, study, "evaluate", quality_path=quality))
    archive = tmp_path / "source.tar.gz"
    provenance = json.loads((study / "provenance.json").read_text())
    root = Path(__file__).resolve().parents[1]
    with tarfile.open(archive, "w:gz") as output:
        for name in provenance["source_files"]:
            output.add(root / name, arcname=name)
    return study, protocol, quality, collection, archive


def test_replay_and_refit_against_retained_inputs(retained):
    report = audit_retained(*retained)
    assert report["all_consistent"] and report["paid_calls"] == 0
    assert report["observations_replayed"] == 12
    assert report["authentication_status"].startswith("pending")
    serialized = json.dumps(report)
    assert "ComputeFlow is a router" not in serialized
    assert '"category": "router"' not in serialized


def test_archive_disagreement_is_not_certified(retained):
    archive = retained[-1]
    with tarfile.open(archive, "w:gz"):
        pass
    report = audit_retained(*retained)
    assert not report["all_consistent"] and report["source_missing"]


def test_fitted_artifact_disagreement_is_reported(retained):
    quality = retained[2]
    artifact = json.loads(quality.read_text())
    artifact["source_rows_sha256"] = "changed"
    quality.write_text(json.dumps(artifact))
    report = audit_retained(*retained)
    assert not report["consistency_checks"]["quality_matches_run"]
    assert not report["consistency_checks"]["quality_refit_matches"]


def test_private_label_mutation_rejected_without_label_output(retained):
    labels = retained[1].parent / "labels.private.json"
    labels.write_text("{}")
    with pytest.raises(ValueError, match="Dataset checksum mismatch"):
        audit_retained(*retained)


def test_exact_resampling_sensitivity_oracle():
    assert exact_empirical_interval([-1, 1], .05) == pytest.approx([-.925, .925])
    assert exact_empirical_interval([0, 0, 0], .0125) == [0, 0]
    with pytest.raises(ValueError):
        exact_empirical_interval([0], .05)

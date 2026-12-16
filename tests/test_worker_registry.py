from copy import deepcopy

import pytest
from pydantic import ValidationError

from computeflow.generation import GenerationSettings
from computeflow.registry import MODELS
from computeflow.worker_registry import (
    CapabilityRequest,
    WorkerRecord,
    WorkerRegistry,
    accept_worker,
)


def record():
    return WorkerRecord.model_validate(
        {
            "worker_id": "fixture-small",
            "descriptor": MODELS[0].model_dump(),
            "settings": GenerationSettings().model_dump(),
            "adapter_sha256": "a" * 64,
            "source_url": "https://example.invalid/fixture",
            "source_sha256": "b" * 64,
            "verified_on": "2026-11-12",
            "license_or_terms": "artificial fixture",
            "price_status": "documented_paid",
            "quota_status": "available",
            "tools_status": "unsupported",
            "schema_status": "unsupported",
        }
    )


def check(r, **kwargs):
    options = {
        "expected_binding_sha256": r.binding_sha256(),
        "current_descriptor": r.descriptor,
        "current_settings": r.settings,
        "adapter_sha256": r.adapter_sha256,
        "verification_date": "2026-11-12",
    }
    options.update(kwargs)
    return accept_worker(
        r, CapabilityRequest(input_tokens=8, output_tokens=16, free_only=False), **options
    )


def test_offline_acceptance_is_not_dispatch_or_quality_evidence():
    result = check(record())
    assert result["offline_contract_accepted"]
    assert not result["dispatch_supported"]
    assert not result["capabilities_empirically_verified"]
    assert result["provider_calls"] == 0


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"expected_binding_sha256": "0" * 64}, "binding_mismatch"),
        ({"adapter_sha256": "0" * 64}, "adapter_drift"),
        ({"verification_date": "2026-11-13"}, "stale_source_verification"),
        ({"current_settings": GenerationSettings(temperature=0.5)}, "settings_drift"),
        ({"current_descriptor": MODELS[1]}, "descriptor_drift"),
    ],
)
def test_drift_rejected(changes, reason):
    assert reason in check(record(), **changes)["reasons"]


def test_unknown_cost_quota_never_free():
    data = record().model_dump()
    data.update(price_status="unknown", quota_status="unknown")
    r = WorkerRecord.model_validate(data)
    result = accept_worker(
        r,
        CapabilityRequest(input_tokens=8, output_tokens=16),
        expected_binding_sha256=r.binding_sha256(),
        current_descriptor=r.descriptor,
        current_settings=r.settings,
        adapter_sha256=r.adapter_sha256,
        verification_date=r.verified_on,
    )
    assert {"unknown_price", "free_only_not_verified", "quota_unavailable_or_unknown"} <= set(
        result["reasons"]
    )


def test_caps_and_adapter_tools_schema_rejected():
    r = record()
    result = accept_worker(
        r,
        CapabilityRequest(
            input_tokens=8192,
            output_tokens=2048,
            needs_tools=True,
            needs_schema=True,
            free_only=False,
        ),
        expected_binding_sha256=r.binding_sha256(),
        current_descriptor=r.descriptor,
        current_settings=r.settings,
        adapter_sha256=r.adapter_sha256,
        verification_date=r.verified_on,
    )
    assert len(result["reasons"]) == 4


def test_contradictions_extra_fields_and_duplicate_ids_rejected():
    data = record().model_dump()
    data["api_key"] = "must-not-enter-contract"
    with pytest.raises(ValidationError):
        WorkerRecord.model_validate(data)
    data.pop("api_key")
    data["price_status"] = "documented_free"
    with pytest.raises(ValidationError):
        WorkerRecord.model_validate(data)
    r = record().model_dump()
    with pytest.raises(ValidationError):
        WorkerRegistry.model_validate(
            {
                "schema_version": "worker-registry-v1",
                "revision": "fixture",
                "workers": [r, deepcopy(r)],
            }
        )


def test_hosted_alias_is_not_immutable_revision():
    data = record().model_dump()
    data["descriptor"].update(synthetic=False, provider_model_id="hosted/alias")
    r = WorkerRecord.model_validate(data)
    assert "hosted_revision_unpinned" in check(r)["reasons"]

"""CF-060 offline worker identity/capability acceptance, no dispatch or credentials."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from computeflow.contracts import ModelDescriptor
from computeflow.generation import GenerationSettings
from computeflow.learned_selector import fingerprint


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Descriptor(ModelDescriptor):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Settings(GenerationSettings):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class WorkerRecord(Strict):
    worker_id: str = Field(min_length=1)
    descriptor: Descriptor
    settings: Settings
    adapter_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_url: str = Field(pattern=r"^https://")
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    verified_on: str
    license_or_terms: str = Field(min_length=1)
    hosted_revision: str | None = None
    price_status: Literal["unknown", "documented_free", "documented_paid"]
    quota_status: Literal["unknown", "available", "exhausted"]
    tools_status: Literal["unknown", "supported", "unsupported"]
    schema_status: Literal["unknown", "supported", "unsupported"]

    @model_validator(mode="after")
    def consistent(self):
        date.fromisoformat(self.verified_on)
        d = self.descriptor
        if not (0 < d.output_limit <= d.context_limit):
            raise ValueError("Invalid descriptor limits")
        if min(d.input_micro_usd_per_1k, d.output_micro_usd_per_1k) < 0:
            raise ValueError("Negative price")
        if self.price_status == "documented_free" and (
            d.input_micro_usd_per_1k or d.output_micro_usd_per_1k
        ):
            raise ValueError("Free declaration contradicts descriptor")
        if d.supports_tools != (self.tools_status == "supported"):
            raise ValueError("Tool capability contradiction")
        if d.supports_schema != (self.schema_status == "supported"):
            raise ValueError("Schema capability contradiction")
        return self

    def binding_sha256(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class WorkerRegistry(Strict):
    schema_version: Literal["worker-registry-v1"]
    revision: str = Field(min_length=1)
    workers: list[WorkerRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self):
        for values in (
            [w.worker_id for w in self.workers],
            [w.descriptor.id for w in self.workers],
        ):
            if len(set(values)) != len(values):
                raise ValueError("Duplicate worker/descriptor identity")
        return self


class CapabilityRequest(Strict):
    modality: Literal["text"] = "text"
    input_tokens: int = Field(ge=1)
    output_tokens: int = Field(ge=1)
    needs_tools: bool = False
    needs_schema: bool = False
    free_only: bool = True


def accept_worker(
    record: WorkerRecord,
    request: CapabilityRequest,
    *,
    expected_binding_sha256: str,
    current_descriptor: ModelDescriptor,
    current_settings: GenerationSettings,
    adapter_sha256: str,
    verification_date: str,
) -> dict:
    """Detect stale/mismatched declarations. Passing is NOT live authorization.

    No implicit capability inference from model names or provider defaults. The
    current compatible adapter has no tool/schema payload support even when a
    model's advertised capability says supported.
    """
    date.fromisoformat(verification_date)
    reasons = []
    d = record.descriptor
    checks = {
        "binding_mismatch": record.binding_sha256() == expected_binding_sha256,
        "descriptor_drift": d.model_dump() == current_descriptor.model_dump(),
        "settings_drift": record.settings.model_dump() == current_settings.model_dump(),
        "adapter_drift": record.adapter_sha256 == adapter_sha256,
        "stale_source_verification": record.verified_on == verification_date,
        "disabled_worker": d.enabled,
        "context_limit_exceeded": request.input_tokens + request.output_tokens <= d.context_limit,
        "output_limit_exceeded": request.output_tokens <= d.output_limit,
        "unknown_price": record.price_status != "unknown",
        "quota_unavailable_or_unknown": record.quota_status == "available",
    }
    reasons.extend(name for name, passed in checks.items() if not passed)
    if request.free_only and record.price_status != "documented_free":
        reasons.append("free_only_not_verified")
    if request.needs_tools:
        reasons.append("tool_payload_not_supported_by_current_adapter")
    if request.needs_schema:
        reasons.append("schema_payload_not_supported_by_current_adapter")
    if d.usage_semantics != "output_includes_reasoning":
        reasons.append("unsupported_usage_semantics")
    if not d.synthetic:
        if not d.provider_model_id:
            reasons.append("missing_provider_model_identity")
        if not record.hosted_revision:
            reasons.append("hosted_revision_unpinned")
        if record.settings.enable_thinking is not None and not (
            d.provider_model_id or ""
        ).startswith("nvidia/nemotron-3"):
            reasons.append("unsupported_thinking_configuration")
    return {
        "worker_id": record.worker_id,
        "binding_sha256": record.binding_sha256(),
        "offline_contract_accepted": not reasons,
        "reasons": reasons,
        "dispatch_supported": False,
        "capabilities_empirically_verified": False,
        "provider_calls": 0,
    }

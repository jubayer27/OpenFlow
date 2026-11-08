"""Versioned public contracts and strict budget validation."""

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AccountingMode(StrEnum):
    STRICT = "strict"
    BEST_EFFORT = "best_effort"


class RequestStatus(StrEnum):
    QUEUED = "queued"
    PLANNING = "planning"
    EXECUTING = "executing"
    COMPLETED = "completed"
    BUDGET_EXHAUSTED = "budget_exhausted"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    PROVIDER_FAILED = "provider_failed"
    ABSTAINED = "abstained"
    CANCELLED = "cancelled"
    FAILED = "failed"


class ComputeBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_cost_usd: Decimal | None = None
    max_latency_ms: int | None = 30_000
    max_total_tokens: int | None = 4096
    max_model_calls: int = Field(default=1, le=20)
    max_tool_calls: int = 0
    max_verification_calls: int = 0
    accounting_mode: AccountingMode = AccountingMode.STRICT

    @field_validator("max_cost_usd")
    @classmethod
    def valid_cost(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("max_cost_usd must be finite and nonnegative")
        return value

    @field_validator(
        "max_latency_ms",
        "max_total_tokens",
        "max_model_calls",
        "max_tool_calls",
        "max_verification_calls",
    )
    @classmethod
    def nonnegative(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("budget limits must be nonnegative")
        return value


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=100_000)


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=100_000)
    messages: list[ChatMessage] | None = Field(default=None, min_length=1, max_length=100)
    constraints: ComputeBudget = Field(default_factory=ComputeBudget)
    policy: str = "computeflow-v0"
    routing_priority: Literal["balanced", "cost", "speed", "quality"] = "balanced"
    metadata: dict[str, Any] = Field(default_factory=dict)
    model_pool: list[str] | None = None
    expected_format: Literal["text", "json"] = "text"
    task_family: Literal["general", "math", "extraction", "coding"] | None = None
    execution_mode: Literal["mock", "live"] = "mock"
    mock_scenario: Literal[
        "success",
        "format_failure",
        "recoverable_failure",
        "truncation",
        "delay",
        "unknown_usage",
        "failure",
    ] = "success"

    @model_validator(mode="after")
    def consistent_messages(self):
        if self.messages is not None and self.prompt != context_text(self.messages):
            raise ValueError("prompt must equal the canonical complete message context")
        return self


def context_text(messages: list[ChatMessage]) -> str:
    # JSON escaping makes role/content boundaries unambiguous for hashing and
    # estimation. This is an estimate, not a provider tokenizer guarantee.
    import json
    return json.dumps([m.model_dump() for m in messages], ensure_ascii=False, separators=(",", ":"))


class ChatComputeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["mock", "live"] = "mock"
    policy: str = "computeflow-v0"
    routing_priority: Literal["balanced", "cost", "speed", "quality"] = "balanced"
    max_cost_usd: Decimal | None = None
    max_latency_ms: int = Field(default=30_000, ge=1)
    max_model_calls: int = Field(default=1, ge=1, le=20)

    @field_validator("max_cost_usd")
    @classmethod
    def valid_cost(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("max_cost_usd must be finite and nonnegative")
        return value


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = "computeflow/auto"
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    max_tokens: int = Field(default=128, ge=1, le=32_768)
    temperature: float = Field(default=1.0, ge=0, le=2)
    stream: bool = False
    computeflow: ChatComputeOptions = Field(default_factory=ChatComputeOptions)

    @field_validator("temperature")
    @classmethod
    def supported_temperature(cls, value: float) -> float:
        if value != 1.0:
            raise ValueError("Only the default temperature (1.0) is currently supported")
        return value


class TaskProfile(BaseModel):
    family: str
    difficulty: float = Field(ge=0, le=1)
    context_tokens: int = Field(ge=0)
    output_token_estimate: int = Field(ge=1)
    profiler_version: str = "rules-v0"
    uncertainty: float = Field(default=0.5, ge=0, le=1)


class ModelDescriptor(BaseModel):
    id: str
    provider: str
    tier: str
    context_limit: int
    output_limit: int
    input_micro_usd_per_1k: int
    output_micro_usd_per_1k: int
    price_snapshot_id: str
    enabled: bool = True
    supports_schema: bool = False
    supports_tools: bool = False
    usage_semantics: str = "output_includes_reasoning"
    synthetic: bool = True
    provider_model_id: str | None = None
    token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    input_token_overhead: int = Field(default=256, ge=0, le=100_000)


class Usage(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    known: bool = True
    reported_cost_micro_usd: int | None = Field(default=None, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class Plan(BaseModel):
    revision: int = 1
    model_id: str
    tier: str
    max_output_tokens: int
    estimated_input_tokens: int
    reserved_tokens: int
    reserved_micro_usd: int
    reason: str
    routing_priority: Literal["balanced", "cost", "speed", "quality"] = "balanced"
    selection_basis: str = "difficulty_tier_estimate"
    observed_latency_ms: float | None = None
    latency_observation_count: int | None = None
    estimate_status: str = "synthetic_mock"
    verification: str = "none"
    quality_hat: float | None = None
    quality_lower: float | None = None
    quality_upper: float | None = None
    calibration_revision: str | None = None
    rejected_alternatives: list[dict[str, str]] = Field(default_factory=list)


class PolicyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9 _-]+$")
    routing_mode: Literal[
        "adaptive",
        "static",
        "always_small",
        "always_medium",
        "always_large",
        "cascade",
        "model_only",
        "calibrated",
        "task_aware",
        "compound",
        "bard_sr",
    ] = "adaptive"
    small_threshold: float = Field(default=0.3, ge=0, le=1)
    large_threshold: float = Field(default=0.7, ge=0, le=1)
    max_steps: int = Field(default=6, ge=1, le=20)
    adaptive_tokens: bool = True
    verification_enabled: bool = True
    escalation_enabled: bool = True
    escalation_output_allowance: int | None = Field(default=None, ge=1, le=32768)
    quality_artifact_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    quality_cost_weight_per_usd: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    quality_token_weight_per_1k: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    minimum_quality_gain: float = Field(default=0.01, ge=0, le=1)
    quality_target: float = Field(default=0.9, ge=0, le=1)
    uncertainty_enabled: bool = True
    verification_mode: Literal["always", "selective"] = "always"

    @field_validator("large_threshold")
    @classmethod
    def ordered_thresholds(cls, value: float, info) -> float:
        if value <= info.data.get("small_threshold", 0):
            raise ValueError("large threshold must be above small threshold")
        return value


class UtilityEstimate(BaseModel):
    validity: Literal["valid", "invalid", "unchecked"]
    quality_hat: float | None = None
    quality_lower: float | None = None
    quality_upper: float | None = None
    uncertainty: float = 1.0
    calibration_revision: str | None = None
    signal: str
    failure_category: str | None = None
    correctness: str = "not_evaluated"


class ExecuteResult(BaseModel):
    request_id: str
    trace_id: str
    status: RequestStatus
    answer: str | None = None
    stop_reason: str
    profile: TaskProfile
    initial_plan: Plan | None = None
    final_plan: Plan | None = None
    usage: Usage | None = None
    cost_micro_usd: int | None = None
    budget: dict[str, Any]
    uncertainty: str = "mock response is not externally scored"
    cost_basis: str = "synthetic_prices"
    elapsed_ms: float = 0
    plans: list[Plan] = Field(default_factory=list)
    evaluations: list[UtilityEstimate] = Field(default_factory=list)
    violations: list[str] = Field(default_factory=list)
    policy_revision: str = "computeflow-v0"
    synthetic: bool = True


class TraceEvent(BaseModel):
    request_id: str
    sequence: int
    event_type: str
    payload: dict[str, Any]
    created_at: str


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="Synthetic engineering comparison", min_length=1, max_length=100)
    dataset: Literal["synthetic-extraction-v1"] = "synthetic-extraction-v1"
    systems: list[str] = Field(
        default_factory=lambda: ["always-small-v0", "static-router-v0", "computeflow-v0"],
        min_length=1,
        max_length=7,
    )
    repeats: int = Field(default=1, ge=1, le=5)
    seed: int = 42
    global_max_cost_usd: Decimal = Decimal("0.50")
    constraints: ComputeBudget = Field(
        default_factory=lambda: ComputeBudget(
            max_cost_usd=Decimal("0.01"), max_model_calls=3, max_verification_calls=3
        )
    )

    @field_validator("global_max_cost_usd")
    @classmethod
    def finite_global_cap(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value < 0:
            raise ValueError("global cost cap must be finite and nonnegative")
        return value

    @field_validator("systems")
    @classmethod
    def unique_systems(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("systems must be distinct")
        return value

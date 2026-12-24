"""Versioned public contracts and strict budget validation."""

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)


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


class ImageUrlSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_800_000)
    detail: Literal["auto", "low", "high"] = "auto"

    @field_validator("url")
    @classmethod
    def valid_image_url(cls, value: str) -> str:
        import re

        if value.startswith("https://"):
            if len(value) > 2048 or any(ch.isspace() for ch in value):
                raise ValueError("HTTPS image URLs must be <= 2048 chars with no whitespace")
            return value
        if re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$", value):
            return value
        raise ValueError("Image URL must use https:// or a base64 data:image/* URI")


class ContentPart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text", "image_url"]
    text: str | None = Field(default=None, max_length=100_000)
    image_url: ImageUrlSpec | None = None

    @model_validator(mode="after")
    def valid_part(self):
        if self.type == "text":
            if not self.text or self.image_url is not None:
                raise ValueError("Text content part requires non-empty text and no image_url")
        elif self.image_url is None or self.text is not None:
            raise ValueError("Image content part requires image_url and no text")
        return self


class ToolFunctionCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    arguments: str = Field(max_length=50_000)


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    type: Literal["function"] = "function"
    function: ToolFunctionCall


class ToolFunctionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    description: str = Field(default="", max_length=2000)
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class ToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["function"] = "function"
    function: ToolFunctionSpec


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[ContentPart] | None = None
    tool_calls: list[ToolCall] | None = Field(default=None, max_length=32)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def valid_message(self):
        if isinstance(self.content, str):
            if len(self.content) < 1 or len(self.content) > 100_000:
                raise ValueError("Message text content must be 1..100000 characters")
        elif isinstance(self.content, list):
            if len(self.content) < 1 or len(self.content) > 16:
                raise ValueError("Multimodal content list must contain 1..16 parts")
        elif self.content is None and not (self.role == "assistant" and self.tool_calls):
            raise ValueError("Message content is required unless assistant returns tool_calls")
        if self.role == "tool" and not self.tool_call_id:
            raise ValueError("Tool role messages require tool_call_id")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("Only assistant messages may include tool_calls")
        return self


def message_text(message: ChatMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    if isinstance(message.content, list):
        return "\n".join(
            part.text if part.type == "text" and part.text else "[image]"
            for part in message.content
        )
    if message.tool_calls:
        return " ".join(tc.function.name for tc in message.tool_calls)
    return ""


def count_message_images(messages: list[ChatMessage] | None) -> int:
    if not messages:
        return 0
    total = 0
    for msg in messages:
        if isinstance(msg.content, list):
            total += sum(1 for part in msg.content if part.type == "image_url")
    return total


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=100_000)
    messages: list[ChatMessage] | None = Field(default=None, min_length=1, max_length=100)
    tools: list[ToolDefinition] | None = Field(default=None, max_length=32)
    tool_choice: Literal["auto", "none", "required"] | None = None
    constraints: ComputeBudget = Field(default_factory=ComputeBudget)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    policy: str = "computeflow-v0"
    routing_priority: Literal["balanced", "cost", "speed", "quality"] = "balanced"
    metadata: dict[str, Any] = Field(default_factory=dict)
    model_pool: list[str] | None = None
    preferred_initial_model_id: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    ollama_reasoning_effort: Literal["none"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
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
    # estimation. Binary image payloads are hashed to avoid bloating context text
    # while preserving deterministic request identity.
    import hashlib
    import json

    canonical = []
    for msg in messages:
        if isinstance(msg.content, str) and msg.tool_calls is None and msg.tool_call_id is None:
            canonical.append({"role": msg.role, "content": msg.content})
            continue
        item: dict[str, Any] = {"role": msg.role}
        if isinstance(msg.content, list):
            parts = []
            for part in msg.content:
                if part.type == "text":
                    parts.append({"type": "text", "text": part.text})
                elif part.image_url is not None:
                    img_hash = hashlib.sha256(part.image_url.url.encode("utf-8")).hexdigest()[:16]
                    parts.append(
                        {
                            "type": "image_url",
                            "image_sha256": img_hash,
                            "detail": part.image_url.detail,
                        }
                    )
            item["content"] = parts
        elif msg.content is not None:
            item["content"] = msg.content
        if msg.tool_calls is not None:
            item["tool_calls"] = [tc.model_dump() for tc in msg.tool_calls]
        if msg.tool_call_id is not None:
            item["tool_call_id"] = msg.tool_call_id
        canonical.append(item)
    return json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))


class ChatComputeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["mock", "live"] = "mock"
    # Omit legacy defaults so persisted Chat retry fingerprints retain their existing shape.
    provider_scope: Literal["local", "zero_price", "cloud_and_local", "cloud_planner"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    history_pairs: int | None = Field(default=None, ge=0, le=12, exclude_if=lambda value: value is None)
    policy: str = "computeflow-v0"
    routing_priority: Literal["balanced", "cost", "speed", "quality"] = "balanced"
    max_cost_usd: Decimal | None = None
    max_latency_ms: int = Field(default=30_000, ge=1)
    max_model_calls: int = Field(default=1, ge=1, le=20)
    max_tool_calls: int = Field(default=0, ge=0, le=20)
    # CF-162: a wrap-up turn may use the allowance's graceful-completion reserve.
    wrap_up: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    escalate_on_low_confidence: bool | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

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
    tools: list[ToolDefinition] | None = Field(default=None, max_length=32)
    tool_choice: Literal["auto", "none", "required"] | None = None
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
    # Upper bound on the text's own tokens; used for live reservations, not stored in traces.
    input_token_bound: int = Field(default=0, ge=0, exclude=True)


class ModelDescriptor(BaseModel):
    id: str
    provider: str
    tier: str
    context_limit: int
    output_limit: int
    input_micro_usd_per_1k: int
    output_micro_usd_per_1k: int
    price_snapshot_id: str
    # CF-168 provider billing classes for prompt caching. None = the provider bills no such
    # class. Reservations price input at the highest declared input rate, because a call's
    # billing class is not known before dispatch (CF-171 measured writes on 99.9% of long
    # input and no reads on repeated prefixes).
    cached_input_micro_usd_per_1k: int | None = Field(default=None, ge=0)
    cache_write_micro_usd_per_1k: int | None = Field(default=None, ge=0)
    extended_cache_write_micro_usd_per_1k: int | None = Field(default=None, ge=0)
    # The provider may bill cache writes, but the owner has not entered their price. Kept out of
    # dumps, so that saved catalogs and their checksums do not change.
    cache_write_price_missing: bool = Field(default=False, exclude=True)
    enabled: bool = True
    supports_schema: bool = False
    supports_tools: bool = False
    supports_vision: bool = False
    usage_semantics: str = "output_includes_reasoning"
    synthetic: bool = True
    provider_model_id: str | None = None
    token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    input_token_overhead: int = Field(default=256, ge=0, le=100_000)
    # Most input tokens the provider bills for one image.
    max_tokens_per_image: int = Field(default=512, ge=0, le=1_000_000)


class Usage(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    known: bool = True
    reported_cost_micro_usd: int | None = Field(default=None, ge=0)
    # CF-168: subsets of input_tokens billed as cached reads / cache writes, when the
    # provider reports them (None = not reported).
    cached_input_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens: int | None = Field(default=None, ge=0)
    extended_cache_write_tokens: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _billing_classes_within_input(self):
        classed = (
            (self.cached_input_tokens or 0)
            + (self.cache_write_tokens or 0)
            + (self.extended_cache_write_tokens or 0)
        )
        if classed > self.input_tokens:
            raise ValueError("Cached and cache-write tokens exceed input tokens")
        return self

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
    initial_selector_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    initial_selector_bindings_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    initial_selector_fallback: Literal["abstain", "rule"] = "abstain"
    continuation_controller_family: Literal["heuristic", "logistic", "mlp", "gbdt"] = "heuristic"
    continuation_controller_revision: Literal["v2", "v3"] = "v2"

    @model_validator(mode="after")
    def pinned_initial_selector(self):
        if (self.initial_selector_sha256 is None) != (
            self.initial_selector_bindings_sha256 is None
        ):
            raise ValueError("Initial selector and worker bindings must both be pinned")
        if self.initial_selector_sha256 is not None and self.routing_mode != "compound":
            raise ValueError("Initial selector is supported only by compound policies")
        if self.initial_selector_sha256 is None and self.initial_selector_fallback != "abstain":
            raise ValueError("Selector fallback requires a pinned selector")
        if self.continuation_controller_family != "heuristic" and self.routing_mode != "compound":
            raise ValueError("Continuation controller family is supported only by compound policies")
        return self

    @model_serializer(mode="wrap")
    def preserve_existing_policy_snapshots(self, handler):
        data = handler(self)
        if self.initial_selector_sha256 is None:
            for key in (
                "initial_selector_sha256", "initial_selector_bindings_sha256",
                "initial_selector_fallback",
            ):
                data.pop(key, None)
        if self.continuation_controller_family == "heuristic":
            data.pop("continuation_controller_family", None)
        if self.continuation_controller_revision == "v2":
            data.pop("continuation_controller_revision", None)
        return data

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
    provider_error: str | None = None
    request_id: str
    trace_id: str
    status: RequestStatus
    answer: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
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

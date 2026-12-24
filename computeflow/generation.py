"""Explicit, task-local provider settings; never arbitrary provider payloads."""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class GenerationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    enable_thinking: bool | None = None
    http_timeout_seconds: float = Field(default=30, gt=0, le=300)
    stop_on_provider_error: bool = False


class NamedFunction(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    name: str = Field(min_length=1, max_length=128)


class NamedToolChoice(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    type: Literal["function"]
    function: NamedFunction


class ResponseFormat(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    type: Literal["text", "json_object", "json_schema"]
    json_schema: dict[str, Any] | None = None


class CallOptions(BaseModel):
    """Per-call settings a client sent through the workflow proxy.

    Kept apart from GenerationSettings, whose serialized form is part of saved study records.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    stop: tuple[str, ...] = Field(default=(), max_length=8)
    response_format: ResponseFormat | None = None
    named_tool: NamedToolChoice | None = None


_call_options: ContextVar[CallOptions] = ContextVar(
    "provider_call_options", default=CallOptions()  # noqa: B039 -- frozen immutable model
)


def current_call_options() -> CallOptions:
    return _call_options.get()


@contextmanager
def call_options(options: CallOptions):
    token = _call_options.set(options)
    try:
        yield
    finally:
        _call_options.reset(token)


_settings: ContextVar[GenerationSettings] = ContextVar(
    "provider_generation_settings", default=GenerationSettings()  # noqa: B039 -- frozen immutable model
)


def current_settings() -> GenerationSettings:
    return _settings.get()


@contextmanager
def provider_settings(settings: GenerationSettings):
    token = _settings.set(settings)
    try:
        yield
    finally:
        _settings.reset(token)


@contextmanager
def patient_http():
    """Wait up to 300 seconds for a provider's next bytes, unless a study set its own time.

    A local model can need more than the 30-second default to load, and a buffered answer sends
    nothing until it is complete. The request's own deadline still applies.
    """
    settings = current_settings()
    if settings.http_timeout_seconds != GenerationSettings().http_timeout_seconds:
        yield
        return
    with provider_settings(settings.model_copy(update={"http_timeout_seconds": 300.0})):
        yield

"""Explicit, task-local provider settings; never arbitrary provider payloads."""
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import BaseModel, ConfigDict, Field


class GenerationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    enable_thinking: bool | None = None
    http_timeout_seconds: float = Field(default=30, gt=0, le=300)
    stop_on_provider_error: bool = False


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

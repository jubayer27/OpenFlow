"""Deterministic mock adapter with failure and unknown-usage fixtures."""

import asyncio
import json
from dataclasses import dataclass

from computeflow.contracts import Usage
from computeflow.planner import estimate_tokens


@dataclass(frozen=True)
class ProviderObservation:
    answer: str | None
    usage: Usage | None
    finish_reason: str
    error: str | None = None


class MockProvider:
    async def generate(
        self,
        prompt: str,
        max_output_tokens: int,
        *,
        model_id: str = "mock-small",
        scenario: str = "success",
        expected_format: str = "text",
        attempt: int = 1,
    ) -> ProviderObservation:
        await asyncio.sleep(0.25)
        if "[mock:delay]" in prompt or scenario == "delay":
            await asyncio.sleep(5)
        if "[mock:fail]" in prompt or scenario == "failure":
            return ProviderObservation(None, None, "error", "synthetic_provider_failure")
        if scenario == "recoverable_failure" and attempt == 1:
            return ProviderObservation(
                None,
                Usage(input_tokens=estimate_tokens(prompt), output_tokens=0),
                "error",
                "synthetic_transient_failure",
            )
        answer = (
            json.dumps({"name": "ComputeFlow", "category": "router"})
            if expected_format == "json"
            else f"Mock response ({model_id}): {prompt[:200]}"
        )
        if scenario == "format_failure" and attempt == 1:
            answer = '{"name": "ComputeFlow", broken'
        if scenario == "truncation":
            answer = "Synthetic long response. " * 40
        needed = estimate_tokens(answer)
        output_tokens = min(needed, max_output_tokens)
        if needed > max_output_tokens:
            answer = answer.encode("utf-8")[: output_tokens * 3].decode("utf-8", errors="ignore")
        usage = (
            None
            if "[mock:unknown-usage]" in prompt or scenario == "unknown_usage"
            else Usage(input_tokens=estimate_tokens(prompt), output_tokens=output_tokens)
        )
        return ProviderObservation(
            answer, usage, "stop" if needed <= max_output_tokens else "length"
        )

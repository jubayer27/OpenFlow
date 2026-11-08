"""Zero-API-cost discriminative step-structure, equation, and schema verifiers.

Replaces syntax-only checking with tri-state trajectory diagnosis:
- 'truncated': generation hit length cap or produced empty content
- 'unverified_bare': model collapsed to a single-line bare answer without steps
- 'step_verified': decomposed multi-step derivation with valid terminal format
- 'equation_mismatch': intermediate step arithmetic contradicts LHS = RHS
- 'format_invalid': malformed JSON or unparseable terminal marker
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.tools import (
    POST_DERIVATION_OUTPUT_RE,
    STANDALONE_HASH_NUM_RE,
    audit_step_equations,
    strict_numeric_parse,
    synthesize_and_normalize,
)

StepState = Literal[
    "step_verified",
    "unverified_bare",
    "truncated",
    "equation_mismatch",
    "format_invalid",
]


class StepVerificationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: StepState
    validity: Literal["valid", "invalid", "unchecked"]
    step_count: int = Field(ge=0)
    has_delimiter: bool
    strict_format_valid: bool
    normalized_format_valid: bool
    equations_checked: int = Field(ge=0)
    equation_mismatch_count: int = Field(ge=0)
    confidence: float = Field(ge=0.0, le=1.0)
    signal: str
    failure_category: str | None = None


def extract_verified_prefix_steps(answer: str | None, max_steps: int = 8) -> list[str]:
    """Extract clean intermediate reasoning lines prior to truncation or error."""
    if not answer:
        return []
    lines = [
        line.strip()
        for line in answer.splitlines()
        if line.strip() and not line.strip().startswith("####")
    ]
    verified: list[str] = []
    for line in lines[:max_steps]:
        _, mismatches = audit_step_equations(line)
        if mismatches:
            break
        verified.append(line)
    return verified


def verify_step_structure(
    prompt: str,
    answer: str | None,
    finish_reason: str,
    *,
    error: str | None = None,
    expected_format: str = "text",
    task_family: str | None = None,
    reasoning_tokens: int = 0,
) -> StepVerificationResult:
    """Discriminatively verify intermediate step structure and terminal format."""
    if error or finish_reason == "error":
        return StepVerificationResult(
            state="truncated",
            validity="invalid",
            step_count=0,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.0,
            signal="provider_error",
            failure_category="provider_failure",
        )

    if answer is None or not answer.strip():
        return StepVerificationResult(
            state="truncated",
            validity="invalid",
            step_count=0,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.0,
            signal="finish_reason_length",
            failure_category="insufficient_tokens",
        )

    if finish_reason == "length":
        lines = [ln for ln in answer.splitlines() if ln.strip()]
        if len(lines) >= 3 and STANDALONE_HASH_NUM_RE.search(answer):
            eq_checked, eq_mismatches = audit_step_equations(answer)
            normalized = synthesize_and_normalize(
                prompt, answer, expected_format=expected_format, task_family=task_family or "math"
            )
            if not eq_mismatches and strict_numeric_parse(normalized) is not None:
                return StepVerificationResult(
                    state="step_verified",
                    validity="valid",
                    step_count=len(lines),
                    has_delimiter=True,
                    strict_format_valid=strict_numeric_parse(answer) is not None,
                    normalized_format_valid=True,
                    equations_checked=eq_checked,
                    equation_mismatch_count=0,
                    confidence=0.90,
                    signal="post_delimiter_length_recovered",
                )
        return StepVerificationResult(
            state="truncated",
            validity="invalid",
            step_count=len(lines),
            has_delimiter="####" in answer,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.0,
            signal="finish_reason_length",
            failure_category="insufficient_tokens",
        )

    stripped = answer.strip()
    nonempty_lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    reasoning_prefix = stripped.split("####", 1)[0] if "####" in stripped else ""
    reasoning_lines = [ln.strip() for ln in reasoning_prefix.splitlines() if ln.strip()]
    step_count = len(reasoning_lines) if "####" in stripped else max(0, len(nonempty_lines) - 1)

    if expected_format == "json" or task_family == "extraction":
        strict_ok = False
        try:
            parsed = json.loads(stripped)
            strict_ok = isinstance(parsed, dict) and len(parsed) > 0
        except (ValueError, TypeError):
            strict_ok = False
        normalized = synthesize_and_normalize(
            prompt, stripped, expected_format="json", task_family=task_family
        )
        norm_ok = False
        if normalized:
            try:
                parsed_norm = json.loads(normalized)
                norm_ok = isinstance(parsed_norm, dict) and len(parsed_norm) > 0
            except (ValueError, TypeError):
                norm_ok = False
        if strict_ok or norm_ok:
            return StepVerificationResult(
                state="step_verified",
                validity="valid",
                step_count=step_count,
                has_delimiter=True,
                strict_format_valid=strict_ok,
                normalized_format_valid=norm_ok,
                equations_checked=0,
                equation_mismatch_count=0,
                confidence=0.92 if strict_ok else 0.85,
                signal="json_parse",
            )
        return StepVerificationResult(
            state="format_invalid",
            validity="invalid",
            step_count=step_count,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.0,
            signal="json_parse",
            failure_category="format_failure",
        )

    is_math_or_reasoning = (
        task_family in ("math", "reasoning")
        or "####" in prompt
        or "####" in stripped
    )
    if is_math_or_reasoning:
        has_delim = "####" in stripped
        strict_val = strict_numeric_parse(stripped) if has_delim else None
        normalized = synthesize_and_normalize(
            prompt, stripped, expected_format=expected_format, task_family=task_family or "math"
        )
        norm_val = strict_numeric_parse(normalized) if normalized else None
        eq_checked, eq_mismatches = audit_step_equations(stripped)

        if eq_mismatches:
            return StepVerificationResult(
                state="equation_mismatch",
                validity="invalid",
                step_count=step_count,
                has_delimiter=has_delim,
                strict_format_valid=strict_val is not None,
                normalized_format_valid=norm_val is not None,
                equations_checked=eq_checked,
                equation_mismatch_count=len(eq_mismatches),
                confidence=0.20,
                signal="step_equation_mismatch",
                failure_category="arithmetic_inconsistency",
            )

        if (
            (step_count >= 1 or reasoning_tokens >= 32)
            and has_delim
            and (strict_val is not None or norm_val is not None)
        ):
            return StepVerificationResult(
                state="step_verified",
                validity="valid",
                step_count=step_count,
                has_delimiter=True,
                strict_format_valid=strict_val is not None,
                normalized_format_valid=norm_val is not None,
                equations_checked=eq_checked,
                equation_mismatch_count=0,
                confidence=0.92 if strict_val is not None else 0.88,
                signal="step_verified",
            )

        if norm_val is None and strict_val is None:
            return StepVerificationResult(
                state="format_invalid",
                validity="invalid",
                step_count=step_count,
                has_delimiter=has_delim,
                strict_format_valid=False,
                normalized_format_valid=False,
                equations_checked=eq_checked,
                equation_mismatch_count=0,
                confidence=0.10,
                signal="numeric_format_invalid",
                failure_category="format_failure",
            )

        return StepVerificationResult(
            state="unverified_bare",
            validity="invalid",
            step_count=step_count,
            has_delimiter=has_delim,
            strict_format_valid=strict_val is not None,
            normalized_format_valid=norm_val is not None,
            equations_checked=eq_checked,
            equation_mismatch_count=0,
            confidence=0.39,
            signal="unverified_bare_answer",
            failure_category="missing_reasoning_steps",
        )

    # General / coding / writing tasks
    if step_count >= 2 or len(stripped) >= 40:
        return StepVerificationResult(
            state="step_verified",
            validity="valid",
            step_count=step_count,
            has_delimiter=True,
            strict_format_valid=True,
            normalized_format_valid=True,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.85,
            signal="step_verified",
        )
    return StepVerificationResult(
        state="unverified_bare",
        validity="unchecked",
        step_count=step_count,
        has_delimiter=False,
        strict_format_valid=True,
        normalized_format_valid=True,
        equations_checked=0,
        equation_mismatch_count=0,
        confidence=0.50,
        signal="finish_reason_stop",
    )

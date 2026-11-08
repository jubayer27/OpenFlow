"""Deterministic symbolic/arithmetic tool evaluation and response normalization.

All functions in this module are pure, deterministic local tools with zero
remote API calls and zero access to private evaluation labels.
"""

from __future__ import annotations

import ast
import json
import operator
import re
from decimal import Decimal, InvalidOperation
from typing import Any

NUM_RE = re.compile(
    r"[+-]?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+)"
)
STANDALONE_HASH_NUM_RE = re.compile(
    r"(?:^|\n)\s*####\s*([+-]?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+))"
)
POST_DERIVATION_OUTPUT_RE = re.compile(
    r"(?:we\s+(?:can\s+|should\s+)?output|outputting|write\s+it\s+as|final\s+answer(?:\s+is|\s+as\s+a\s+decimal)?\s*:?)\s*[`*]*([+-]?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]*)?|\.[0-9]+))[`*]*",
    re.IGNORECASE,
)
EQUATION_RE = re.compile(
    r"([0-9][0-9,.\s+\-*/()×÷]{2,40}[0-9)])\s*=\s*(\$?\s*[+-]?[0-9][0-9,]*(?:\.[0-9]+)?)"
)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

_SAFE_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_SAFE_UNARYOPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_eval_arithmetic(expr: str) -> Decimal | None:
    """Safely evaluate a pure arithmetic expression using AST into a Decimal."""
    cleaned = (
        expr.replace(",", "")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("$", "")
        .strip()
    )
    if not cleaned or len(cleaned) > 80:
        return None
    if not re.fullmatch(r"[0-9.\s+\-*/()]+", cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None

    def _eval(node: ast.AST, depth: int = 0) -> Decimal:
        if depth > 16:
            raise ValueError("Expression too deep")
        if isinstance(node, ast.Expression):
            return _eval(node.body, depth + 1)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
            return _SAFE_UNARYOPS[type(node.op)](_eval(node.operand, depth + 1))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            left = _eval(node.left, depth + 1)
            right = _eval(node.right, depth + 1)
            if isinstance(node.op, ast.Div) and right == 0:
                raise ZeroDivisionError
            return _SAFE_BINOPS[type(node.op)](left, right)
        raise ValueError("Unsupported AST node")

    try:
        result = _eval(tree)
        return result if result.is_finite() else None
    except (ValueError, ZeroDivisionError, InvalidOperation, ArithmeticError):
        return None


def audit_step_equations(text: str) -> tuple[int, list[dict[str, str]]]:
    """Scan step-by-step reasoning lines for pure arithmetic equations and check LHS == RHS."""
    if not text:
        return 0, []
    checked = 0
    mismatches: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("####"):
            continue
        clause = line.split(":")[-1].strip()
        clause = re.sub(r"^[-*•]\s*", "", clause)
        if clause.count("=") != 1:
            continue
        lhs_raw, rhs_raw = clause.split("=", 1)
        lhs_raw = lhs_raw.strip()
        rhs_raw = rhs_raw.replace("$", "").replace(",", "").strip()
        if not any(op in lhs_raw for op in ("+", "-", "*", "/", "×", "÷")):
            continue
        lhs_val = safe_eval_arithmetic(lhs_raw)
        if lhs_val is None:
            continue
        if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", rhs_raw):
            continue
        try:
            rhs_val = Decimal(rhs_raw)
        except InvalidOperation:
            continue
        checked += 1
        if abs(lhs_val - rhs_val) > Decimal("0.01"):
            mismatches.append(
                {
                    "expression": lhs_raw,
                    "claimed": str(rhs_val),
                    "computed": str(round(lhs_val, 6)),
                }
            )
    return checked, mismatches


def strict_numeric_parse(value: str | None) -> Decimal | None:
    """Parse a canonical '#### <number>' answer using the strict benchmark grammar."""
    if not isinstance(value, str) or not value.strip():
        return None
    final = value.rsplit("####", 1)[-1].strip()
    if not NUM_RE.fullmatch(final):
        return None
    try:
        number = Decimal(final.replace(",", ""))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def synthesize_and_normalize(
    prompt: str,
    answer: str | None,
    *,
    expected_format: str = "text",
    task_family: str | None = None,
) -> str | None:
    """Normalize synthesized output format without accessing reference labels.

    1. For JSON extraction tasks: strips markdown code fences if the model wrapped
       a valid JSON object in ```json ... ```.
    2. For math/numeric tasks using '####': strips trailing post-answer commentary
       or newline breaks between '####' and the number, and resolves explicit
       percentage-to-decimal conversion when the prompt asks for a percentage
       and the derivation explicitly wrote 'X% = 0.X'.
    """
    if answer is None:
        return None
    stripped = answer.strip()
    if not stripped:
        return answer

    if expected_format == "json" or task_family == "extraction":
        try:
            json.loads(stripped)
            return stripped
        except (ValueError, TypeError):
            fence = JSON_FENCE_RE.search(stripped)
            if fence:
                candidate = fence.group(1).strip()
                try:
                    json.loads(candidate)
                    return candidate
                except (ValueError, TypeError):
                    pass
            start, end = stripped.find("{"), stripped.rfind("}")
            if 0 <= start < end:
                candidate = stripped[start : end + 1]
                try:
                    json.loads(candidate)
                    return candidate
                except (ValueError, TypeError):
                    pass
        return answer

    if "####" not in stripped and task_family not in ("math", "reasoning"):
        return answer

    standalone_matches = list(STANDALONE_HASH_NUM_RE.finditer(stripped))
    if standalone_matches:
        last_m = standalone_matches[-1]
        prefix = stripped[: last_m.start()]
        num_str = last_m.group(1).replace(",", "")
    elif "####" in stripped:
        prefix, tail = stripped.rsplit("####", 1)
        match = NUM_RE.search(tail)
        if not match:
            post_matches = list(POST_DERIVATION_OUTPUT_RE.finditer(stripped))
            if not post_matches:
                return answer
            num_str = post_matches[-1].group(1).replace(",", "")
        else:
            num_str = match.group(0).replace(",", "")
    else:
        prefix = stripped
        post_matches = list(POST_DERIVATION_OUTPUT_RE.finditer(stripped))
        if post_matches:
            num_str = post_matches[-1].group(1).replace(",", "")
        else:
            matches = list(NUM_RE.finditer(stripped))
            if not matches:
                return answer
            num_str = matches[-1].group(0).replace(",", "")

    try:
        val = Decimal(num_str)
    except InvalidOperation:
        return answer

    prompt_lower = prompt.lower()
    if (
        ("percent" in prompt_lower or "%" in prompt_lower)
        and Decimal("0") < abs(val) < Decimal("1")
    ):
        pct = val * Decimal("100")
        pct_int = f"{pct:.0f}%"
        pct_exact = f"{pct.normalize()}%"
        if pct_int in stripped or pct_exact in stripped:
            val = Decimal(int(pct)) if pct == pct.to_integral_value() else pct.normalize()

    clean_prefix = prefix.rstrip()
    if clean_prefix:
        return f"{clean_prefix}\n#### {val}"
    return f"#### {val}"

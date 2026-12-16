"""Zero-API-cost discriminative step-structure, equation, and schema verifiers.

Replaces syntax-only checking with tri-state trajectory diagnosis:
- 'truncated': generation hit length cap or produced empty content
- 'unverified_bare': model collapsed to a single-line bare answer without steps
- 'step_verified': decomposed multi-step derivation with valid terminal format
- 'equation_mismatch': intermediate step arithmetic contradicts LHS = RHS
- 'format_invalid': malformed JSON or unparseable terminal marker
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from computeflow.tools import (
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


_CODE_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_DEF_SIG_RE = re.compile(r"(?:^|\n)\s*def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_MC_STRICT_RE = re.compile(
    r"(?:\*{0,2}Answer\s*\*{0,2}\s*:\s*\*{0,2}\(?([A-E1-2])(?:\)|\b|\*)|\\boxed\{\s*([A-E1-2])\s*\})",
    re.IGNORECASE,
)
_MC_LOOSE_RE = re.compile(
    r"(?:(?:answer|option|choice)\s*(?:is|:)?\s*\*{0,2}\(?([A-E1-2])(?:\)|\b|\*)|(?:\b|\()([A-E1-2])\)?\*{0,2}\s*$)",
    re.IGNORECASE,
)


def _strip_or_detect_unclosed_thinking(text: str) -> tuple[str, bool, bool]:
    """Strip closed <think>...</think> blocks and detect unclosed thinking truncation.

    Returns (visible_text, unclosed_thinking, had_closed_thinking).
    """
    if "<think>" in text and "</think>" not in text:
        return "", True, False
    had_closed = "</think>" in text
    visible = _THINK_BLOCK_RE.sub("", text).strip()
    if "</think>" in visible:
        visible = visible.split("</think>", 1)[1].strip()
    return visible, False, had_closed


def _extract_python_code(text: str) -> tuple[str, bool]:
    """Return (extracted_code, has_unclosed_fence) from markdown or raw Python."""
    fences = _CODE_FENCE_RE.findall(text)
    if fences:
        return "\n\n".join(block.strip() for block in fences if block.strip()), False
    if text.count("```") % 2 == 1:
        return "", True
    return text.strip(), False


_SAFE_STDLIB_MODULES = frozenset(
    {
        "math",
        "itertools",
        "heapq",
        "bisect",
    }
)
_TYPING_STUB_NAMES = frozenset(
    {
        "Any",
        "Callable",
        "Dict",
        "Iterable",
        "List",
        "Mapping",
        "Optional",
        "Sequence",
        "Set",
        "Tuple",
        "Union",
    }
)
_FORBIDDEN_CODE_MODULES = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "socket",
        "urllib",
        "http",
        "httpx",
        "requests",
        "shutil",
        "pathlib",
        "ctypes",
        "multiprocessing",
        "threading",
        "signal",
        "importlib",
        "builtins",
        "open",
        "pickle",
        "marshal",
        "tempfile",
        "io",
        "codecs",
        "gc",
        "inspect",
        "resource",
        "posix",
        "nt",
        "pty",
        "fcntl",
        "runpy",
        "code",
        "codeop",
        "site",
        "pkgutil",
        "zipimport",
        "glob",
        "asyncio",
        "concurrent",
        "ssl",
    }
)
_FORBIDDEN_CODE_NAMES = frozenset(
    {
        "open",
        "exec",
        "eval",
        "__import__",
        "compile",
        "input",
        "breakpoint",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "vars",
        "globals",
        "locals",
        "dir",
        "type",
        "object",
        "super",
        "memoryview",
        "help",
        "exit",
        "quit",
    }
)
_FORBIDDEN_FRAME_ATTRS = frozenset(
    {
        "gi_frame",
        "gi_code",
        "cr_frame",
        "cr_code",
        "ag_frame",
        "ag_code",
        "f_globals",
        "f_locals",
        "f_builtins",
        "f_back",
        "f_code",
        "tb_frame",
        "sys",
        "os",
        "builtins",
        "modules",
        "attrgetter",
        "methodcaller",
        "itemgetter",
        "subclasses",
        "mro",
        "loader",
        "spec",
        "globals",
        "locals",
    }
)
_DOCTEST_LINE_RE = re.compile(r"^\s*>>>\s+(.+)$")
_PROMPT_ASSERT_RE = re.compile(r"^\s*(assert\s+.+)$")
_ARROW_EXAMPLE_RE = re.compile(
    r"^\s*([a-zA-Z_][a-zA-Z0-9_]*\s*\([^\n]{0,160}\))\s*(?:=>|->|==)\s*(.+)$"
)


def _is_clean_python_literal(text: str) -> bool:
    """Return True iff text is an unambiguous Python literal (never prose/comments)."""
    try:
        ast.literal_eval(text)
        return True
    except (SyntaxError, ValueError):
        return False


def _extract_prompt_public_checks(prompt: str | None) -> tuple[list[tuple[str, str]], list[str]]:
    """Extract ONLY public doctest/example checks (>>>, =>, ->, ==, assert) present in the prompt.

    Zero hidden test labels are ever accessed; only unambiguous Python-literal examples
    explicitly written inside the input prompt itself are extracted, and every extracted
    expression/statement is AST-validated before execution.
    """
    if not prompt:
        return [], []
    # Identify target function names defined in the prompt so arrow examples only match real calls.
    prompt_funcs = set(_DEF_SIG_RE.findall(prompt))
    doctests: list[tuple[str, str]] = []
    asserts: list[str] = []
    lines = prompt.splitlines()
    idx = 0
    while idx < len(lines):
        m_doc = _DOCTEST_LINE_RE.match(lines[idx])
        if m_doc:
            expr = m_doc.group(1).strip()
            if idx + 1 < len(lines):
                nxt = lines[idx + 1].strip()
                if (
                    nxt
                    and not nxt.startswith((">>>", "...", '"""', "'''", "#"))
                ):
                    expected_raw = nxt.split("  #", 1)[0].split(" #", 1)[0].strip()
                    if expr and expected_raw and _is_clean_python_literal(expected_raw):
                        try:
                            expr_tree = ast.parse(expr, mode="eval")
                            if _code_ast_is_sandbox_safe(expr_tree):
                                doctests.append((expr, expected_raw))
                        except SyntaxError:
                            pass
                    idx += 2
                    continue
        m_arrow = _ARROW_EXAMPLE_RE.match(lines[idx])
        if m_arrow:
            expr = m_arrow.group(1).strip()
            fn_name = expr.split("(", 1)[0].strip()
            expected_raw = m_arrow.group(2).split("  #", 1)[0].split(" #", 1)[0].strip().rstrip(",;")
            if (
                (not prompt_funcs or fn_name in prompt_funcs)
                and expected_raw
                and _is_clean_python_literal(expected_raw)
            ):
                try:
                    expr_tree = ast.parse(expr, mode="eval")
                    if _code_ast_is_sandbox_safe(expr_tree):
                        doctests.append((expr, expected_raw))
                except SyntaxError:
                    pass
        m_assert = _PROMPT_ASSERT_RE.match(lines[idx])
        if m_assert:
            stmt = m_assert.group(1).strip()
            if len(stmt) <= 240:
                try:
                    stmt_tree = ast.parse(stmt)
                    if (
                        len(stmt_tree.body) == 1
                        and isinstance(stmt_tree.body[0], ast.Assert)
                        and _code_ast_is_sandbox_safe(stmt_tree)
                    ):
                        asserts.append(stmt)
                except SyntaxError:
                    pass
        idx += 1
    return doctests[:8], asserts[:6]


def _code_ast_is_sandbox_safe(tree: ast.AST) -> bool:
    """Reject dangerous imports, dunder/frame/module-attribute escapes, and unsafe builtins."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in _FORBIDDEN_CODE_MODULES or root not in _SAFE_STDLIB_MODULES:
                    return False
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".", 1)[0]
            # Allow strictly pure type-annotation imports from typing (resolved via safe stubs).
            if root == "typing" and all(
                alias.name in _TYPING_STUB_NAMES for alias in node.names
            ):
                continue
            if not root or root in _FORBIDDEN_CODE_MODULES or root not in _SAFE_STDLIB_MODULES:
                return False
        elif (
            isinstance(node, ast.Attribute)
            and (node.attr.startswith("__") or node.attr in _FORBIDDEN_FRAME_ATTRS)
        ) or (
            isinstance(node, ast.Name)
            and (node.id.startswith("__") or node.id in _FORBIDDEN_CODE_NAMES)
        ):
            return False
    return True


def verify_prompt_code_examples(
    prompt: str | None,
    code: str,
    *,
    timeout_seconds: float = 0.25,
) -> tuple[bool | None, str]:
    """Run public prompt-embedded doctests/asserts in an isolated, resource-capped subprocess.

    Returns:
      (None, "no_prompt_examples") if the prompt has no executable examples or code imports unsafe I/O;
      (True, "prompt_examples_passed") if all extracted prompt examples pass;
      (False, "<failure_reason>") if any prompt example raises, mismatches, or times out.
    """
    doctests, asserts = _extract_prompt_public_checks(prompt)
    if not doctests and not asserts:
        return None, "no_prompt_examples"
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False, "syntax_error"
    if not _code_ast_is_sandbox_safe(tree):
        return None, "unsafe_import_skipped"

    # Extract only AST-verified harmless imports from the prompt header (e.g., `import math`).
    # `from typing import ...` aliases are provided via pure-Python stubs inside the harness
    # so CPython's `typing` module (which exposes `typing.sys`) is never imported.
    prompt_imports: list[str] = []
    if prompt:
        for line in prompt.splitlines():
            s = line.strip()
            if s.startswith(("import math", "from math import ", "import heapq", "import bisect", "import itertools")):
                try:
                    imp_tree = ast.parse(s)
                    if (
                        len(imp_tree.body) == 1
                        and isinstance(imp_tree.body[0], (ast.Import, ast.ImportFrom))
                        and _code_ast_is_sandbox_safe(imp_tree)
                    ):
                        prompt_imports.append(s)
                except SyntaxError:
                    continue

    harness = """
import ast, builtins, json, math, sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (1, 1))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    try:
        resource.setrlimit(resource.RLIMIT_DATA, (256 * 1024 * 1024, 256 * 1024 * 1024))
    except (ValueError, OSError):
        pass
except Exception:
    pass

_ALLOWED_IMPORTS = frozenset({"math", "itertools", "heapq", "bisect"})
_real_import = builtins.__import__

class _TypingStub:
    def __getitem__(self, _item):
        return object
    def __or__(self, _other):
        return object

class _SafeTypingModule:
    Any = _TypingStub()
    Callable = _TypingStub()
    Dict = _TypingStub()
    Iterable = _TypingStub()
    List = _TypingStub()
    Mapping = _TypingStub()
    Optional = _TypingStub()
    Sequence = _TypingStub()
    Set = _TypingStub()
    Tuple = _TypingStub()
    Union = _TypingStub()

_SAFE_TYPING = _SafeTypingModule()

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name == "typing" and fromlist:
        return _SAFE_TYPING
    if level != 0 or name.split(".", 1)[0] not in _ALLOWED_IMPORTS:
        raise ImportError(f"Import blocked in V_code sandbox: {name}")
    return _real_import(name, globals, locals, fromlist, 0)

_SAFE_BUILTINS = {
    "__import__": _safe_import,
    "abs": abs, "all": all, "any": any, "ascii": ascii, "bin": bin,
    "bool": bool, "bytearray": bytearray, "bytes": bytes, "callable": callable,
    "chr": chr, "complex": complex, "dict": dict, "divmod": divmod,
    "enumerate": enumerate, "filter": filter, "float": float, "format": format,
    "frozenset": frozenset, "hash": hash, "hex": hex, "int": int,
    "isinstance": isinstance, "issubclass": issubclass, "iter": iter,
    "len": len, "list": list, "map": map, "max": max, "min": min,
    "next": next, "oct": oct, "ord": ord, "pow": pow, "range": range,
    "repr": repr, "reversed": reversed, "round": round, "set": set,
    "slice": slice, "sorted": sorted, "str": str, "sum": sum, "tuple": tuple,
    "zip": zip, "True": True, "False": False, "None": None,
    "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
    "KeyError": KeyError, "IndexError": IndexError, "ZeroDivisionError": ZeroDivisionError,
    "AssertionError": AssertionError, "StopIteration": StopIteration,
    "RuntimeError": RuntimeError, "OverflowError": OverflowError,
    "RecursionError": RecursionError, "ArithmeticError": ArithmeticError,
    "LookupError": LookupError, "AttributeError": AttributeError,
    "NameError": NameError, "NotImplementedError": NotImplementedError,
}

payload = json.loads(sys.stdin.read())
ns = {
    "__builtins__": _SAFE_BUILTINS,
    "Any": _SAFE_TYPING.Any, "Callable": _SAFE_TYPING.Callable, "Dict": _SAFE_TYPING.Dict,
    "Iterable": _SAFE_TYPING.Iterable, "List": _SAFE_TYPING.List, "Mapping": _SAFE_TYPING.Mapping,
    "Optional": _SAFE_TYPING.Optional, "Sequence": _SAFE_TYPING.Sequence, "Set": _SAFE_TYPING.Set,
    "Tuple": _SAFE_TYPING.Tuple, "Union": _SAFE_TYPING.Union,
}
try:
    exec(compile(payload["header"] + "\\n" + payload["code"], "<candidate>", "exec"), ns, ns)
except Exception as exc:
    print(json.dumps({"ok": False, "reason": f"exec_error:{type(exc).__name__}"}))
    sys.exit(0)

ran = 0
for expr, expected_src in payload["doctests"]:
    try:
        got = eval(expr, ns, ns)
        try:
            exp = ast.literal_eval(expected_src)
            matched = (got == exp) or (
                isinstance(got, float) and isinstance(exp, (int, float)) and math.isclose(got, exp, rel_tol=1e-4, abs_tol=1e-4)
            )
        except Exception:
            matched = repr(got) == expected_src or str(got) == expected_src
        ran += 1
        if not matched:
            print(json.dumps({"ok": False, "reason": "doctest_mismatch"}))
            sys.exit(0)
    except Exception as exc:
        print(json.dumps({"ok": False, "reason": f"doctest_error:{type(exc).__name__}"}))
        sys.exit(0)

for stmt in payload["asserts"]:
    try:
        exec(compile(stmt, "<prompt_assert>", "exec"), ns, ns)
        ran += 1
    except Exception as exc:
        print(json.dumps({"ok": False, "reason": f"assert_error:{type(exc).__name__}"}))
        sys.exit(0)

print(json.dumps({"ok": True, "ran": ran}))
""".strip()

    payload_str = json.dumps(
        {
            "header": "\n".join(prompt_imports),
            "code": code,
            "doctests": doctests,
            "asserts": asserts,
        }
    )
    clean_env = {"PATH": os.environ.get("PATH", ""), "PYTHONNOUSERSITE": "1"}
    try:
        with tempfile.TemporaryDirectory(prefix="cf_vcode_") as tmpdir:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", harness],
                input=payload_str,
                capture_output=True,
                text=True,
                timeout=max(0.05, float(timeout_seconds)),
                cwd=tmpdir,
                env=clean_env,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return False, "prompt_example_timeout"
    except OSError:
        return None, "sandbox_unavailable"

    if proc.returncode != 0 or not proc.stdout.strip():
        return False, "prompt_example_crash"
    try:
        res = json.loads(proc.stdout.strip().splitlines()[-1])
    except ValueError:
        return None, "sandbox_parse_error"
    if res.get("ok"):
        return True, "prompt_examples_passed"
    return False, str(res.get("reason") or "prompt_example_failed")


def _verify_code_output(
    answer: str,
    step_count: int,
    *,
    required_symbol: str | None = None,
    prompt: str | None = None,
    had_thinking: bool = False,
    enable_code_example_check: bool = False,
) -> StepVerificationResult:
    """Zero-API-cost Python AST and contract verifier for coding outputs."""
    visible, unclosed_think, closed_think = _strip_or_detect_unclosed_thinking(answer)
    if unclosed_think or not visible:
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
            signal="unclosed_thinking_block",
            failure_category="insufficient_tokens",
        )
    had_thinking = had_thinking or closed_think
    code, unclosed = _extract_python_code(visible)
    if unclosed or not code:
        return StepVerificationResult(
            state="truncated" if unclosed else "format_invalid",
            validity="invalid",
            step_count=step_count,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.0,
            signal="unclosed_code_fence" if unclosed else "empty_code_output",
            failure_category="insufficient_tokens" if unclosed else "format_failure",
        )
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return StepVerificationResult(
            state="format_invalid",
            validity="invalid",
            step_count=step_count,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.10,
            signal="python_ast_syntax_error",
            failure_category="syntax_error",
        )

    defs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    target_symbol = required_symbol
    if target_symbol is None and prompt:
        m = _DEF_SIG_RE.search(prompt)
        if m:
            target_symbol = m.group(1)
    if target_symbol and not any(getattr(d, "name", None) == target_symbol for d in defs):
        return StepVerificationResult(
            state="format_invalid",
            validity="invalid",
            step_count=step_count,
            has_delimiter=True,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.25,
            signal="missing_required_symbol",
            failure_category="contract_mismatch",
        )

    non_pass_stmts = [
        node for node in tree.body if not isinstance(node, ast.Pass)
    ]
    is_bare_stub = len(non_pass_stmts) == 0 or (
        len(defs) == 1
        and all(isinstance(stmt, ast.Pass) for stmt in getattr(defs[0], "body", []))
    )
    if is_bare_stub:
        return StepVerificationResult(
            state="unverified_bare",
            validity="invalid",
            step_count=step_count,
            has_delimiter=True,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.30,
            signal="python_ast_bare_stub",
            failure_category="incomplete_implementation",
        )

    if enable_code_example_check and prompt:
        ex_ok, ex_reason = verify_prompt_code_examples(prompt, code)
        if ex_ok is False:
            return StepVerificationResult(
                state="format_invalid",
                validity="invalid",
                step_count=max(step_count, len(code.splitlines())),
                has_delimiter=True,
                strict_format_valid=False,
                normalized_format_valid=False,
                equations_checked=0,
                equation_mismatch_count=0,
                confidence=0.10,
                signal=f"code_{ex_reason}",
                failure_category="semantic_example_failure",
            )
        if ex_ok is True:
            return StepVerificationResult(
                state="step_verified",
                validity="valid",
                step_count=max(step_count, len(code.splitlines()), 2 if had_thinking else 0),
                has_delimiter=True,
                strict_format_valid=True,
                normalized_format_valid=True,
                equations_checked=0,
                equation_mismatch_count=0,
                confidence=0.96,
                signal="python_ast_and_examples_valid",
            )

    return StepVerificationResult(
        state="step_verified",
        validity="valid",
        step_count=max(step_count, len(code.splitlines()), 2 if had_thinking else 0),
        has_delimiter=True,
        strict_format_valid=True,
        normalized_format_valid=True,
        equations_checked=0,
        equation_mismatch_count=0,
        confidence=0.90,
        signal="python_ast_valid",
    )


def _verify_mc_output(
    visible: str,
    step_count: int,
    *,
    had_thinking: bool = False,
    extracted_choice: str | None = None,
) -> StepVerificationResult:
    """Zero-API-cost verifier for multiple-choice reasoning tasks (ARC-C, WinoGrande)."""
    strict_match = _MC_STRICT_RE.search(visible)
    loose_match = _MC_LOOSE_RE.search(visible)
    choice_str = (extracted_choice or "").strip()
    has_choice = bool(
        strict_match
        or loose_match
        or choice_str in ("A", "B", "C", "D", "E", "1", "2")
    )
    if not has_choice:
        return StepVerificationResult(
            state="format_invalid",
            validity="invalid",
            step_count=step_count,
            has_delimiter=False,
            strict_format_valid=False,
            normalized_format_valid=False,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.10,
            signal="mc_choice_missing",
            failure_category="format_failure",
        )
    lines = [ln.strip() for ln in visible.splitlines() if ln.strip()]
    has_reasoning = len(lines) >= 2 or len(visible) >= 80 or had_thinking
    if not has_reasoning:
        return StepVerificationResult(
            state="unverified_bare",
            validity="invalid",
            step_count=step_count,
            has_delimiter=bool(strict_match),
            strict_format_valid=bool(strict_match),
            normalized_format_valid=True,
            equations_checked=0,
            equation_mismatch_count=0,
            confidence=0.40,
            signal="mc_unverified_bare_choice",
            failure_category="missing_reasoning_steps",
        )
    return StepVerificationResult(
        state="step_verified",
        validity="valid",
        step_count=max(step_count, len(lines)),
        has_delimiter=bool(strict_match or loose_match),
        strict_format_valid=bool(strict_match),
        normalized_format_valid=True,
        equations_checked=0,
        equation_mismatch_count=0,
        confidence=0.90 if strict_match else 0.85,
        signal="mc_step_verified",
    )


def verify_step_structure(
    prompt: str,
    answer: str | None,
    finish_reason: str,
    *,
    error: str | None = None,
    expected_format: str = "text",
    task_family: str | None = None,
    reasoning_tokens: int = 0,
    required_keys: tuple[str, ...] | None = None,
    required_symbol: str | None = None,
    extracted_choice: str | None = None,
    enable_code_example_check: bool = False,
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

    visible_stripped, unclosed_think, had_thinking = _strip_or_detect_unclosed_thinking(
        answer.strip()
    )
    if unclosed_think or not visible_stripped:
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
            signal="unclosed_thinking_block",
            failure_category="insufficient_tokens",
        )

    stripped = visible_stripped
    nonempty_lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    reasoning_prefix = stripped.split("####", 1)[0] if "####" in stripped else ""
    reasoning_lines = [ln.strip() for ln in reasoning_prefix.splitlines() if ln.strip()]
    step_count = len(reasoning_lines) if "####" in stripped else max(0, len(nonempty_lines) - 1)

    if expected_format == "json" or task_family == "extraction":
        strict_ok = False
        parsed_obj: dict | None = None
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and len(parsed) > 0:
                strict_ok = True
                parsed_obj = parsed
        except (ValueError, TypeError):
            strict_ok = False
        normalized = synthesize_and_normalize(
            prompt, stripped, expected_format="json", task_family=task_family
        )
        norm_ok = False
        if normalized:
            try:
                parsed_norm = json.loads(normalized)
                if isinstance(parsed_norm, dict) and len(parsed_norm) > 0:
                    norm_ok = True
                    if parsed_obj is None:
                        parsed_obj = parsed_norm
            except (ValueError, TypeError):
                norm_ok = False
        keys_ok = True
        if required_keys and parsed_obj is not None:
            keys_ok = all(key in parsed_obj for key in required_keys)
        if (strict_ok or norm_ok) and keys_ok:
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
            signal="json_missing_required_keys" if not keys_ok else "json_parse",
            failure_category="format_failure",
        )

    if expected_format == "code" or task_family == "coding":
        return _verify_code_output(
            answer.strip(),
            step_count=step_count,
            required_symbol=required_symbol,
            prompt=prompt,
            had_thinking=had_thinking,
            enable_code_example_check=enable_code_example_check,
        )

    if expected_format == "mc" or task_family in ("mc_reasoning", "arcc", "winogrande"):
        return _verify_mc_output(
            stripped,
            step_count=step_count,
            had_thinking=had_thinking,
            extracted_choice=extracted_choice,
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

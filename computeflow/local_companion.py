"""Permission-gated Local PC Companion with auto-compound subtasking and cross-model failover."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import time
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from computeflow import live_provider
from computeflow.connections import LOCAL_KINDS, list_connections
from computeflow.contracts import ComputeBudget, Plan, Usage
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.live_workflow import TIERS, free_pool
from computeflow.planner import profile, reservation_input_tokens
from computeflow.provider import ProviderObservation
from computeflow.registry import MODELS, catalog
from computeflow.storage import Store
from computeflow.task_router import analyze
from computeflow.verifiers import verify_step_structure

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR_NAME = "workspace-output"
_BLOCKED_SEGMENTS = frozenset({".git", ".venv", "node_modules", "__pycache__", "experiments"})
_BLOCKED_SUBSTRINGS = ("secret", "credential", "vault", "final", ".env")
_BLOCKED_SUFFIXES = (".key", ".pem", ".db", ".sqlite", ".sqlite3")
_SEARCHABLE_DIRS = (".", "docs", "computeflow", "apps/dashboard/components")
_TEXT_EXTENSIONS = frozenset({".md", ".txt", ".py", ".ts", ".tsx", ".json", ".toml", ".yml", ".yaml"})


def workspace_root() -> Path:
    return Path(os.getenv("COMPUTEFLOW_COMPANION_ROOT", str(ROOT))).resolve()


class CompanionProposedAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=32)
    kind: Literal["system_status", "list_files", "read_file", "search_workspace", "write_file"]
    target: str = Field(min_length=1, max_length=240)
    reason: str = Field(min_length=1, max_length=240)
    risk_level: Literal["read_only", "write_workspace"]


class CompanionHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class CompanionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=8000)
    execution_mode: Literal["mock", "live"] = "mock"
    decision_submitted: bool = False
    approved_action_ids: list[str] = Field(default_factory=list, max_length=16)
    proposed_actions: list[CompanionProposedAction] | None = Field(default=None, max_length=12)
    attached_files: list[str] = Field(default_factory=list, max_length=6)
    history: list[CompanionHistoryItem] = Field(default_factory=list, max_length=12)
    auto_approve_read_only: bool = False
    simulate_first_model_failover: bool = False
    max_cost_usd: Decimal = Field(default=Decimal(0), ge=0, le=Decimal("1.0"))
    max_model_calls: int = Field(default=6, ge=2, le=8)
    max_total_tokens: int = Field(default=16384, ge=1024, le=50000)


def _is_blocked_name(name: str) -> bool:
    low = name.lower()
    if name in _BLOCKED_SEGMENTS:
        return True
    if name.startswith(".") and name not in {".", ".."}:
        return True
    if any(sub in low for sub in _BLOCKED_SUBSTRINGS):
        return True
    return any(low.endswith(suf) for suf in _BLOCKED_SUFFIXES)


def _resolve_safe_path(target: str, *, for_write: bool = False) -> Path:
    root = workspace_root()
    raw = target.strip().replace("\\", "/")
    if not raw or "\x00" in raw or raw.startswith("/") or ".." in Path(raw).parts:
        raise ValueError("Path must stay inside the workspace without parent traversal")
    if for_write:
        rel = Path(raw)
        if rel.parts[0] != OUTPUT_DIR_NAME:
            rel = Path(OUTPUT_DIR_NAME) / rel.name
        if len(rel.parts) != 2 or rel.suffix.lower() not in {".md", ".txt", ".json", ".csv"}:
            raise ValueError("Companion writes are restricted to text/markdown/json/csv files inside workspace-output/")
        raw_path = root / rel
    else:
        raw_path = root if raw == "." else root / raw
    # Inspect non-root path parts before resolving symlinks so blocked dirs/files never slip through.
    rel_parts = raw_path.relative_to(root).parts
    for part in rel_parts:
        if _is_blocked_name(part):
            raise ValueError(f"Blocked workspace path segment: {part}")
    # Verify existing ancestors are not symlinks escaping the workspace root.
    check = root
    for part in rel_parts:
        check = check / part
        if check.exists() or check.is_symlink():
            resolved_check = check.resolve()
            if resolved_check != root and root not in resolved_check.parents:
                raise ValueError("Symlink escapes workspace root")
    resolved = raw_path.resolve(strict=False)
    if resolved != root and root not in resolved.parents:
        raise ValueError("Resolved path escapes workspace root")
    if resolved != root:
        for part in resolved.relative_to(root).parts:
            if _is_blocked_name(part):
                raise ValueError(f"Blocked workspace path segment: {part}")
    return resolved


def companion_models(store: Store) -> dict[str, Any]:
    local_ids = {
        c["id"]
        for c in list_connections(store)
        if c.get("enabled", True) and (c.get("kind") in LOCAL_KINDS or c.get("local") is True)
    }
    free_models, att = free_pool(store)
    free_ids = {m.id for m in free_models}
    live_models = [m for m in catalog(store, "live") if m.enabled]
    items = []
    for m in live_models:
        is_local = m.provider in local_ids
        is_free = is_local or (m.id in free_ids) or (m.input_micro_usd_per_1k == 0 and m.output_micro_usd_per_1k == 0)
        items.append(
            {
                "id": m.id,
                "provider": m.provider,
                "name": m.provider_model_id or m.id,
                "tier": m.tier,
                "local": is_local,
                "free_eligible": is_free,
                "input_micro_usd_per_1k": m.input_micro_usd_per_1k,
                "output_micro_usd_per_1k": m.output_micro_usd_per_1k,
            }
        )
    items.sort(key=lambda x: (0 if x["local"] else 1, 0 if x["free_eligible"] else 1, TIERS.get(x["tier"], 1), x["name"]))
    return {
        "live_count": len(items),
        "local_count": sum(1 for x in items if x["local"]),
        "free_cloud_count": sum(1 for x in items if not x["local"] and x["free_eligible"]),
        "attested_free_pool": bool(att),
        "models": items,
    }


def _extract_candidate_files(prompt: str) -> list[str]:
    root = workspace_root()
    matches: list[str] = []
    for token in re.findall(r"[A-Za-z0-9_./-]+\.(?:md|txt|py|ts|tsx|json|toml)", prompt):
        if token in matches:
            continue
        try:
            resolved = _resolve_safe_path(token)
        except ValueError:
            continue
        if resolved.is_file():
            matches.append(str(resolved.relative_to(root)))
        if len(matches) >= 2:
            break
    if not matches and "readme" in prompt.lower() and (root / "README.md").is_file():
        matches.append("README.md")
    return matches


def _extract_write_target(prompt: str) -> str:
    m = re.search(r"(?:workspace-output/)?([A-Za-z0-9_-]+\.(?:md|txt|json|csv))", prompt)
    if m and any(word in prompt.lower() for word in ("save", "write", "export", "create", "workspace-output")):
        name = m.group(1)
        if not _is_blocked_name(name):
            return f"{OUTPUT_DIR_NAME}/{name}"
    return f"{OUTPUT_DIR_NAME}/companion-output.md"


def propose_pc_actions(prompt: str, attached_files: list[str] | None = None) -> list[CompanionProposedAction]:
    root = workspace_root()
    low = prompt.lower()
    actions: list[CompanionProposedAction] = []
    idx = 1
    seen_reads: set[str] = set()

    def add(kind: Literal["system_status", "list_files", "read_file", "search_workspace", "write_file"], target: str, reason: str, risk: Literal["read_only", "write_workspace"]) -> None:
        nonlocal idx
        actions.append(CompanionProposedAction(action_id=f"pc-{idx}", kind=kind, target=target, reason=reason, risk_level=risk))
        idx += 1

    for path in attached_files or ():
        try:
            resolved = _resolve_safe_path(path)
        except ValueError:
            continue
        if resolved.is_file():
            rel = str(resolved.relative_to(root))
            if rel not in seen_reads:
                seen_reads.add(rel)
                add("read_file", rel, f"Read user-attached file '{rel}'", "read_only")

    if any(k in low for k in ("pc", "system", "computer", "hardware", "cpu", "disk", "memory", "ollama", "lm studio", "local llm", "status", "environment")):
        add("system_status", "local-pc", "Inspect local PC resources, OS, and running $0 local LLM runtimes", "read_only")

    if any(k in low for k in ("file", "folder", "directory", "workspace", "repo", "project", "list")):
        dir_target = "docs" if "docs/" in low or "docs folder" in low else "."
        add("list_files", dir_target, f"List safe non-secret workspace entries in '{dir_target}'", "read_only")

    for path in _extract_candidate_files(prompt):
        if path not in seen_reads:
            seen_reads.add(path)
            add("read_file", path, f"Read workspace file '{path}' (max 8,000 chars)", "read_only")

    if any(k in low for k in ("search", "find", "grep")):
        kw_match = re.search(r"(?:search|find|grep)(?:\s+for)?\s+[\"']?([A-Za-z0-9_-]{3,40})[\"']?", prompt, re.IGNORECASE)
        term = kw_match.group(1) if kw_match else "computeflow"
        add("search_workspace", term, f"Search safe workspace text files for '{term}'", "read_only")

    if any(k in low for k in ("save ", "write ", "export ", "workspace-output/", "create file", "create a file")):
        target = _extract_write_target(prompt)
        add("write_file", target, f"Save final verified answer to '{target}' inside workspace-output/", "write_workspace")

    if not actions:
        add("system_status", "local-pc", "Check local PC and running $0 local LLM availability before routing", "read_only")
    return actions


def list_workspace_directory(rel_dir: str = ".") -> dict[str, Any]:
    root = workspace_root()
    resolved = _resolve_safe_path(rel_dir or ".")
    if not resolved.is_dir():
        raise ValueError(f"Directory not found: {rel_dir}")
    rel_current = "." if resolved == root else str(resolved.relative_to(root))
    parent = None if rel_current == "." else ("." if str(Path(rel_current).parent) == "." else str(Path(rel_current).parent))
    entries = []
    for child in sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if _is_blocked_name(child.name):
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child.relative_to(root)),
                "kind": "dir" if child.is_dir() else "file",
                "size": None if child.is_dir() else child.stat().st_size,
            }
        )
        if len(entries) >= 60:
            break
    artifacts = []
    out_dir = root / OUTPUT_DIR_NAME
    if out_dir.is_dir():
        for child in sorted(out_dir.iterdir(), key=lambda p: p.name.lower()):
            if child.is_file() and not _is_blocked_name(child.name):
                artifacts.append(
                    {
                        "name": child.name,
                        "path": str(child.relative_to(root)),
                        "kind": "file",
                        "size": child.stat().st_size,
                    }
                )
    return {
        "dir": rel_current,
        "parent": parent,
        "workspace_name": root.name,
        "entries": entries,
        "artifacts": artifacts,
    }


def preview_workspace_file(rel_path: str) -> dict[str, Any]:
    root = workspace_root()
    resolved = _resolve_safe_path(rel_path)
    if not resolved.is_file():
        raise ValueError(f"File not found: {rel_path}")
    raw = resolved.read_text(encoding="utf-8", errors="replace")[:8000]
    return {
        "path": str(resolved.relative_to(root)),
        "size": resolved.stat().st_size,
        "content": raw,
    }


async def execute_pc_action(action: CompanionProposedAction, content_to_write: str | None = None) -> dict[str, Any]:
    root = workspace_root()
    if action.kind == "system_status":
        usage = shutil.disk_usage(root)
        discovered = await live_provider.discover_local_llms()
        running = [
            {"name": rt["name"], "url": rt["base_url"], "models": [m["provider_model_id"] for m in rt["models"]]}
            for rt in discovered.get("runtimes", [])
            if rt.get("status") == "running"
        ]
        summary = (
            f"OS: {platform.system()} {platform.release()} ({platform.machine()}) | "
            f"Python {platform.python_version()} | CPUs: {os.cpu_count() or 1} | "
            f"Workspace free disk: {usage.free / (1024**3):.1f} GB | "
            f"Running local LLMs: {len(running)} runtime(s)"
        )
        return {
            "action_id": action.action_id,
            "kind": action.kind,
            "target": action.target,
            "status": "executed",
            "summary": summary,
            "preview": summary + (f"\nActive local runtimes: {running}" if running else ""),
        }

    if action.kind == "list_files":
        resolved = _resolve_safe_path(action.target)
        if not resolved.is_dir():
            raise ValueError(f"Directory not found: {action.target}")
        entries = []
        for child in sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if _is_blocked_name(child.name):
                continue
            tag = "[dir]" if child.is_dir() else f"[file {child.stat().st_size}B]"
            entries.append(f"{tag} {child.relative_to(root)}")
            if len(entries) >= 40:
                break
        preview = "\n".join(entries) if entries else "(no visible entries)"
        return {
            "action_id": action.action_id,
            "kind": action.kind,
            "target": action.target,
            "status": "executed",
            "summary": f"Listed {len(entries)} safe entries in {action.target}",
            "preview": preview,
        }

    if action.kind == "read_file":
        resolved = _resolve_safe_path(action.target)
        if not resolved.is_file():
            raise ValueError(f"File not found: {action.target}")
        raw = resolved.read_text(encoding="utf-8", errors="replace")[:8000]
        return {
            "action_id": action.action_id,
            "kind": action.kind,
            "target": action.target,
            "status": "executed",
            "summary": f"Read {len(raw)} characters from {action.target}",
            "preview": raw,
        }

    if action.kind == "search_workspace":
        term = action.target.strip()[:64]
        if not term:
            raise ValueError("Search term cannot be empty")
        hits: list[str] = []
        low_term = term.lower()
        for rel_dir in _SEARCHABLE_DIRS:
            d = root if rel_dir == "." else root / rel_dir
            if not d.is_dir():
                continue
            for entry in sorted(d.iterdir()):
                if not entry.is_file() or _is_blocked_name(entry.name) or entry.suffix.lower() not in _TEXT_EXTENSIONS:
                    continue
                try:
                    for lineno, line in enumerate(entry.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                        if low_term in line.lower():
                            hits.append(f"{entry.relative_to(root)}:{lineno}: {line.strip()[:140]}")
                            if len(hits) >= 15:
                                break
                except OSError:
                    continue
                if len(hits) >= 15:
                    break
            if len(hits) >= 15:
                break
        return {
            "action_id": action.action_id,
            "kind": action.kind,
            "target": term,
            "status": "executed",
            "summary": f"Found {len(hits)} match(es) for '{term}'",
            "preview": "\n".join(hits) if hits else f"No matches found for '{term}'.",
        }

    if action.kind == "write_file":
        if content_to_write is None:
            raise ValueError("Missing content to write")
        resolved = _resolve_safe_path(action.target, for_write=True)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        try:
            with resolved.open("x", encoding="utf-8") as output:
                output.write(content_to_write)
        except FileExistsError as error:
            raise ValueError("An output with that name already exists. Choose a new filename.") from error
        rel = str(resolved.relative_to(root))
        return {
            "action_id": action.action_id,
            "kind": action.kind,
            "target": rel,
            "status": "executed",
            "summary": f"Saved {len(content_to_write.encode('utf-8'))} bytes to {rel}",
            "preview": content_to_write[:600],
        }

    raise ValueError(f"Unsupported action kind: {action.kind}")


def _format_history(history: list[CompanionHistoryItem]) -> str:
    if not history:
        return ""
    lines = [f"{item.role.upper()}: {item.content.strip()}" for item in history[-6:]]
    return "\n".join(lines)[:4000]


def _build_steps(prompt: str, pc_context: str, history_text: str = "") -> list[dict[str, str]]:
    analysis = analyze(prompt)
    hist_note = f"\n\nPrior session conversation:\n{history_text}" if history_text else ""
    ctx_note = f"\n\nApproved local PC observations:\n{pc_context}" if pc_context else ""
    return [
        {
            "key": "analyze",
            "title": "1. Understand task & local PC context",
            "tier": "small",
            "instruction": (
                f"Break down the user's request cleanly into key requirements and summarize any relevant local PC context. "
                f"Detected domain: {analysis.family}. Keep it concise and structured.{hist_note}\n\nUSER REQUEST:\n{prompt}{ctx_note}"
            ),
        },
        {
            "key": "execute",
            "title": "2. Complete core task with structured answer",
            "tier": "medium",
            "instruction": (
                "Complete the user's request accurately and thoroughly using the step-1 analysis and approved local PC observations. "
                "Do not invent facts or files not present in the context."
            ),
        },
        {
            "key": "verify",
            "title": "3. Verify & assemble final response",
            "tier": "large",
            "instruction": (
                "Check that all parts of the user's request are answered cleanly with zero missing requirements, then produce the clear final answer."
            ),
        },
    ]


def _mock_step_response(step_key: str, model_id: str, prompt: str, pc_context: str, simulate_fail: bool, attempt_num: int) -> ProviderObservation:
    if simulate_fail and step_key == "analyze" and attempt_num == 1:
        return ProviderObservation("partial truncated draft...", Usage(input_tokens=45, output_tokens=6), "length", None)
    if step_key == "analyze":
        ctx_line = f"Using approved PC context ({len(pc_context.splitlines())} lines)." if pc_context else "Running without local PC file access."
        text = f"1. Identified user goal: {prompt[:140]}.\n2. {ctx_line}\n3. Ready for multi-step drafting and verification ({model_id})."
    elif step_key == "execute":
        pc_snippet = f"\nPC Observations Summary:\n{pc_context[:500]}" if pc_context else ""
        text = f"1. Core task result for: {prompt[:160]}.{pc_snippet}\n2. Checked intermediate dependencies cleanly via {model_id}."
    else:
        pc_note = "\n3. Approved local PC findings have been included verbatim." if pc_context else ""
        text = (
            f"Completed your request cleanly using {model_id}.\n"
            f"1. Task: {prompt[:180]}\n"
            f"2. Multi-step verification passed with zero missing items.{pc_note}"
        )
    return ProviderObservation(text, Usage(input_tokens=80, output_tokens=95), "stop", None)


def _select_live_pool(store: Store, max_cost_usd: Decimal):
    local_ids = {
        c["id"]
        for c in list_connections(store)
        if c.get("enabled", True) and (c.get("kind") in LOCAL_KINDS or c.get("local") is True)
    }
    free_models, _ = free_pool(store)
    free_lookup = {m.id: m for m in free_models}
    chosen = []
    for m in catalog(store, "live"):
        if not m.enabled:
            continue
        is_local = m.provider in local_ids
        if m.id in free_lookup:
            # Owner-attested free quota or local $0 model.
            chosen.append((is_local, 0, m.model_copy(update={"input_micro_usd_per_1k": 0, "output_micro_usd_per_1k": 0})))
        elif is_local and m.input_micro_usd_per_1k == 0 and m.output_micro_usd_per_1k == 0:
            chosen.append((True, 0, m))
        elif max_cost_usd > 0:
            chosen.append((False, m.input_micro_usd_per_1k + m.output_micro_usd_per_1k, m))
    return chosen


def _rank_candidates(pool_entries, target_tier: str):
    return [
        entry[2]
        for entry in sorted(
            pool_entries,
            key=lambda e: (
                0 if e[0] else 1,  # Prefer $0 local PC LLMs first
                e[1],              # Prefer lower cost next
                abs(TIERS[e[2].tier] - TIERS[target_tier]),
                -TIERS[e[2].tier],
                e[2].id,
            ),
        )
    ]


async def run_companion(store: Store, req: CompanionRunRequest) -> dict[str, Any]:
    actions = (
        req.proposed_actions
        if req.proposed_actions is not None
        else propose_pc_actions(req.prompt, req.attached_files)
    )
    model_summary = companion_models(store)
    if (
        not req.decision_submitted
        and req.auto_approve_read_only
        and actions
        and all(a.risk_level == "read_only" for a in actions)
    ):
        req = req.model_copy(
            update={
                "decision_submitted": True,
                "approved_action_ids": [a.action_id for a in actions],
            }
        )
    if not req.decision_submitted:
        return {
            "request_id": None,
            "status": "awaiting_pc_approval",
            "proposed_actions": [a.model_dump() for a in actions],
            "models": model_summary,
            "pc_receipts": [],
            "steps": [],
            "attempts": [],
            "failover_count": 0,
            "models_used": [],
            "answer": None,
            "stop_reason": None,
            "budget": None,
        }

    # Prepare model pool before executing approved actions or creating a request row.
    if req.execution_mode == "mock":
        pool_entries = [(m.tier == "small", m.input_micro_usd_per_1k + m.output_micro_usd_per_1k, m) for m in MODELS]
    else:
        pool_entries = _select_live_pool(store, req.max_cost_usd)
        if not pool_entries:
            raise ValueError("No enabled local or free-quota models found. Click 'Connect Local Ollama ($0)' or add a provider in Connections.")

    request_id = str(uuid4())
    budget = ComputeBudget(
        max_cost_usd=Decimal("0.05") if req.execution_mode == "mock" and req.max_cost_usd == 0 else req.max_cost_usd,
        max_model_calls=req.max_model_calls,
        max_total_tokens=req.max_total_tokens,
        max_latency_ms=180000 if req.execution_mode == "live" else 30000,
        max_verification_calls=12,
        max_tool_calls=max(8, len(actions)),
    )
    store.create(
        request_id,
        hashlib.sha256(req.prompt.encode()).hexdigest(),
        {"policy": "local-pc-companion-v1", "mode": req.execution_mode},
    )
    store.set_status(request_id, "executing")
    ledger = DurableBudgetLedger(budget, store, request_id)

    approved = set(req.approved_action_ids)
    pc_receipts: list[dict[str, Any]] = []
    pc_context_chunks: list[str] = []
    deferred_writes: list[CompanionProposedAction] = []

    for act in actions:
        if act.kind == "write_file":
            if act.action_id in approved:
                deferred_writes.append(act)
            else:
                pc_receipts.append({**act.model_dump(), "status": "skipped_by_user", "summary": "Write permission declined by user", "preview": ""})
            continue
        if act.action_id not in approved:
            pc_receipts.append({**act.model_dump(), "status": "skipped_by_user", "summary": "Skipped by user permission choice", "preview": ""})
            continue
        if not ledger.reserve_tool(1):
            pc_receipts.append({**act.model_dump(), "status": "blocked_budget", "summary": "Tool call budget reached", "preview": ""})
            continue
        try:
            receipt = await execute_pc_action(act)
            receipt["risk_level"] = act.risk_level
            pc_receipts.append(receipt)
            pc_context_chunks.append(f"[{act.kind} -> {act.target}]\n{receipt['preview']}")
        except Exception as exc:  # noqa: BLE001 -- preserve step receipt on safe rejection
            pc_receipts.append({**act.model_dump(), "status": "rejected_safe", "summary": str(exc), "preview": ""})

    pc_context = "\n\n".join(pc_context_chunks)
    history_text = _format_history(req.history)
    steps_spec = _build_steps(req.prompt, pc_context, history_text)
    steps_out: list[dict[str, Any]] = []
    attempts_out: list[dict[str, Any]] = []
    plans_out: list[dict[str, Any]] = []
    total_input_tokens = 0
    total_output_tokens = 0
    accepted_texts: dict[str, str] = {}
    models_used: list[str] = []
    failover_count = 0
    stop_reason = "all_steps_verified"
    final_status = "completed"
    started = time.monotonic()

    try:
        for spec in steps_spec:
            ranked = _rank_candidates(pool_entries, spec["tier"])
            tried_ids: list[str] = []
            step_prompt = spec["instruction"]
            if accepted_texts:
                prev_block = "\n\n".join(f"[{k} output]\n{v}" for k, v in accepted_texts.items())
                step_prompt = f"{step_prompt}\n\nPrior verified step outputs:\n{prev_block}"
            max_tries = min(3, max(2, len(ranked)))
            step_ok = False
            first_failed_model: str | None = None

            for attempt_idx in range(1, max_tries + 1):
                if not ledger.reserve_verification():
                    stop_reason = "verification_budget_exhausted"
                    break
                candidate = next((m for m in ranked if m.id not in tried_ids), ranked[min(attempt_idx - 1, len(ranked) - 1)])
                tried_ids.append(candidate.id)
                model_label = candidate.provider_model_id or candidate.id
                base_cap = 1024 if spec["key"] != "verify" else 1536
                cap = min(candidate.output_limit, base_cap if attempt_idx == 1 else 2048)
                inp = reservation_input_tokens(profile(step_prompt), candidate)
                if inp + cap > candidate.context_limit:
                    cap = max(128, candidate.context_limit - inp)
                est_cost = (
                    (inp * candidate.input_micro_usd_per_1k + 999) // 1000
                    + (cap * candidate.output_micro_usd_per_1k + 999) // 1000
                )
                plan = Plan(
                    model_id=candidate.id,
                    tier=candidate.tier,
                    max_output_tokens=cap,
                    estimated_input_tokens=inp,
                    reserved_tokens=inp + cap,
                    reserved_micro_usd=est_cost,
                    reason=f"companion-{spec['key']}-attempt-{attempt_idx}",
                    selection_basis="local_first_tier_and_failover",
                )
                action_id = str(uuid4())
                if not ledger.reserve(action_id, plan):
                    stop_reason = "budget_exhausted"
                    break
                plans_out.append(plan.model_dump())
                if req.execution_mode == "mock":
                    obs = _mock_step_response(spec["key"], model_label, req.prompt, pc_context, req.simulate_first_model_failover, attempt_idx)
                else:
                    try:
                        obs = await live_provider.generate(store, candidate, step_prompt, cap)
                    except BaseException:
                        ledger.settle(action_id, None, candidate)
                        raise
                ledger.settle(action_id, obs.usage, candidate)
                if obs.usage is not None:
                    total_input_tokens += obs.usage.input_tokens
                    total_output_tokens += obs.usage.output_tokens
                snap = ledger.snapshot()
                if snap.usage_status != "known":
                    attempts_out.append({
                        "step": spec["key"], "attempt": attempt_idx, "model": model_label,
                        "state": "usage_unknown", "verification": "halted_unknown_usage",
                    })
                    stop_reason = "usage_unreconciled"
                    final_status = "halted"
                    break
                ver = verify_step_structure(step_prompt, obs.answer, obs.finish_reason, error=obs.error)
                verified = ver.signal == "step_verified" and not obs.error
                attempts_out.append({
                    "step": spec["key"],
                    "attempt": attempt_idx,
                    "model": model_label,
                    "state": "accepted" if verified else "needs_repair",
                    "verification": ver.signal if verified else (obs.error or ver.signal),
                    "finish_reason": obs.finish_reason,
                })
                if verified and obs.answer:
                    accepted_texts[spec["key"]] = obs.answer
                    if model_label not in models_used:
                        models_used.append(model_label)
                    rescued_from = first_failed_model if attempt_idx > 1 else None
                    if rescued_from:
                        failover_count += 1
                    steps_out.append({
                        "key": spec["key"],
                        "title": spec["title"],
                        "tier": spec["tier"],
                        "model": model_label,
                        "state": "accepted",
                        "verification": ver.signal,
                        "attempt": attempt_idx,
                        "rescued_from": rescued_from,
                        "output": obs.answer,
                    })
                    step_ok = True
                    break
                if first_failed_model is None:
                    first_failed_model = model_label
            if final_status == "halted":
                break
            if not step_ok:
                final_status = "halted"
                stop_reason = f"step_{spec['key']}_failed_after_failover"
                steps_out.append({
                    "key": spec["key"], "title": spec["title"], "tier": spec["tier"],
                    "model": first_failed_model or "none", "state": "failed",
                    "verification": stop_reason, "attempt": max_tries, "rescued_from": None, "output": "",
                })
                break
    except BaseException as exc:  # noqa: BLE001 -- preserve halted companion state
        final_status = "halted"
        stop_reason = str(exc) or type(exc).__name__

    final_answer = accepted_texts.get("verify") or accepted_texts.get("execute") or accepted_texts.get("analyze")
    if final_status == "completed" and final_answer:
        for w_act in deferred_writes:
            if ledger.reserve_tool(1):
                try:
                    w_res = await execute_pc_action(w_act, content_to_write=final_answer)
                    w_res["risk_level"] = w_act.risk_level
                    pc_receipts.append(w_res)
                except Exception as exc:  # noqa: BLE001 -- record rejection safely
                    pc_receipts.append({**w_act.model_dump(), "status": "rejected_safe", "summary": str(exc), "preview": ""})

    final_snap = ledger.snapshot()
    result_payload = {
        "request_id": request_id,
        "trace_id": request_id,
        "status": final_status,
        "answer": final_answer,
        "stop_reason": stop_reason,
        "profile": profile(req.prompt).model_dump(),
        "initial_plan": plans_out[0] if plans_out else None,
        "final_plan": plans_out[-1] if plans_out else None,
        "plans": plans_out,
        "proposed_actions": [a.model_dump() for a in actions],
        "pc_receipts": pc_receipts,
        "steps": steps_out,
        "attempts": attempts_out,
        "failover_count": failover_count,
        "models_used": models_used,
        "models": model_summary,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        "budget": asdict(final_snap),
        "cost_micro_usd": final_snap.consumed_micro_usd if final_snap.usage_status == "known" else None,
        "usage": (
            None
            if final_snap.usage_status != "known"
            else {"input_tokens": total_input_tokens, "output_tokens": total_output_tokens}
        ),
        "cost_basis": "synthetic_mock" if req.execution_mode == "mock" else "local_zero_or_user_unverified",
        "violations": final_snap.violations,
        "synthetic": req.execution_mode == "mock",
    }
    store.finish(request_id, final_status, json.dumps(result_payload))
    return result_payload

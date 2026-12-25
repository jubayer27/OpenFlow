"""CF-128 / CF-130 Drop-In OpenAI-Compatible 6D Workflow Budget Proxy.

Allows any unmodified external agent framework (LangGraph, AutoGen, CrewAI, OpenAI SDK)
to route its `POST /v1/chat/completions` traffic (both buffered JSON and real SSE
`stream: true`) through OpenFlow by pointing `base_url` at `/v1/workflow-proxy` and
passing `X-OpenFlow-Workflow-Id` + 6D budget headers:
  - `X-OpenFlow-Workflow-Id`: shared workflow ledger identifier (required)
  - `X-OpenFlow-Budget-Tokens`: workflow-wide token cap T_max
  - `X-OpenFlow-Budget-Calls`: workflow-wide model-call cap K_model
  - `X-OpenFlow-Budget-Cost-Usd`: optional workflow-wide USD cap C_max
  - `X-OpenFlow-Budget-Latency-Ms`: optional workflow-wide latency cap L_max (ms)
  - `X-OpenFlow-Budget-Tool-Calls`: optional workflow-wide tool-call cap K_tool
  - `X-OpenFlow-Budget-Verify-Calls`: optional workflow-wide verify-call cap K_verify
  - `X-OpenFlow-Estimated-Latency-Ms`: optional per-call pre-dispatch latency estimate
  - `X-OpenFlow-Policy`: `global_halt` (default) | `budgeted_continuation` | `rolling_quantile` | `adaptive_conformal`
  - `X-OpenFlow-Action-Id`: optional deterministic idempotency key per call
  - `X-OpenFlow-Preempt-Tokens`: optional mid-stream SSE budget preemption cap
  - `X-OpenFlow-Preempt-Only-Thinking`: optional bool; preempt only while `<think>` is unclosed
  - `X-OpenFlow-Preempt-Settle`: `unknown` (default, fail-closed) | `cap` (settle at reserved cap)
  - `X-OpenFlow-Denial-Status`: optional `429` to get the historical denial status (CF-161)

Budget denials (CF-161) return HTTP 402 with `x-should-retry: false` so SDK retry loops stop,
and a typed body: `error.denial_kind` is `hold` (earlier calls reported no usage; retry after
`POST /v1/workflow-proxy/workflows/{id}/reconcile`), `exhausted` (final) or `violation`
(a provider reported more than was reserved). `openflow.blocking_holds` lists the holds.

Every dispatched call is backed by an atomic SQLite/PostgreSQL reservation on the shared
workflow ledger before entering upstream transport, with zero hidden retries, durable
restart recovery, bounded LRU ledger caching, per-call ACI policy re-evaluation across
providers, and exact per-call + cumulative per-workflow control-plane overhead telemetry.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from computeflow import live_provider
from computeflow.adaptive_policy import AdaptiveConformalPolicy, RollingQuantilePolicy
from computeflow.allowance import Allowance
from computeflow.connections import configured_models, long_prompt_tokens
from computeflow.contracts import (
    ChatMessage,
    ComputeBudget,
    ModelDescriptor,
    Plan,
    ToolDefinition,
    Usage,
    context_text,
    count_message_images,
)
from computeflow.generation import (
    CallOptions,
    NamedToolChoice,
    ResponseFormat,
    call_options,
    patient_http,
)
from computeflow.planner import (
    estimate_cost,
    estimate_tool_schema_tokens,
    missing_price,
    profile,
    reservation_input_tokens,
    token_bound,
    with_billed_cost,
)
from computeflow.provider import ProviderObservation
from computeflow.registry import catalog
from computeflow.research.unknown_usage_policy import ResearchWorkflowLedger
from computeflow.storage import ConfigRow, LedgerRow, ProviderConnectionRow, ReservationRow, Store

ProxyPolicyMode = Literal[
    "global_halt",
    "budgeted_continuation",
    "rolling_quantile",
    "adaptive_conformal",
]

UpstreamCallable = Callable[
    [ModelDescriptor, list[ChatMessage], int, list[ToolDefinition] | None, str | None, bool, int | None],
    Awaitable[ProviderObservation],
]


class WorkflowBudgetMismatchError(ValueError):
    """Raised when an incoming proxy call changes a workflow's persisted 6D ComputeBudget."""


# CF-161: budget denials are final decisions, not rate limits. HTTP 429 (and 409) are
# retried automatically by the official OpenAI SDKs and most framework retry wrappers,
# so a denial sent as 429 looks like a slow, flaky provider. Denials now default to
# HTTP 402 with `x-should-retry: false` (honoured by the OpenAI SDKs) and a typed body.
# Frozen studies that expect the historical 429 can opt back in per request with
# `X-OpenFlow-Denial-Status: 429` or process-wide with `OPENFLOW_PROXY_LEGACY_429=1`.
DENIAL_STATUS = 402
LEGACY_DENIAL_STATUS = 429
NO_RETRY_HEADERS = {"x-should-retry": "false"}
LATE_USAGE_SOURCES = ("provider_usage_api", "provider_invoice", "operator_attested")


def _legacy_denial_requested(headers: dict[str, str]) -> bool:
    if (headers.get("x-openflow-denial-status") or "").strip() == "429":
        return True
    return os.getenv("OPENFLOW_PROXY_LEGACY_429", "").strip().lower() in ("1", "true", "yes")


def _cost_of(usage: Usage, model: ModelDescriptor) -> int:
    """What the workflow ledger settles, so that the month and day record the same amount."""
    if usage.reported_cost_micro_usd is not None:
        return usage.reported_cost_micro_usd
    return estimate_cost(model, usage.input_tokens, usage.output_tokens)


def stream_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tool calls as a streamed delta, where OpenAI clients need each call's index."""
    return [{"index": index, **call} for index, call in enumerate(tool_calls)]


def _usd(micro_usd: int) -> str:
    """Exact dollars with at least two decimals: a refusal can turn on a fraction of a cent."""
    whole, _, cents = f"{micro_usd / 1_000_000:.6f}".partition(".")
    return f"${whole}.{cents.rstrip('0').ljust(2, '0')}"


def is_priced(model: ModelDescriptor) -> bool:
    return bool(model.input_micro_usd_per_1k or model.output_micro_usd_per_1k)


def _allowance_action(action_id: str) -> str:
    """The proxied call's name in the month and day allowance, which keeps short names."""
    name = f"proxy:{action_id}"
    return name if len(name) <= 80 else f"proxy:{hashlib.sha256(action_id.encode()).hexdigest()}"


def _duplicate_action(workflow_id: str, action_id: str) -> tuple[int, dict[str, Any], dict[str, str]]:
    return (
        409,
        {
            "error": {
                "message": f"Action {action_id!r} was already submitted; it is not dispatched again.",
                "type": "invalid_request_error",
                "code": "duplicate_action_id",
            },
            "openflow": {"workflow_id": workflow_id, "action_id": action_id},
        },
        {"X-OpenFlow-Workflow-Id": workflow_id, **NO_RETRY_HEADERS},
    )


def _parse_int_header(headers: dict[str, str], name: str, default: int, *, lo: int, hi: int) -> int:
    raw = headers.get(name.lower())
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid integer header {name}") from exc
    if val < lo or val > hi:
        raise ValueError(f"Header {name} out of bounds [{lo}, {hi}]")
    return val


def _parse_decimal_header(headers: dict[str, str], name: str) -> Decimal | None:
    raw = headers.get(name.lower())
    if raw is None or not str(raw).strip():
        return None
    try:
        val = Decimal(str(raw).strip())
    except InvalidOperation as exc:
        raise ValueError(f"Invalid decimal header {name}") from exc
    if not val.is_finite() or val < 0:
        raise ValueError(f"Header {name} must be finite and nonnegative")
    return val


def _parse_bool_header(headers: dict[str, str], name: str, default: bool = False) -> bool:
    raw = headers.get(name.lower())
    if raw is None or not str(raw).strip():
        return default
    norm = str(raw).strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Invalid boolean header {name}")


# Request fields that are applied, or that change nothing about the generated answer.
_HANDLED_FIELDS = frozenset(
    {
        "model", "messages", "max_tokens", "max_completion_tokens", "tools", "tool_choice",
        "stream", "stream_options", "temperature", "top_p", "stop", "response_format", "n",
        "user", "metadata", "store",
    }
)


def _parse_call_options(
    body: dict[str, Any], tools: list[ToolDefinition] | None, provider_kind: str | None
) -> tuple[int, str | None, CallOptions]:
    """Read the generation settings of a request, or raise ValueError with a plain reason."""
    raw_max = body.get("max_completion_tokens") or body.get("max_tokens") or 256
    try:
        max_tokens = int(raw_max)
        if isinstance(raw_max, bool) or max_tokens != float(raw_max):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("max_tokens must be a whole number") from None
    if body.get("n") not in (None, 1):
        raise ValueError("n must be 1; each reserved call returns one answer")

    raw_choice = body.get("tool_choice")
    named = None
    if isinstance(raw_choice, dict):
        try:
            named = NamedToolChoice.model_validate(raw_choice)
        except ValidationError:
            raise ValueError('tool_choice must look like {"type":"function","function":{"name":"..."}}') from None
        if named.function.name not in {t.function.name for t in tools or []}:
            raise ValueError(f"tool_choice names a tool that is not in tools: {named.function.name!r}")
        raw_choice = "required"
    elif raw_choice not in (None, "auto", "none", "required"):
        raise ValueError("tool_choice must be auto, none, required or a named function")

    raw_format = body.get("response_format")
    response_format = None
    if raw_format is not None:
        try:
            response_format = ResponseFormat.model_validate(raw_format)
        except ValidationError:
            raise ValueError("response_format must be text, json_object or json_schema") from None
        unsupported = (
            provider_kind == "anthropic" and response_format.type != "text"
        ) or (provider_kind == "gemini" and response_format.type == "json_schema")
        if unsupported:
            raise ValueError(
                f"response_format {response_format.type} is not supported for {provider_kind} models here"
            )

    raw_stop = body.get("stop")
    stop = [raw_stop] if isinstance(raw_stop, str) else raw_stop or []
    try:
        options = CallOptions(
            temperature=body.get("temperature"),
            top_p=body.get("top_p"),
            stop=stop,
            response_format=response_format,
            named_tool=named,
        )
    except ValidationError as exc:
        fields = ", ".join(sorted({str(e["loc"][0]) for e in exc.errors()}))
        raise ValueError(f"Invalid value for: {fields}") from None
    return max_tokens, raw_choice, options


class WorkflowProxy:
    """Zero-code-change OpenAI-compatible workflow budget proxy over OpenFlow's 6D ledger."""

    def __init__(
        self,
        store: Store,
        *,
        adaptive_policy: AdaptiveConformalPolicy | None = None,
        rolling_quantile_policy: RollingQuantilePolicy | None = None,
        upstream: UpstreamCallable | None = None,
        models: tuple[ModelDescriptor, ...] | None = None,
        state_db_path: Path | None = None,
        max_cached_workflows: int = 512,
        allowance: Allowance | None = None,
    ) -> None:
        self.store = store
        self.allowance = allowance  # month and day limit shared with every other paid route
        self.adaptive_policy = adaptive_policy or AdaptiveConformalPolicy(
            severe_exceedance_tokens=100,
            state_db_path=state_db_path,
        )
        self.rolling_quantile_policy = rolling_quantile_policy or RollingQuantilePolicy(
            state_db_path=state_db_path,
        )
        self._upstream = upstream
        self._models_override = models
        self.max_cached_workflows = max(16, int(max_cached_workflows))
        self._ledgers: OrderedDict[str, ResearchWorkflowLedger] = OrderedDict()
        self._workflow_policies: OrderedDict[str, ProxyPolicyMode] = OrderedDict()
        self._workflow_overhead_ms: OrderedDict[str, float] = OrderedDict()
        self._hold_since: dict[str, float] = {}
        self._stream_tasks: set[asyncio.Task[Any]] = set()

    def _cache_put(
        self,
        workflow_id: str,
        ledger: ResearchWorkflowLedger,
        requested_policy: ProxyPolicyMode,
    ) -> None:
        self._ledgers[workflow_id] = ledger
        self._ledgers.move_to_end(workflow_id)
        self._workflow_policies[workflow_id] = requested_policy
        self._workflow_policies.move_to_end(workflow_id)
        if workflow_id not in self._workflow_overhead_ms:
            self._workflow_overhead_ms[workflow_id] = 0.0
        self._workflow_overhead_ms.move_to_end(workflow_id)
        while len(self._ledgers) > self.max_cached_workflows:
            old_id, _ = self._ledgers.popitem(last=False)
            self._workflow_policies.pop(old_id, None)
            self._workflow_overhead_ms.pop(old_id, None)

    def _resolve_model(self, requested_model: str) -> ModelDescriptor:
        pool = (
            self._models_override
            if self._models_override is not None
            else tuple(m for m in catalog(self.store, "live") if m.enabled)
        )
        for m in pool:
            if m.id == requested_model or m.provider_model_id == requested_model:
                return m
        raise ValueError(f"Unknown or disabled model for workflow proxy: {requested_model!r}")

    def _priced_model(self, model_id: str) -> ModelDescriptor:
        """Price record for an earlier call, also when its provider is now off or deleted."""
        try:
            return self._resolve_model(model_id)
        except ValueError:
            for model in configured_models(self.store, include_deleted=True):
                if model.id == model_id:
                    return model
            raise

    def _evaluate_policy(
        self,
        requested_policy: ProxyPolicyMode,
        provider_key: str,
    ) -> Literal["global_halt", "budgeted_continuation"]:
        if requested_policy == "adaptive_conformal":
            return self.adaptive_policy.select_policy(provider_key).policy
        if requested_policy == "rolling_quantile":
            return self.rolling_quantile_policy.select_policy(provider_key).policy
        return requested_policy

    def _persisted_meta(self, workflow_id: str) -> dict[str, Any]:
        """Read the proxy metadata (budget and policies) stored when the workflow was created."""
        with Session(self.store.engine) as session:
            row = session.scalars(
                select(ConfigRow).where(ConfigRow.request_id == workflow_id)
            ).first()
        if row is None:
            return {}
        try:
            meta = json.loads(row.config_json)
        except (TypeError, ValueError):
            return {}
        return meta if isinstance(meta, dict) else {}

    def _uncertain_holds(self, ledger: ResearchWorkflowLedger) -> list[dict[str, Any]]:
        """List reservations whose usage is still unknown (the holds that block or shrink headroom)."""
        with Session(self.store.engine) as session:
            rows = session.scalars(
                select(ReservationRow).where(
                    ReservationRow.request_id == ledger.request_id,
                    ReservationRow.state == "uncertain",
                )
            ).all()
        now = time.time()
        holds = []
        for row in rows:
            plan = Plan.model_validate_json(row.plan_json)
            since = self._hold_since.get(row.action_id)
            holds.append(
                {
                    "action_id": row.action_id,
                    "model_id": plan.model_id,
                    "held_tokens": plan.reserved_tokens,
                    "held_micro_usd": plan.reserved_micro_usd,
                    # Age is tracked in-process; it is unknown after a proxy restart.
                    "held_for_s": round(now - since, 1) if since is not None else None,
                }
            )
        return holds

    def _budget_denial(
        self,
        *,
        code: str,
        headers: dict[str, str],
        ledger: ResearchWorkflowLedger,
        budget: ComputeBudget,
        workflow_id: str,
        effective_policy: str,
        requested_policy: str,
        overhead_ms: float,
        cum_overhead: float,
        action_id: str | None = None,
        requested_tokens: int | None = None,
        requested_micro_usd: int = 0,
        requested_latency_ms: int = 0,
        extra: dict[str, Any] | None = None,
        base_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        """Build a typed, non-retryable budget denial that says why and what the user can do."""
        snap = ledger.snapshot()
        holds = self._uncertain_holds(ledger)
        hold_tokens = sum(h["held_tokens"] for h in holds)
        cap = budget.max_total_tokens
        remaining = None if cap is None else max(0, cap - snap.reserved_tokens)
        # Same comparison as the ledger's own, so that the message names the limit that refused.
        hold_cost = sum(h["held_micro_usd"] for h in holds)
        cost_cap = None if budget.max_cost_usd is None else int(budget.max_cost_usd * 1_000_000)
        cost_left = None if cost_cap is None else max(0, cost_cap - snap.reserved_micro_usd)
        over_tokens = (
            0 if cap is None else snap.reserved_tokens + (requested_tokens or 0) - cap
        )
        over_cost = (
            0 if cost_cap is None else snap.reserved_micro_usd + requested_micro_usd - cost_cap
        )
        fits_without_holds = (
            requested_tokens is not None
            and snap.model_calls < budget.max_model_calls
            and (over_tokens > 0 or over_cost > 0)
            and over_tokens <= hold_tokens
            and over_cost <= hold_cost
        )
        if code == "actual_usage_exceeded_reservation":
            kind = "violation"
            retryable: bool | str = False
            message = (
                "Stopped: a provider reported more usage than was reserved, so this workflow is "
                "frozen for review. Start a new workflow after checking the provider's usage."
            )
        elif holds and (code == "usage_unknown_global_halt" or fits_without_holds):
            kind = "hold"
            retryable = "after_reconciliation"
            message = (
                f"Paused, budget may not be used up: {len(holds)} earlier call(s) reported no usage, so "
                f"{hold_tokens:,} tokens{f' and {_usd(hold_cost)}' if hold_cost else ''} are held until their usage is known. Reconcile them via "
                f"POST /v1/workflow-proxy/workflows/{workflow_id}/reconcile (trusted provider usage, "
                "or settle at the reserved amount), then retry this call."
            )
        elif code == "tool_budget_exhausted":
            kind = "exhausted"
            retryable = False
            message = "Stopped: this workflow's tool-call budget is used up."
        elif snap.model_calls >= budget.max_model_calls:
            kind = "exhausted"
            retryable = False
            message = (
                f"Stopped: this workflow used all {budget.max_model_calls} model calls in its budget."
            )
        else:
            kind = "exhausted"
            retryable = False
            short = []
            if over_tokens > 0:
                short.append(
                    f"needs {requested_tokens or 0:,} tokens but only {remaining:,} of {cap:,} remain"
                )
            if over_cost > 0:
                short.append(
                    f"could cost up to {_usd(requested_micro_usd)} but only {_usd(cost_left)} of "
                    f"{_usd(cost_cap)} remains"
                )
            if not short and budget.max_latency_ms is not None and requested_latency_ms > 0:
                short.append(
                    f"needs up to {requested_latency_ms:,} ms, more than is left of this "
                    f"workflow's {budget.max_latency_ms:,} ms"
                )
            reason = " and ".join(short) or "does not fit in what is left of the budget"
            message = f"Stopped: this call {reason}. Start a new workflow with a larger cap."
        status = LEGACY_DENIAL_STATUS if _legacy_denial_requested(headers) else DENIAL_STATUS
        body: dict[str, Any] = {
            "error": {
                "message": message,
                "type": "openflow_budget_rejected",
                "code": code,
                "denial_kind": kind,
                "retryable": retryable,
            },
            "openflow": {
                "workflow_id": workflow_id,
                "policy": effective_policy,
                "requested_policy": requested_policy,
                "usage_status": snap.usage_status,
                "held_tokens": snap.reserved_tokens,
                "spent_tokens_known": snap.consumed_tokens,
                "unknown_usage_hold_tokens": hold_tokens,
                "blocking_holds": holds[:20],
                "remaining_tokens": remaining,
                "requested_tokens": requested_tokens,
                "max_total_tokens": cap,
                "remaining_micro_usd": cost_left,
                "requested_micro_usd": requested_micro_usd,
                "max_micro_usd": cost_cap,
                "model_calls": snap.model_calls,
                "tool_calls": snap.tool_calls,
                "proxy_overhead_ms": overhead_ms,
                "cumulative_proxy_overhead_ms": cum_overhead,
                **(extra or {}),
            },
        }
        if action_id is not None:
            body["openflow"]["action_id"] = action_id
        resp_headers = {
            **(base_headers or {}),
            "X-OpenFlow-Workflow-Id": workflow_id,
            "X-OpenFlow-Policy": effective_policy,
            "X-OpenFlow-Usage-Status": snap.usage_status,
            "X-OpenFlow-Held-Tokens": str(snap.reserved_tokens),
            "X-OpenFlow-Reject-Code": code,
            "X-OpenFlow-Denial-Kind": kind,
            "X-OpenFlow-Proxy-Overhead-Ms": str(overhead_ms),
            "X-OpenFlow-Cumulative-Proxy-Overhead-Ms": str(cum_overhead),
            **NO_RETRY_HEADERS,
        }
        return status, body, resp_headers

    def _get_or_create_ledger(
        self,
        workflow_id: str,
        budget: ComputeBudget,
        *,
        requested_policy: ProxyPolicyMode,
        provider_key: str,
    ) -> tuple[ResearchWorkflowLedger, Literal["global_halt", "budgeted_continuation"]]:
        effective_policy = self._evaluate_policy(requested_policy, provider_key)
        existing = self._ledgers.get(workflow_id)
        if existing is not None:
            if existing.budget != budget:
                raise WorkflowBudgetMismatchError(
                    "Incoming X-OpenFlow-Budget-* headers do not match the persisted workflow budget"
                )
            existing.policy = effective_policy
            self._ledgers.move_to_end(workflow_id)
            self._workflow_policies[workflow_id] = requested_policy
            self._workflow_policies.move_to_end(workflow_id)
            return existing, effective_policy

        persisted = self.store.get(workflow_id)
        if persisted is None:
            self.store.create(
                workflow_id,
                hashlib.sha256(workflow_id.encode("utf-8")).hexdigest(),
                {
                    "schema": "openflow-workflow-proxy-v1",
                    "requested_policy": requested_policy,
                    "effective_policy": effective_policy,
                    "budget": budget.model_dump(mode="json"),
                },
            )
        else:
            # Store.get() never returned the creation metadata, so this check was inert.
            req_meta = self._persisted_meta(workflow_id)
            if "budget" in req_meta:
                persisted_budget = ComputeBudget.model_validate(req_meta["budget"])
                if persisted_budget != budget:
                    raise WorkflowBudgetMismatchError(
                        "Incoming X-OpenFlow-Budget-* headers do not match the persisted workflow budget"
                    )
        try:
            ledger = ResearchWorkflowLedger(budget, self.store, workflow_id, policy=effective_policy)
        except ValueError as exc:
            raise WorkflowBudgetMismatchError(str(exc)) from exc
        self._cache_put(workflow_id, ledger, requested_policy)
        return ledger, effective_policy

    async def _default_upstream(
        self,
        model: ModelDescriptor,
        messages: list[ChatMessage],
        max_tokens: int,
        tools: list[ToolDefinition] | None,
        tool_choice: str | None,
        stream: bool,
        preempt_tokens: int | None,
        *,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        preempt_only_unclosed_thinking: bool = False,
    ) -> ProviderObservation:
        prompt_text = context_text(messages)
        return await live_provider.generate(
            self.store,
            model,
            prompt_text,
            max_tokens,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            stream=stream,
            on_delta=on_delta,
            preempt_at_token_budget=preempt_tokens,
            preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
        )

    def _provider_kind(self, model: ModelDescriptor) -> str | None:
        with Session(self.store.engine) as session:
            row = session.get(ProviderConnectionRow, model.provider)
            return json.loads(row.config_json).get("kind") if row is not None else None

    async def _invoke_upstream(
        self,
        model: ModelDescriptor,
        messages: list[ChatMessage],
        max_tokens: int,
        tools: list[ToolDefinition] | None,
        tool_choice: str | None,
        stream: bool,
        preempt_tokens: int | None,
        *,
        options: CallOptions,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        preempt_only_unclosed_thinking: bool = False,
    ) -> ProviderObservation:
        if self._upstream is None:
            with call_options(options), patient_http():
                return await self._default_upstream(
                    model,
                    messages,
                    max_tokens,
                    tools,
                    tool_choice,
                    stream,
                    preempt_tokens,
                    on_delta=on_delta,
                    preempt_only_unclosed_thinking=preempt_only_unclosed_thinking,
                )
        sig = inspect.signature(self._upstream)
        kwargs: dict[str, Any] = {}
        if "on_delta" in sig.parameters:
            kwargs["on_delta"] = on_delta
        if "preempt_only_unclosed_thinking" in sig.parameters:
            kwargs["preempt_only_unclosed_thinking"] = preempt_only_unclosed_thinking
        with call_options(options):
            return await self._upstream(
                model, messages, max_tokens, tools, tool_choice, stream, preempt_tokens, **kwargs
            )

    def _prepare_and_reserve(
        self,
        body: dict[str, Any],
        raw_headers: dict[str, str],
        t_enter: float,
    ) -> tuple[dict[str, Any] | None, tuple[int, dict[str, Any], dict[str, str]] | None]:
        """Validate OpenAI request + 6D budget headers and perform atomic pre-dispatch reservation."""
        headers = {k.lower(): v for k, v in raw_headers.items()}

        workflow_id = (headers.get("x-openflow-workflow-id") or "").strip()
        if not workflow_id or len(workflow_id) > 120:
            return None, (
                400,
                {
                    "error": {
                        "message": "Missing or invalid X-OpenFlow-Workflow-Id header",
                        "type": "invalid_request_error",
                        "code": "missing_workflow_id",
                    }
                },
                {},
            )

        requested_policy_raw = (headers.get("x-openflow-policy") or "global_halt").strip().lower()
        if requested_policy_raw not in (
            "global_halt",
            "budgeted_continuation",
            "rolling_quantile",
            "adaptive_conformal",
        ):
            return None, (
                400,
                {
                    "error": {
                        "message": f"Unsupported X-OpenFlow-Policy: {requested_policy_raw!r}",
                        "type": "invalid_request_error",
                        "code": "invalid_policy",
                    }
                },
                {},
            )
        requested_policy: ProxyPolicyMode = requested_policy_raw  # type: ignore[assignment]

        preempt_settle_mode = (headers.get("x-openflow-preempt-settle") or "unknown").strip().lower()
        if preempt_settle_mode not in ("unknown", "cap"):
            return None, (
                400,
                {
                    "error": {
                        "message": f"Unsupported X-OpenFlow-Preempt-Settle: {preempt_settle_mode!r}",
                        "type": "invalid_request_error",
                        "code": "invalid_preempt_settle",
                    }
                },
                {},
            )

        try:
            max_total_tokens = _parse_int_header(
                headers, "X-OpenFlow-Budget-Tokens", 4096, lo=64, hi=1_000_000
            )
            max_model_calls = _parse_int_header(
                headers, "X-OpenFlow-Budget-Calls", 10, lo=1, hi=20
            )
            max_cost_usd = _parse_decimal_header(headers, "X-OpenFlow-Budget-Cost-Usd")
            max_latency_ms = _parse_int_header(
                headers, "X-OpenFlow-Budget-Latency-Ms", 300_000, lo=100, hi=3_600_000
            )
            max_tool_calls = _parse_int_header(
                headers, "X-OpenFlow-Budget-Tool-Calls", 16, lo=0, hi=128
            )
            max_verification_calls = _parse_int_header(
                headers, "X-OpenFlow-Budget-Verify-Calls", 16, lo=0, hi=128
            )
            estimated_latency_ms = _parse_int_header(
                headers, "X-OpenFlow-Estimated-Latency-Ms", 0, lo=0, hi=3_600_000
            )
            preempt_tokens = (
                _parse_int_header(headers, "X-OpenFlow-Preempt-Tokens", 0, lo=1, hi=65536)
                if headers.get("x-openflow-preempt-tokens")
                else None
            )
            preempt_only_unclosed_thinking = _parse_bool_header(
                headers, "X-OpenFlow-Preempt-Only-Thinking", False
            )
        except ValueError as exc:
            return None, (
                400,
                {"error": {"message": str(exc), "type": "invalid_request_error", "code": "invalid_budget_header"}},
                {},
            )

        requested_model = str(body.get("model") or "").strip()
        if not requested_model:
            return None, (
                400,
                {"error": {"message": "Missing model field", "type": "invalid_request_error", "code": "missing_model"}},
                {},
            )
        try:
            model = self._resolve_model(requested_model)
        except ValueError as exc:
            return None, (
                404,
                {"error": {"message": str(exc), "type": "invalid_request_error", "code": "model_not_found"}},
                {},
            )

        raw_messages = body.get("messages")
        if not isinstance(raw_messages, list) or not raw_messages:
            return None, (
                400,
                {"error": {"message": "messages must be a non-empty list", "type": "invalid_request_error"}},
                {},
            )
        try:
            messages = [ChatMessage.model_validate(m) for m in raw_messages]
            raw_tools = body.get("tools")
            tools = (
                [ToolDefinition.model_validate(t) for t in raw_tools]
                if isinstance(raw_tools, list) and raw_tools
                else None
            )
        except (ValidationError, ValueError, TypeError) as exc:
            return None, (
                400,
                {"error": {"message": f"Invalid OpenAI payload: {exc}", "type": "invalid_request_error"}},
                {},
            )

        try:
            max_tokens, tool_choice, options = _parse_call_options(
                body, tools, self._provider_kind(model)
            )
        except ValueError as exc:
            return None, (
                400,
                {
                    "error": {
                        "message": str(exc),
                        "type": "invalid_request_error",
                        "code": "invalid_or_unsupported_parameter",
                    }
                },
                {},
            )
        max_tokens = max(1, min(max_tokens, model.output_limit))
        provider_key = f"{model.provider}:{model.provider_model_id or model.id}"

        budget = ComputeBudget(
            max_cost_usd=max_cost_usd,
            max_total_tokens=max_total_tokens,
            max_model_calls=max_model_calls,
            max_tool_calls=max_tool_calls,
            max_verification_calls=max_verification_calls,
            max_latency_ms=max_latency_ms,
        )
        try:
            ledger, effective_policy = self._get_or_create_ledger(
                workflow_id, budget, requested_policy=requested_policy, provider_key=provider_key
            )
        except WorkflowBudgetMismatchError as exc:
            return None, (
                409,
                {
                    "error": {
                        "message": str(exc),
                        "type": "invalid_request_error",
                        "code": "workflow_budget_mismatch",
                    }
                },
                {"X-OpenFlow-Workflow-Id": workflow_id, **NO_RETRY_HEADERS},
            )

        # Enforce tool-call dimension before upstream dispatch when tools are requested with zero budget.
        if tools and tool_choice != "none" and budget.max_tool_calls == 0:
            overhead_ms = round((time.monotonic() - t_enter) * 1000.0, 2)
            cum_overhead = round(self._workflow_overhead_ms.get(workflow_id, 0.0) + overhead_ms, 2)
            self._workflow_overhead_ms[workflow_id] = cum_overhead
            return None, self._budget_denial(
                code="tool_budget_exhausted",
                headers=headers,
                ledger=ledger,
                budget=budget,
                workflow_id=workflow_id,
                effective_policy=effective_policy,
                requested_policy=requested_policy,
                overhead_ms=overhead_ms,
                cum_overhead=cum_overhead,
            )

        # Conservative pre-dispatch token & cost reservation (including images, tool schemas, and ACI buffer).
        dispatch_text = context_text(messages)
        image_count = count_message_images(messages)
        if image_count and not model.supports_vision and is_priced(model):
            return None, (
                400,
                {
                    "error": {
                        "message": "This model has no image support saved, so what an image costs "
                        "is unknown. Add its most tokens per image in Connections.",
                        "type": "invalid_request_error",
                        "code": "image_cost_unknown",
                    }
                },
                NO_RETRY_HEADERS,
            )
        image_tokens = image_count * model.max_tokens_per_image
        tool_tokens = estimate_tool_schema_tokens(tools, synthetic=model.synthetic)
        format_tokens = (
            token_bound(options.response_format.model_dump_json())
            if options.response_format is not None and options.response_format.json_schema
            else 0
        )
        base_input_tokens = (
            reservation_input_tokens(profile(dispatch_text), model)
            + image_tokens
            + tool_tokens
            + format_tokens
        )
        price_step = long_prompt_tokens(model.provider_model_id or "")
        if is_priced(model) and base_input_tokens > price_step:
            return None, (
                400,
                {
                    "error": {
                        "message": f"This prompt could reach {base_input_tokens:,} tokens. Providers "
                        f"charge more above {price_step:,}, so it is not sent.",
                        "type": "invalid_request_error",
                        "code": "context_length_exceeded",
                    }
                },
                NO_RETRY_HEADERS,
            )
        base_reserved = base_input_tokens + max_tokens
        if requested_policy == "adaptive_conformal":
            reserved_tokens = self.adaptive_policy.adjust_token_reservation(
                provider_key, base_reserved, max_context_limit=model.context_limit
            )
        elif requested_policy == "rolling_quantile":
            reserved_tokens = self.rolling_quantile_policy.adjust_token_reservation(
                provider_key, base_reserved, max_context_limit=model.context_limit
            )
        else:
            reserved_tokens = base_reserved

        reserved_cost = estimate_cost(model, base_input_tokens, max(1, reserved_tokens - base_input_tokens))
        idempotency_key = (headers.get("idempotency-key") or "").strip()
        call_name = (
            hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:32]
            if idempotency_key
            else uuid4().hex[:12]
        )
        action_id = (headers.get("x-openflow-action-id") or f"{workflow_id}:{call_name}").strip()
        plan = Plan(
            model_id=model.id,
            tier=model.tier,
            max_output_tokens=max_tokens,
            estimated_input_tokens=base_input_tokens,
            reserved_tokens=reserved_tokens,
            reserved_micro_usd=reserved_cost,
            reason=f"workflow_proxy_{effective_policy}",
        )

        with Session(self.store.engine) as session:
            duplicate = session.get(ReservationRow, action_id) is not None
        if duplicate:
            # A repeated action ID is an idempotency conflict, not a budget decision: the
            # original call was already reserved and must not be dispatched twice.
            return None, _duplicate_action(workflow_id, action_id)

        # The month and day limit comes first; a workflow denial below gives it straight back.
        allowance_action = None
        if self.allowance is not None and reserved_cost > 0 and not model.synthetic:
            allowance_action = _allowance_action(action_id)
            try:
                decision = self.allowance.reserve(
                    allowance_action, reserved_cost, label=f"Workflow {workflow_id}"
                )
            except ValueError:  # an identical call is being admitted right now
                return None, _duplicate_action(workflow_id, action_id)
            if not decision.admitted:
                overhead_ms = round((time.monotonic() - t_enter) * 1000.0, 2)
                return None, (
                    LEGACY_DENIAL_STATUS if _legacy_denial_requested(headers) else DENIAL_STATUS,
                    {
                        "error": {
                            "message": decision.message,
                            "type": "openflow_budget_rejected",
                            "code": "allowance_denied",
                            "denial_kind": decision.kind,
                            "retryable": "after_reconciliation" if decision.kind == "hold" else False,
                        },
                        "openflow": {
                            "workflow_id": workflow_id,
                            "action_id": action_id,
                            "blocking_scope": decision.blocking_scope,
                            "allowance": decision.snapshot,
                            "proxy_overhead_ms": overhead_ms,
                        },
                    },
                    {
                        "X-OpenFlow-Workflow-Id": workflow_id,
                        "X-OpenFlow-Reject-Code": "allowance_denied",
                        "X-OpenFlow-Denial-Kind": decision.kind or "exhausted",
                        **NO_RETRY_HEADERS,
                    },
                )

        if not ledger.reserve(action_id, plan, estimated_latency_ms=estimated_latency_ms):
            if allowance_action is not None:
                self.allowance.release_unsent(allowance_action)
            snap = ledger.snapshot()
            overhead_ms = round((time.monotonic() - t_enter) * 1000.0, 2)
            cum_overhead = round(self._workflow_overhead_ms.get(workflow_id, 0.0) + overhead_ms, 2)
            self._workflow_overhead_ms[workflow_id] = cum_overhead
            code = (
                "actual_usage_exceeded_reservation"
                if snap.usage_status == "actual_exceeded_reservation"
                else "usage_unknown_global_halt"
                if snap.usage_status == "unknown" and effective_policy == "global_halt"
                else "budget_exhausted"
            )
            return None, self._budget_denial(
                code=code,
                headers=headers,
                ledger=ledger,
                budget=budget,
                workflow_id=workflow_id,
                effective_policy=effective_policy,
                requested_policy=requested_policy,
                overhead_ms=overhead_ms,
                cum_overhead=cum_overhead,
                action_id=action_id,
                requested_tokens=reserved_tokens,
                requested_micro_usd=reserved_cost,
                requested_latency_ms=estimated_latency_ms,
            )

        return {
            "workflow_id": workflow_id,
            "action_id": action_id,
            "requested_policy": requested_policy,
            "effective_policy": effective_policy,
            "provider_key": provider_key,
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "call_options": options,
            "ignored_parameters": sorted(
                k for k, v in body.items() if v is not None and k not in _HANDLED_FIELDS
            ),
            "max_tokens": max_tokens,
            "base_input_tokens": base_input_tokens,
            "base_reserved": base_reserved,
            "plan": plan,
            "ledger": ledger,
            "allowance_action": allowance_action,
            "budget": budget,
            "preempt_tokens": preempt_tokens,
            "preempt_only_unclosed_thinking": preempt_only_unclosed_thinking,
            "preempt_settle_mode": preempt_settle_mode,
            "use_stream": bool(body.get("stream", False)) or (preempt_tokens is not None),
            "client_wants_stream": bool(body.get("stream", False)),
            "headers": headers,
        }, None

    def _settle_allowance(
        self, ctx: dict[str, Any], cost_micro_usd: int | None, *, reason: str | None = None
    ) -> None:
        if ctx["allowance_action"] is not None:
            self.allowance.settle(ctx["allowance_action"], cost_micro_usd, reason=reason)

    def _settle_lost(self, ctx: dict[str, Any]) -> None:
        """The call ended without an answer to read, so its usage is unknown."""
        ctx["ledger"].settle(ctx["action_id"], None, ctx["model"])
        self._hold_since[ctx["action_id"]] = time.time()
        self._settle_allowance(ctx, None)

    def _settle_and_build_response(
        self,
        ctx: dict[str, Any],
        obs: ProviderObservation,
        t_enter: float,
        upstream_ms: float,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        ledger: ResearchWorkflowLedger = ctx["ledger"]
        model: ModelDescriptor = ctx["model"]
        plan: Plan = ctx["plan"]
        workflow_id: str = ctx["workflow_id"]
        action_id: str = ctx["action_id"]
        effective_policy: str = ctx["effective_policy"]
        requested_policy: str = ctx["requested_policy"]
        provider_key: str = ctx["provider_key"]

        is_preempted = obs.error == "stream_preempted_budget_cap"
        settle_usage = obs.usage
        if is_preempted and settle_usage is None and ctx["preempt_settle_mode"] == "cap":
            settle_usage = Usage(
                input_tokens=ctx["base_input_tokens"],
                output_tokens=ctx["max_tokens"],
                reported_cost_micro_usd=plan.reserved_micro_usd,
            )

        ledger.settle(action_id, settle_usage, model, actual_latency_ms=round(upstream_ms))
        usage_known = settle_usage is not None and settle_usage.known
        if not usage_known:
            self._hold_since[action_id] = time.time()
        actual_cost = _cost_of(settle_usage, model) if usage_known else None
        self._settle_allowance(ctx, actual_cost, reason=obs.error or missing_price(model, obs.usage))

        tool_budget_rejected = bool(
            obs.tool_calls and not ledger.reserve_tool(len(obs.tool_calls))
        )

        snap = ledger.snapshot()
        if usage_known and obs.error != "provider_unreachable":
            self.adaptive_policy.observe(
                provider_key,
                reserved_tokens=plan.reserved_tokens,
                actual_tokens=settle_usage.total_tokens,
                reserved_micro_usd=plan.reserved_micro_usd,
                actual_micro_usd=actual_cost,
                base_reserved_tokens=ctx["base_reserved"],
            )
            self.rolling_quantile_policy.observe(
                provider_key,
                reserved_tokens=plan.reserved_tokens,
                actual_tokens=settle_usage.total_tokens,
                reserved_micro_usd=plan.reserved_micro_usd,
                actual_micro_usd=actual_cost,
                base_reserved_tokens=ctx["base_reserved"],
            )

        total_ms = (time.monotonic() - t_enter) * 1000.0
        proxy_overhead_ms = round(max(0.0, total_ms - upstream_ms), 2)
        cum_overhead = round(self._workflow_overhead_ms.get(workflow_id, 0.0) + proxy_overhead_ms, 2)
        self._workflow_overhead_ms[workflow_id] = cum_overhead

        resp_headers = {
            "X-OpenFlow-Workflow-Id": workflow_id,
            "X-OpenFlow-Action-Id": action_id,
            "X-OpenFlow-Policy": effective_policy,
            "X-OpenFlow-Usage-Status": snap.usage_status,
            "X-OpenFlow-Held-Tokens": str(snap.reserved_tokens),
            "X-OpenFlow-Proxy-Overhead-Ms": str(proxy_overhead_ms),
            "X-OpenFlow-Cumulative-Proxy-Overhead-Ms": str(cum_overhead),
        }

        if tool_budget_rejected:
            return self._budget_denial(
                code="tool_budget_exhausted",
                headers=ctx["headers"],
                ledger=ledger,
                budget=ctx["budget"],
                workflow_id=workflow_id,
                effective_policy=effective_policy,
                requested_policy=requested_policy,
                overhead_ms=proxy_overhead_ms,
                cum_overhead=cum_overhead,
                action_id=action_id,
                extra={"upstream_ms": round(upstream_ms, 2)},
                base_headers={"X-OpenFlow-Action-Id": action_id},
            )

        if obs.error is not None and not is_preempted and obs.answer is None:
            return (
                502,
                {
                    "error": {
                        "message": f"Upstream provider error: {obs.error}",
                        "type": "upstream_provider_error",
                        "code": obs.error,
                    },
                    "openflow": {
                        "workflow_id": workflow_id,
                        "action_id": action_id,
                        "policy": effective_policy,
                        "usage_status": snap.usage_status,
                        "held_tokens": snap.reserved_tokens,
                        "upstream_ms": round(upstream_ms, 2),
                        "proxy_overhead_ms": proxy_overhead_ms,
                        "cumulative_proxy_overhead_ms": cum_overhead,
                    },
                },
                # The call may have been paid for, so a client must not repeat it by itself.
                resp_headers if usage_known and not settle_usage.total_tokens
                else {**resp_headers, **NO_RETRY_HEADERS},
            )

        created = int(time.time())
        usage_payload = (
            {
                "prompt_tokens": settle_usage.input_tokens,
                "completion_tokens": settle_usage.output_tokens,
                "total_tokens": settle_usage.total_tokens,
            }
            if usage_known
            else None
        )
        msg_payload: dict[str, Any] = {"role": "assistant", "content": obs.answer or "" if is_preempted else obs.answer}
        if obs.tool_calls:
            msg_payload["tool_calls"] = [tc.model_dump() for tc in obs.tool_calls]

        response_json: dict[str, Any] = {
            "id": f"chatcmpl-{action_id}",
            "object": "chat.completion",
            "created": created,
            "model": obs.reported_model_id or model.provider_model_id or model.id,
            "choices": [
                {
                    "index": 0,
                    "message": msg_payload,
                    "finish_reason": "length" if is_preempted else obs.finish_reason,
                }
            ],
            "usage": usage_payload,
            "openflow": {
                "workflow_id": workflow_id,
                "action_id": action_id,
                "policy": effective_policy,
                "requested_policy": requested_policy,
                "usage_status": snap.usage_status,
                "held_tokens": snap.reserved_tokens,
                "consumed_tokens": snap.consumed_tokens,
                "model_calls": snap.model_calls,
                "tool_calls": snap.tool_calls,
                "preempted": is_preempted,
                "upstream_ms": round(upstream_ms, 2),
                "proxy_overhead_ms": proxy_overhead_ms,
                "cumulative_proxy_overhead_ms": cum_overhead,
                "error": obs.error,
                "ignored_parameters": ctx["ignored_parameters"],
            },
        }
        return 200, response_json, resp_headers

    async def handle_chat_completions(
        self,
        body: dict[str, Any],
        raw_headers: dict[str, str],
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        """Process one buffered OpenAI-compatible `/chat/completions` call under the shared workflow ledger."""
        t_enter = time.monotonic()
        ctx, err = self._prepare_and_reserve(body, raw_headers, t_enter)
        if err is not None:
            return err
        assert ctx is not None

        t_up_start = time.monotonic()
        try:
            obs = await self._invoke_upstream(
                ctx["model"],
                ctx["messages"],
                ctx["max_tokens"],
                ctx["tools"],
                ctx["tool_choice"],
                ctx["use_stream"],
                ctx["preempt_tokens"],
                options=ctx["call_options"],
                preempt_only_unclosed_thinking=ctx["preempt_only_unclosed_thinking"],
            )
        except BaseException:
            self._settle_lost(ctx)
            raise
        upstream_ms = (time.monotonic() - t_up_start) * 1000.0
        return self._settle_and_build_response(ctx, obs, t_enter, upstream_ms)

    async def handle_chat_completions_stream(
        self,
        body: dict[str, Any],
        raw_headers: dict[str, str],
    ) -> tuple[int, dict[str, Any] | None, dict[str, str], AsyncIterator[str] | None]:
        """Process a streaming OpenAI-compatible `/chat/completions` call (`stream: true`).

        Performs atomic pre-dispatch 6D reservation before streaming begins; returns an error
        JSON tuple immediately on admission rejection, or a shielded SSE chunk generator
        that settles the ledger even if the client disconnects mid-stream.
        """
        t_enter = time.monotonic()
        ctx, err = self._prepare_and_reserve(body, raw_headers, t_enter)
        if err is not None:
            status_code, payload, headers = err
            return status_code, payload, headers, None
        assert ctx is not None

        delta_queue: asyncio.Queue[str | None] = asyncio.Queue()
        created = int(time.time())
        action_id: str = ctx["action_id"]
        model: ModelDescriptor = ctx["model"]
        model_label = model.provider_model_id or model.id

        async def on_delta(piece: str) -> None:
            await delta_queue.put(piece)

        async def _run_upstream() -> tuple[int, dict[str, Any], dict[str, str]]:
            # Settle here, not in the response generator: a client that disconnects stops the
            # generator, and the provider's usage must still reach the ledger.
            t_up_start = time.monotonic()
            try:
                obs = await self._invoke_upstream(
                    ctx["model"],
                    ctx["messages"],
                    ctx["max_tokens"],
                    ctx["tools"],
                    ctx["tool_choice"],
                    True,
                    ctx["preempt_tokens"],
                    options=ctx["call_options"],
                    on_delta=on_delta,
                    preempt_only_unclosed_thinking=ctx["preempt_only_unclosed_thinking"],
                )
            except BaseException:
                self._settle_lost(ctx)
                raise
            finally:
                await delta_queue.put(None)
            upstream_ms = (time.monotonic() - t_up_start) * 1000.0
            return self._settle_and_build_response(ctx, obs, t_enter, upstream_ms)

        task = asyncio.create_task(_run_upstream())
        self._stream_tasks.add(task)  # the event loop alone keeps only a weak reference
        task.add_done_callback(self._stream_tasks.discard)

        initial_headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-OpenFlow-Workflow-Id": ctx["workflow_id"],
            "X-OpenFlow-Action-Id": action_id,
            "X-OpenFlow-Policy": ctx["effective_policy"],
        }

        async def sse_generator() -> AsyncIterator[str]:
            first_chunk = True
            while True:
                piece = await delta_queue.get()
                if piece is None:
                    break
                delta_obj: dict[str, Any] = (
                    {"role": "assistant", "content": piece} if first_chunk else {"content": piece}
                )
                first_chunk = False
                ev = {
                    "id": f"chatcmpl-{action_id}",
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_label,
                    "choices": [{"index": 0, "delta": delta_obj, "finish_reason": None}],
                }
                yield f"data: {json.dumps(ev)}\n\n"

            status_code, payload, _ = await asyncio.shield(task)
            if status_code != 200:
                yield f"data: {json.dumps(payload)}\n\n"
                yield "data: [DONE]\n\n"
                return

            msg = payload["choices"][0]["message"]
            final_delta: dict[str, Any] = {}
            if first_chunk and msg.get("content"):
                final_delta["role"] = "assistant"
                final_delta["content"] = msg["content"]
            if msg.get("tool_calls"):
                final_delta["tool_calls"] = stream_tool_calls(msg["tool_calls"])
            final_chunk: dict[str, Any] = {
                "id": payload["id"],
                "object": "chat.completion.chunk",
                "created": payload["created"],
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "delta": final_delta,
                        "finish_reason": payload["choices"][0]["finish_reason"],
                    }
                ],
                "usage": payload["usage"],
                "openflow": payload["openflow"],
            }
            yield f"data: {json.dumps(final_chunk)}\n\n"
            yield "data: [DONE]\n\n"

        return 200, None, initial_headers, sse_generator()

    async def shutdown(self, wait_seconds: float = 10.0) -> None:
        """Let calls whose client has gone finish, so that their real usage is recorded."""
        if self._stream_tasks:
            await asyncio.wait(set(self._stream_tasks), timeout=wait_seconds)

    def inspect_workflow(self, workflow_id: str) -> dict[str, Any] | None:
        ledger = self._ledgers.get(workflow_id)
        requested_policy: str | None = self._workflow_policies.get(workflow_id)
        if ledger is None:
            with Session(self.store.engine) as session:
                ledger_row = session.get(LedgerRow, workflow_id)
            if ledger_row is None:
                return None
            try:
                budget = ComputeBudget.model_validate_json(ledger_row.budget_json)
            except (ValidationError, ValueError, TypeError):
                return None
            # Restore the policy the workflow was created with; defaulting every reloaded
            # workflow to global_halt made restarted Budgeted Continuation runs look halted.
            meta = self._persisted_meta(workflow_id)
            eff_policy: Literal["global_halt", "budgeted_continuation"] = (
                "budgeted_continuation"
                if meta.get("effective_policy") == "budgeted_continuation"
                else "global_halt"
            )
            requested_policy = requested_policy or meta.get("requested_policy") or eff_policy
            ledger = ResearchWorkflowLedger(budget, self.store, workflow_id, policy=eff_policy)
            self._cache_put(workflow_id, ledger, eff_policy)
        chk = ledger.check_held_commitment_invariant(phase="proxy_inspect")
        return {
            "workflow_id": workflow_id,
            "requested_policy": requested_policy,
            "effective_policy": ledger.policy,
            "cumulative_proxy_overhead_ms": round(self._workflow_overhead_ms.get(workflow_id, 0.0), 2),
            "snapshot": asdict(ledger.snapshot()),
            "reservation_breakdown": ledger.reservation_breakdown(),
            "unknown_usage_holds": self._uncertain_holds(ledger),
            "invariant": {
                "held_within_budget": chk.held_within_budget,
                "held_within_budget_strict": chk.held_within_budget_strict,
                "pre_violation_invariant_ok": chk.pre_violation_invariant_ok,
                "accounting_identity_exact": chk.accounting_identity_exact,
                "held_tokens": chk.held_tokens,
                "settled_tokens": chk.settled_tokens,
                "uncertain_reserved_tokens": chk.uncertain_reserved_tokens,
                "violations": list(chk.violations),
            },
        }

    def reconcile_late_usage(
        self,
        workflow_id: str,
        action_id: str,
        usage: Usage | None,
        model_id: str | None = None,
        *,
        source: str = "provider_usage_api",
        settle_at_reservation: bool = False,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Close an unknown-usage hold when trusted usage arrives, or settle it at its reservation.

        `settle_at_reservation=True` is the operator release path: it records the full reserved
        amount as spent. That never weakens the cap (the hold already counted in full) but it
        clears the unknown status that blocks Global Halt workflows. Every reconciliation is
        written to the request's event log with its source.
        """
        if source not in LATE_USAGE_SOURCES:
            raise ValueError(f"Unsupported late-usage source: {source!r}")
        ledger = self._ledgers.get(workflow_id)
        if ledger is None:
            info = self.inspect_workflow(workflow_id)
            if info is None:
                raise ValueError(f"Unknown workflow_id: {workflow_id}")
            ledger = self._ledgers[workflow_id]
        with Session(self.store.engine) as session:
            row = session.get(ReservationRow, action_id)
            plan_json = row.plan_json if row is not None and row.request_id == workflow_id else None
        if plan_json is None:
            raise ValueError(f"Unknown action_id for workflow {workflow_id!r}: {action_id!r}")
        plan = Plan.model_validate_json(plan_json)
        if settle_at_reservation:
            usage = Usage(
                input_tokens=plan.estimated_input_tokens,
                output_tokens=max(0, plan.reserved_tokens - plan.estimated_input_tokens),
                reported_cost_micro_usd=plan.reserved_micro_usd,
            )
        if usage is None:
            raise ValueError("Provide trusted usage or settle_at_reservation")
        # Price the late usage with the model that was actually reserved, not the pool's first model.
        model = self._priced_model(model_id or plan.model_id)
        if missing_price(model, usage):
            raise ValueError(
                "This model has no cache-write price. Enter it in Connections first, or give the "
                "cost from the provider's bill."
            )
        result = ledger.reconcile_uncertain(action_id, usage, model)
        if self.allowance is not None:
            try:
                self.allowance.reconcile(
                    _allowance_action(action_id),
                    _cost_of(with_billed_cost(model, usage) or usage, model),
                )
            except ValueError:
                pass  # free, made before a limit was set, or already settled in the dashboard
        self._hold_since.pop(action_id, None)
        self.store.event(
            workflow_id,
            "late_usage_reconciled",
            {
                "action_id": action_id,
                "source": source,
                "settled_at_reservation": settle_at_reservation,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "reported_cost_micro_usd": usage.reported_cost_micro_usd,
                "exceeded_reservation": result["exceeded_reservation"],
                "note": (note or "")[:500],
            },
        )
        return self.inspect_workflow(workflow_id) or {"workflow_id": workflow_id}

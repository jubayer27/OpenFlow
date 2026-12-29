"""Local research API with persisted request inspection and live trace events."""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from collections.abc import Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from computeflow import __version__, conversations, saved_data
from computeflow.allowance import Allowance
from computeflow.calibrated_tier_router import (
    CalibratedTierRouterV2,
    load_default_calibrated_tier_router,
)
from computeflow.connections import (
    ConnectionConfigError,
    ConnectionCreate,
    ConnectionUpdate,
    clean_api_key,
    create_connection,
    delete_connection,
    list_connections,
    require_known_costs,
    update_connection,
)
from computeflow.contracts import (
    AccountingMode,
    ChatCompletionRequest,
    ChatComputeOptions,
    ChatMessage,
    ComputeBudget,
    ContentPart,
    ExecuteRequest,
    ExecuteResult,
    ExperimentConfig,
    ImageUrlSpec,
    ModelDescriptor,
    PolicyConfig,
    Usage,
    count_message_images,
)
from computeflow.experiments import ExperimentService, hash_json, validate_config
from computeflow.live_provider import (
    check_connection,
    discover_local_llms,
    preview_provider_models,
)
from computeflow.live_workflow import WorkflowRequest, WorkflowService, free_pool
from computeflow.local_companion import (
    CompanionRunRequest,
    companion_models,
    list_workspace_directory,
    preview_workspace_file,
    propose_pc_actions,
    run_companion,
    select_live_pool,
    workspace_root,
)
from computeflow.planner import estimate_tool_schema_tokens, plan, profile, reservation_input_tokens
from computeflow.policies import checksum, ensure_defaults
from computeflow.process_lock import only_user_of
from computeflow.registry import MODELS, catalog
from computeflow.research.gain_demo import GainDemoRequest, run_gain_demo
from computeflow.service import RequestService
from computeflow.storage import Store
from computeflow.task_files import StaleFile, TaskFiles, task_edit, workspace_context
from computeflow.task_router import analyze
from computeflow.v11_router import advise_routing_regime, v11_routing_evidence
from computeflow.video.routes import Answer as VideoAnswer
from computeflow.video.routes import build_router as build_video_router
from computeflow.video.studio import Busy as VideoBusy
from computeflow.video.studio import VideoService
from computeflow.workflow_proxy import WorkflowProxy, is_priced, stream_tool_calls


@lru_cache
def get_store() -> Store:
    return Store()


@lru_cache
def _allowance_for_store(store: Store) -> Allowance:
    return Allowance(store)


def get_allowance() -> Allowance:
    return _allowance_for_store(get_store())


@lru_cache
def get_workflow_proxy() -> WorkflowProxy:
    return WorkflowProxy(get_store(), allowance=get_allowance())


@lru_cache
def get_service() -> RequestService:
    return RequestService(get_store())


@lru_cache
def _workflows_for_store(store: Store) -> WorkflowService:
    return WorkflowService(store)


def get_workflows() -> WorkflowService:
    return _workflows_for_store(get_store())


@lru_cache
def get_calibrated_tier_router() -> CalibratedTierRouterV2:
    return load_default_calibrated_tier_router()


@lru_cache
def get_experiments() -> ExperimentService:
    return ExperimentService(get_store(), get_service())


@lru_cache
def get_videos() -> VideoService:
    return VideoService()


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = get_store()
    # Recovery treats every open hold as left over from a crash, so nobody else may be using them.
    with only_user_of(store):
        store.recover_interrupted()
        get_allowance().mark_interrupted()
        ensure_defaults(store)
        get_videos().store.recover()
        yield
        await get_videos().shutdown()
        get_videos.cache_clear()
        await get_workflows().shutdown()
        await get_experiments().shutdown()
        await get_service().shutdown()
        await get_workflow_proxy().shutdown()


def require_auth(request: Request, authorization: str | None = Header(default=None)) -> None:
    origin = request.headers.get("origin")
    allowed_origins = {
        value.strip()
        for value in os.getenv(
            "COMPUTEFLOW_ALLOWED_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000"
        ).split(",")
        if value.strip()
    }
    allowed_origins.add(str(request.base_url).rstrip("/"))
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        origin is not None and origin not in allowed_origins
    ):
        raise HTTPException(status_code=403, detail="Browser origin is not allowed")
    key = os.getenv("COMPUTEFLOW_API_KEY")
    if key and not secrets.compare_digest(
        (authorization or "").encode("utf-8"), f"Bearer {key}".encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid API credential")


# One message may hold 16 images of 2.8 MB each.
MAX_BODY_BYTES = 50_000_000
# Files for a video go straight to disk, and their route counts them itself.
VIDEO_UPLOAD_PATH = re.compile(r"/v1/videos/[^/]+/assets")


class BodyLimit:
    """Refuse a request body before it fills the memory of this computer."""

    def __init__(self, app, limit: int = MAX_BODY_BYTES):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or VIDEO_UPLOAD_PATH.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        received = 0

        async def limited():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.limit:
                raise HTTPException(status_code=413, detail="The request is larger than 50 MB")
            return message

        await self.app(scope, limited, send)


app = FastAPI(
    title="ComputeFlow", version=__version__, lifespan=lifespan, dependencies=[Depends(require_auth)]
)
app.add_middleware(BodyLimit)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[
        host.strip()
        for host in os.getenv("COMPUTEFLOW_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
        if host.strip()
    ],
)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(request: Request, error: RequestValidationError):
    # Pydantic's default error input can contain an entire provider form and its key.
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
                for item in error.errors()
            ]
        },
    )


def validate_request(request: ExecuteRequest) -> PolicyConfig:
    ensure_defaults(get_store())
    stored = get_store().get_policy(request.policy)
    if stored is None:
        raise HTTPException(status_code=422, detail="Unknown policy revision")
    if request.model_pool is not None and any(
        model_id not in {m.id for m in catalog(get_store(), request.execution_mode)}
        for model_id in request.model_pool
    ):
        raise HTTPException(status_code=422, detail="Unknown model in pool")
    if request.execution_mode == "live":
        if (
            request.constraints.max_cost_usd is None
            or request.constraints.accounting_mode != "best_effort"
        ):
            raise HTTPException(
                status_code=422,
                detail="Live requests require a cost cap and best_effort accounting",
            )
        if request.mock_scenario != "success":
            raise HTTPException(
                status_code=422, detail="Mock fault injection is unavailable in live mode"
            )
        if not any(m.enabled for m in catalog(get_store(), "live")):
            raise HTTPException(
                status_code=422, detail="Add and enable a real provider model first"
            )
    policy = PolicyConfig.model_validate(stored["config"])
    if policy.initial_selector_sha256 is not None:
        raise HTTPException(
            status_code=409,
            detail="Learned selector policies require offline server-side artifact injection",
        )
    return policy


@app.get("/health/live")
def live() -> dict:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def dashboard_redirect() -> RedirectResponse:
    return RedirectResponse("http://127.0.0.1:3000")


@app.get("/health", include_in_schema=False)
def health_alias() -> dict:
    return ready()


@app.get("/health/ready")
def ready() -> dict:
    try:
        get_store().check()
    except (SQLAlchemyError, ValueError) as error:
        raise HTTPException(503, "The local database is not available") from error
    return {"status": "ready", "version": __version__, "database": "ok"}


@app.get("/v1/models")
def models() -> dict:
    store = get_store()
    local_providers = {provider["id"] for provider in list_connections(store) if provider["local"]}
    return {
        "models": [
            {**model.model_dump(), "local": model.provider in local_providers}
            for model in catalog(store)
        ],
        "notice": "Mock fixtures and user-supplied live price/capability snapshots are labeled separately",
    }


class EnabledUpdate(BaseModel):
    enabled: bool


@app.patch("/v1/models/{model_id}")
def update_model(model_id: str, update: EnabledUpdate) -> dict:
    if model_id not in {m.id for m in catalog(get_store())}:
        raise HTTPException(status_code=404, detail="Model not found")
    get_store().set_model_enabled(model_id, update.enabled)
    return {"id": model_id, "enabled": update.enabled}


@app.get("/v1/providers")
def providers() -> dict:
    return {
        "providers": [
            {
                "id": "mock",
                "name": "Deterministic mock provider",
                "health": "available",
                "credential_status": "not_required",
                "synthetic": True,
                "models": [m.id for m in MODELS],
            }
        ]
        + list_connections(get_store())
    }


@app.get("/v1/local-llms/discover")
async def discover_local_models() -> dict:
    return await discover_local_llms()


class ProviderPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["openai", "openrouter", "groq", "nvidia", "anthropic", "gemini"]
    api_key: SecretStr = Field(min_length=1, max_length=4096)


@app.post("/v1/providers/preview")
async def preview_provider(request: ProviderPreview) -> dict:
    """List the models a key can see. Saves nothing and requests no completion."""
    key = clean_api_key(request.api_key.get_secret_value())
    if not key or not key.isascii() or not key.isprintable():
        raise HTTPException(status_code=422, detail="Enter a valid API key")
    return await preview_provider_models(request.kind, key)


@app.post("/v1/providers", status_code=201)
def add_provider(config: ConnectionCreate) -> dict:
    try:
        require_known_costs(config.kind, config.models)
        return create_connection(get_store(), config)
    except ConnectionConfigError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except (ValueError, OSError) as error:
        raise HTTPException(
            status_code=503, detail="Provider credential vault is unavailable"
        ) from error


@app.patch("/v1/providers/{provider_id}")
def edit_provider(provider_id: str, update: ConnectionUpdate) -> dict:
    if provider_id not in {p["id"] for p in list_connections(get_store())}:
        raise HTTPException(status_code=404, detail="Provider connection not found")
    try:
        return update_connection(get_store(), provider_id, update)
    except ConnectionConfigError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=[{"loc": item["loc"], "msg": item["msg"]} for item in error.errors(include_input=False, include_url=False)]) from None
    except ValueError as error:
        raise HTTPException(status_code=503, detail="Provider credential vault is unavailable") from error
    except OSError as error:
        raise HTTPException(
            status_code=503, detail="Provider credential vault is unavailable"
        ) from error


@app.post("/v1/providers/{provider_id}/delete")
def remove_provider(provider_id: str) -> dict:
    try:
        return delete_connection(get_store(), provider_id)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@app.post("/v1/providers/{provider_id}/check")
async def test_provider_metadata(provider_id: str) -> dict:
    if provider_id not in {p["id"] for p in list_connections(get_store())}:
        raise HTTPException(status_code=404, detail="Provider connection not found")
    try:
        return await check_connection(get_store(), provider_id)
    except (ValueError, OSError) as error:
        raise HTTPException(
            status_code=422, detail="Enable provider and verify its vault/endpoint configuration"
        ) from error


@app.get("/v1/policies")
def policies() -> dict:
    ensure_defaults(get_store())
    return {"policies": get_store().list_policies()}


@app.post("/v1/policies", status_code=201)
def save_policy(config: PolicyConfig) -> dict:
    digest = checksum(config)
    return get_store().add_policy(f"policy-{digest[:16]}", config.model_dump(), digest)


@app.post("/v1/profile")
def profile_endpoint(request: ExecuteRequest) -> dict:
    return profile(request.prompt).model_dump()


@app.get("/v1/routing/evidence")
def routing_evidence() -> dict:
    """Expose verified Paper v1.1 empirical receipts and honest general-chat boundary."""
    return v11_routing_evidence()


@app.get("/v1/paper/evidence")
def paper_evidence_endpoint() -> dict:
    """Expose live receipt-verified paper-to-code alignment evidence for OpenFlow v2.5."""
    from computeflow.paper_evidence import paper_evidence_summary

    return paper_evidence_summary()


class TierV2PredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=16000)
    unsolved_policy: Literal["fallback_large", "abstain", "escalate_specialist"] = "abstain"
    specialist_model: str | None = Field(default=None, max_length=128)


@app.post("/v1/routing/tier-v2/predict")
def tier_v2_predict_endpoint(request: TierV2PredictRequest) -> dict:
    """Predict local Ollama worker tier via SHA-256-pinned CalibratedTierRouterV2 r2 with 1-slot ledger reservation."""
    from computeflow.durable_ledger import DurableBudgetLedger

    try:
        router = get_calibrated_tier_router()
    except FileNotFoundError:
        raise HTTPException(
            status_code=503, detail="The calibrated router weights are not installed on this server"
        ) from None
    store = get_store()
    req_id = f"tier-v2-{uuid4().hex[:12]}"
    store.create(req_id, hashlib.sha256(request.prompt.encode("utf-8")).hexdigest())
    ledger = DurableBudgetLedger(
        ComputeBudget(max_total_tokens=16, max_cost_usd=Decimal(0), max_model_calls=1, max_latency_ms=10_000),
        store,
        req_id,
    )
    pred = router.predict(
        request.prompt,
        ledger=ledger,
        action_id=f"{req_id}:clf",
        unsolved_policy=request.unsolved_policy,
        specialist_model=request.specialist_model,
    )
    snap = ledger.snapshot()
    return {
        "request_id": req_id,
        "prediction": asdict(pred),
        "ledger": {
            "model_calls": snap.model_calls,
            "consumed_tokens": snap.consumed_tokens,
            "consumed_micro_usd": snap.consumed_micro_usd,
            "violations": list(snap.violations),
        },
        "scope_note": (
            "Calibrated strictly on local Ollama qwen3.5:{0.8b,2b,4b} (+ optional qwen3.5:9b specialist); "
            "frozen legacy computeflow/tier_router.py remains offline (deployment_ready=False)."
        ),
    }


@app.post("/v1/plan")
def plan_endpoint(request: ExecuteRequest) -> dict:
    policy = validate_request(request)
    task_analysis = (
        analyze(request.prompt)
        if policy.routing_mode in ("task_aware", "compound", "bard_sr")
        else None
    )
    task_profile = task_analysis.to_profile() if task_analysis else profile(request.prompt)
    image_count = count_message_images(request.messages)
    requires_vision = image_count > 0
    requires_tools = bool(request.tools and request.tool_choice != "none")
    pool = tuple(
        m
        for m in catalog(get_store(), request.execution_mode)
        if m.enabled and (request.model_pool is None or m.id in request.model_pool)
    )
    bard_dag = None
    if policy.routing_mode == "bard_sr":
        from computeflow.local_brain import allocate_bard_sr

        bard_dag = allocate_bard_sr(
            request.prompt,
            request.constraints,
            pool,
            policy,
            expected_format=request.expected_format,
            task_family_override=request.task_family,
            quality_floor=min(0.65, policy.quality_target * 0.7),
        )
        selected = (
            bard_dag.assignments[bard_dag.nodes[0].node_id].primary_plan
            if bard_dag.quality_floor_satisfied and bard_dag.nodes
            else None
        )
    else:
        selected = plan(
            task_profile,
            request.constraints,
            pool,
            policy,
            routing_priority=request.routing_priority,
            latency_estimates_ms=get_store().recent_model_latency_stats(),
            output_allowance=request.max_output_tokens,
            requires_tools=requires_tools,
            requires_vision=requires_vision,
            image_count=image_count,
            tools=request.tools,
        )
    has_free_local = any(
        (not m.synthetic) and m.input_micro_usd_per_1k == 0 and m.output_micro_usd_per_1k == 0
        for m in pool
    )
    advice = advise_routing_regime(
        task_profile,
        request.constraints,
        has_subtasks=bool(bard_dag and bard_dag.is_multi_node),
        free_local_anchor=has_free_local,
    )
    return {
        "profile": task_profile.model_dump(),
        "task_analysis": task_analysis.model_dump() if task_analysis else None,
        "subtask_dag": bard_dag.model_dump() if bard_dag else None,
        "plan": selected.model_dump() if selected else None,
        "v11_advice": advice.model_dump(),
        "estimate_only": True,
        "synthetic": request.execution_mode == "mock",
    }


def submit(
    request: ExecuteRequest,
    initial_output_allowance: int | None = None,
    *,
    stream: bool = False,
    on_delta=None,
):
    validate_request(request)
    try:
        return get_service().submit(
            request,
            initial_output_allowance=initial_output_allowance,
            stream=stream,
            on_delta=on_delta,
        )
    except RuntimeError as error:
        raise HTTPException(status_code=429, detail=str(error)) from error


@app.post("/v1/execute", response_model=ExecuteResult)
async def execute_endpoint(request: ExecuteRequest) -> ExecuteResult:
    _, task = submit_with_allowance(reserve_execute_allowance(request), request)
    return await asyncio.shield(task)


def _sse_response_from_completed(response: dict) -> StreamingResponse:
    """Replay a completed chat response deterministically as OpenAI-compatible SSE chunks."""

    async def replay_stream():
        msg = response["choices"][0]["message"]
        finish = response["choices"][0].get("finish_reason")
        content = msg.get("content") or ""
        base = {
            "id": response["id"],
            "object": "chat.completion.chunk",
            "created": response["created"],
            "model": response["model"],
        }
        if content:
            yield f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': content}, 'finish_reason': None}]})}\n\n"
        final_delta: dict = {}
        if msg.get("tool_calls"):
            final_delta["tool_calls"] = stream_tool_calls(msg["tool_calls"])
        final_chunk = {
            **base,
            "choices": [{"index": 0, "delta": final_delta, "finish_reason": finish}],
            "computeflow": response["computeflow"],
        }
        if "usage" in response:
            final_chunk["usage"] = response["usage"]
        yield f"data: {json.dumps(final_chunk)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        replay_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def reserve_chat_allowance(request: ChatCompletionRequest) -> str | None:
    """CF-162: reserve a paid turn's full cap against the month and day allowance first.

    Returns the allowance action ID, or None when the turn cannot cost money or no allowance
    is configured. A denial is a non-retryable 402 that says which horizon blocked the turn.
    """
    options = request.computeflow
    if options.mode != "live" or not options.max_cost_usd:
        return None
    if options.provider_scope in {"local", "zero_price"} and not any(
        model.enabled and (model.input_micro_usd_per_1k or model.output_micro_usd_per_1k)
        for model in scoped_models(options)
    ):
        return None  # a leftover USD cap does not make free models cost money
    return reserve_allowance(
        "chat", options.max_cost_usd, context_preview(request), wrap_up=bool(options.wrap_up)
    )


def reserve_allowance(
    source: str, cap_usd: Decimal, label: str, *, wrap_up: bool = False
) -> str | None:
    """Hold `cap_usd` in the month and day allowance, or answer 402. None: no allowance is set."""
    allowance = get_allowance()
    if allowance.settings() is None:
        return None
    amount = int((cap_usd * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    action_id = f"{source}:{uuid4()}"
    decision = allowance.reserve(action_id, amount, wrap_up=wrap_up, label=label)
    if decision.admitted:
        return action_id
    raise HTTPException(
        status_code=402,
        detail={
            "code": "allowance_denied",
            "denial_kind": decision.kind,
            "blocking_scope": decision.blocking_scope,
            "retryable": "after_reconciliation" if decision.kind == "hold" else False,
            "message": decision.message,
            "allowance": decision.snapshot,
        },
        headers={"x-should-retry": "false"},
    )


def short_label(text: str) -> str:
    return " ".join(text.split())[:60] or "turn"


def context_preview(request: ChatCompletionRequest) -> str:
    last = request.messages[-1].content
    return short_label(last if isinstance(last, str) else "turn")


def reserve_execute_allowance(request: ExecuteRequest) -> str | None:
    """Put a direct request's full cap under the month and day allowance, unless it is free."""
    validate_request(request)
    if request.execution_mode != "live" or not request.constraints.max_cost_usd:
        return None
    if not any(
        is_priced(model)
        for model in catalog(get_store(), "live")
        if model.enabled and (request.model_pool is None or model.id in request.model_pool)
    ):
        return None
    return reserve_allowance(
        "request", request.constraints.max_cost_usd, short_label(request.prompt)
    )


def chat_payload_hash(request: ChatCompletionRequest) -> str:
    """Identify a turn by its content. How the reply is delivered must not block a retry."""
    return hash_json(request.model_copy(update={"stream": False}).model_dump(mode="json"))


def settle_allowance(action_id: str, budget: dict, provider_error: str | None = None) -> None:
    """Close a hold with the finished run's own ledger; unknown usage keeps the full hold."""
    allowance = get_allowance()
    if budget.get("model_calls", 1) == 0:
        allowance.release_unsent(action_id)
    elif budget.get("usage_status") == "known" and budget.get("consumed_micro_usd") is not None:
        allowance.settle(action_id, int(budget["consumed_micro_usd"]))
    else:
        allowance.settle(action_id, None, reason=provider_error)


def submit_with_allowance(
    allowance_action: str | None,
    request: ExecuteRequest,
    *,
    claimed_key: str | None = None,
    **kwargs,
):
    """Submit a turn and settle its allowance reservation when the turn finishes."""
    try:
        request_id, task = submit(request, **kwargs)
    except BaseException:
        if allowance_action is not None:
            get_allowance().release_unsent(allowance_action)
        if claimed_key is not None:
            get_store().release_chat_claim(claimed_key)
        raise
    if allowance_action is not None:

        def settle(done: asyncio.Task) -> None:
            if done.cancelled() or done.exception() is not None:
                get_allowance().settle(allowance_action, None)
                return
            result = done.result()
            settle_allowance(allowance_action, result.budget, getattr(result, "provider_error", None))

        task.add_done_callback(settle)
    return request_id, task


@app.post("/v1/chat/completions")
async def chat_completions_endpoint(
    request: ChatCompletionRequest,
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=128),
):
    key_hash = None
    claim = None
    payload_hash = ""
    if idempotency_key is not None:
        if not idempotency_key.isascii() or not all(33 <= ord(c) <= 126 for c in idempotency_key):
            raise HTTPException(status_code=422, detail="Use a visible ASCII Idempotency-Key")
        key_hash = hashlib.sha256(idempotency_key.encode()).hexdigest()
        payload_hash = chat_payload_hash(request)
        # Lookups happen before current catalog checks so old results survive model disabling.
        # Validation and claim insertion are separated below to avoid consuming invalid requests.
        if get_store().has_chat_key(key_hash):
            _, claim = get_store().claim_chat(key_hash, payload_hash)
            replayed = replay_chat(request, claim, payload_hash)
            return _sse_response_from_completed(replayed) if request.stream else replayed

    execution = chat_execution(request)
    allowance_action = reserve_chat_allowance(request)
    if key_hash is not None:
        claimed, claim = get_store().claim_chat(key_hash, payload_hash)
        if not claimed:
            if allowance_action is not None:
                get_allowance().release_unsent(allowance_action)
            replayed = replay_chat(request, claim, payload_hash)
            return _sse_response_from_completed(replayed) if request.stream else replayed

    if not request.stream:
        request_id, task = submit_with_allowance(
            allowance_action,
            execution,
            claimed_key=key_hash,
            initial_output_allowance=request.max_tokens,
        )
        if key_hash is not None:
            get_store().link_chat(key_hash, request_id)
        result = await asyncio.shield(task)
        created = int(datetime.fromisoformat(get_store().get(request_id)["created_at"]).timestamp())
        response = chat_response(request, result, created)
        if key_hash is not None:
            get_store().finish_chat(key_hash, response)
        return response

    # Reservation-safe SSE token streaming:
    # 1. Pre-dispatch 6D reservation happens inside controller.execute() before HTTP dispatch.
    # 2. Shielded background task guarantees ledger settlement even if client drops mid-stream.
    delta_queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def on_delta(chunk: str) -> None:
        await delta_queue.put(chunk)

    request_id, task = submit_with_allowance(
        allowance_action,
        execution,
        claimed_key=key_hash,
        initial_output_allowance=request.max_tokens,
        stream=True,
        on_delta=on_delta,
    )
    if key_hash is not None:
        get_store().link_chat(key_hash, request_id)
    created = int(datetime.fromisoformat(get_store().get(request_id)["created_at"]).timestamp())

    async def _signal_done(_t: asyncio.Task) -> None:
        await delta_queue.put(None)

    def _on_task_done(done_task: asyncio.Task) -> None:
        asyncio.get_running_loop().create_task(_signal_done(done_task))

    task.add_done_callback(_on_task_done)

    async def token_stream():
        first_chunk = True
        # Client disconnect raises CancelledError here without cancelling the shielded task,
        # ensuring the background worker still settles the 6D ledger cleanly.
        while True:
            piece = await delta_queue.get()
            if piece is None:
                break
            delta_obj = {"role": "assistant", "content": piece} if first_chunk else {"content": piece}
            first_chunk = False
            ev = {
                "id": f"chatcmpl-{request_id}",
                "object": "chat.completion.chunk",
                "created": created,
                "model": request.model,
                "choices": [{"index": 0, "delta": delta_obj, "finish_reason": None}],
            }
            yield f"data: {json.dumps(ev)}\n\n"
        result = await asyncio.shield(task)
        response = chat_response(request, result, created)
        if key_hash is not None:
            get_store().finish_chat(key_hash, response)
        msg = response["choices"][0]["message"]
        final_delta: dict = {}
        if msg.get("tool_calls"):
            final_delta["tool_calls"] = stream_tool_calls(msg["tool_calls"])
        # If a non-streaming fallback step produced an answer without deltas, emit it once.
        if first_chunk and msg.get("content"):
            final_delta["role"] = "assistant"
            final_delta["content"] = msg["content"]
        final_chunk = {
            "id": response["id"],
            "object": "chat.completion.chunk",
            "created": created,
            "model": response["model"],
            "choices": [
                {
                    "index": 0,
                    "delta": final_delta,
                    "finish_reason": response["choices"][0]["finish_reason"],
                }
            ],
            "computeflow": response["computeflow"],
        }
        if "usage" in response:
            final_chunk["usage"] = response["usage"]
        yield f"data: {json.dumps(final_chunk)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        token_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def sees_pictures(model_id: str) -> bool:
    """Refuse a checking model that cannot see. The answer says whether it runs here."""
    store = get_store()
    model = next((m for m in catalog(store, "live") if m.id == model_id and m.enabled), None)
    if model is None or not model.supports_vision:
        raise HTTPException(422, "Choose a connected model that can see pictures")
    return any(p["id"] == model.provider and p["local"] for p in list_connections(store))


async def ask_for_video(
    prompt: str, max_tokens: int, model_id: str, usd_cap: Decimal, pictures: Sequence[Path] = ()
) -> VideoAnswer:
    """One answer from one chosen model, under the same holds and limits as a chat message."""
    store = get_store()
    model = next((m for m in catalog(store, "live") if m.id == model_id and m.enabled), None)
    if model is None:
        raise HTTPException(422, "Choose a connected model")
    local = {provider["id"] for provider in list_connections(store) if provider["local"]}
    paid = bool(model.input_micro_usd_per_1k or model.output_micro_usd_per_1k)
    if model.provider in local:
        scope = "local"
    else:
        scope = "cloud_and_local" if paid else "zero_price"
    if scope == "cloud_and_local" and usd_cap <= 0:
        raise HTTPException(422, "Set a spending limit for this step before using a paid model")
    content: str | list[ContentPart] = prompt
    if pictures:
        content = [ContentPart(type="text", text=prompt)]
        for path in pictures:
            data = base64.b64encode(path.read_bytes()).decode()
            image = ImageUrlSpec(url=f"data:image/jpeg;base64,{data}")
            content.append(ContentPart(type="image_url", image_url=image))
    response = await chat_completions_endpoint(
        ChatCompletionRequest(
            model=model_id,
            messages=[ChatMessage(role="user", content=content)],
            max_tokens=min(max_tokens, model.output_limit, 32_768),
            computeflow=ChatComputeOptions(
                mode="live",
                provider_scope=scope,
                routing_priority="cost",
                max_cost_usd=usd_cap if scope == "cloud_and_local" else Decimal(0),
                max_model_calls=1,
                # The dashboard gives up on an answer after five minutes.
                max_latency_ms=270_000,
            ),
        ),
        None,
    )
    answer = response["choices"][0]["message"]["content"]
    if response["computeflow"]["status"] != "completed" or not answer.strip():
        if response["computeflow"]["status"] == "provider_failed":
            message = "The model could not be reached or gave no usable answer. Check it in Connections."
        elif response["computeflow"]["stop_reason"] == "no_feasible_action":
            raise HTTPException(
                502,
                "This model cannot do this step within its spending limit and text size. "
                "Raise the limit, shorten the text, or choose another model.",
            )
        else:
            reason = str(response["computeflow"]["stop_reason"]).replace("_", " ")
            message = f"The model did not finish its answer ({reason})."
        raise HTTPException(502, f"{message} Then try again, or choose another model.")
    cost = response["computeflow"]["cost_micro_usd"]
    return VideoAnswer(answer, None if cost is None else Decimal(cost) / 1_000_000)


def scoped_models(options: ChatComputeOptions) -> tuple[ModelDescriptor, ...]:
    """Catalog models a turn may use under its provider scope."""
    store = get_store()
    models = catalog(store, options.mode)
    scope = options.provider_scope if options.mode == "live" else None
    if scope in {"local", "cloud_planner"}:
        local_providers = {provider["id"] for provider in list_connections(store) if provider["local"]}
        return tuple(model for model in models if (model.provider in local_providers) == (scope == "local"))
    if scope == "zero_price":
        return tuple(
            model for model in models
            if model.input_micro_usd_per_1k == 0 and model.output_micro_usd_per_1k == 0
        )
    return models


def chat_execution(request: ChatCompletionRequest) -> ExecuteRequest:
    options = request.computeflow
    if options.mode == "live" and options.max_cost_usd is None:
        raise HTTPException(
            status_code=422, detail="Live chat completions require a finite max_cost_usd"
        )
    scope = options.provider_scope if options.mode == "live" else None
    if scope in {"cloud_and_local", "cloud_planner"} and not options.max_cost_usd:
        raise HTTPException(status_code=422, detail="Cloud and local routing requires a positive USD cap")
    models = scoped_models(options)

    preferred_initial_model_id: str | None = None
    if request.model == "computeflow/auto":
        model_pool = [model.id for model in models if model.enabled] if scope else None
    else:
        matched = [model.id for model in models if model.id == request.model and model.enabled]
        if not matched:
            detail = "Selected model is outside this turn's provider scope" if scope else (
                "Unknown model for the selected mode"
            )
            raise HTTPException(status_code=422, detail=detail)
        if options.escalate_on_low_confidence:
            preferred_initial_model_id = request.model
            model_pool = [model.id for model in models if model.enabled]
        else:
            model_pool = matched

    effective_policy = (
        "openflow-v1.1"
        if options.escalate_on_low_confidence and options.policy == "computeflow-v0"
        else options.policy
    )
    effective_max_calls = (
        max(2, options.max_model_calls)
        if options.escalate_on_low_confidence
        else options.max_model_calls
    )

    from computeflow.contracts import context_text
    prompt = context_text(request.messages)
    if len(prompt) > 100_000:
        raise HTTPException(status_code=422, detail="Complete message context exceeds 100000 characters")
    task_profile = profile(prompt)
    image_count = count_message_images(request.messages)
    input_tokens = max(
        (
            reservation_input_tokens(task_profile, model)
            + image_count * model.max_tokens_per_image
            + estimate_tool_schema_tokens(request.tools, synthetic=model.synthetic)
            for model in models
            if model.enabled and (model_pool is None or model.id in model_pool)
        ),
        default=task_profile.context_tokens + image_count * 512,
    )
    requires_tools = bool(request.tools and request.tool_choice != "none")
    execution = ExecuteRequest(
        prompt=prompt,
        messages=request.messages,
        tools=request.tools,
        tool_choice=request.tool_choice,
        constraints=ComputeBudget(
            max_cost_usd=options.max_cost_usd,
            max_latency_ms=options.max_latency_ms,
            # Multi-call Chat and compound step-structured prompts need bounded
            # headroom for prompt instructions plus repeated context.
            max_total_tokens=(input_tokens + request.max_tokens) * effective_max_calls
            + (
                2048 * effective_max_calls
                if effective_max_calls > 1
                else (
                    256
                    if effective_policy.startswith(("compound-", "bard-", "openflow-"))
                    else 0
                )
            ),
            max_model_calls=effective_max_calls,
            max_tool_calls=max(options.max_tool_calls, 1 if requires_tools else 0),
            max_verification_calls=(
                max(2, effective_max_calls)
                if effective_max_calls > 1
                or effective_policy.startswith(("compound-", "bard-", "openflow-"))
                else 0
            ),
            accounting_mode=(
                AccountingMode.BEST_EFFORT if options.mode == "live" else AccountingMode.STRICT
            ),
        ),
        policy=effective_policy,
        routing_priority=options.routing_priority,
        model_pool=model_pool,
        preferred_initial_model_id=preferred_initial_model_id,
        ollama_reasoning_effort=(
            "none" if scope and effective_policy == "computeflow-v0"
            and options.routing_priority == "cost" and effective_max_calls == 1 else None
        ),
        execution_mode=options.mode,
    )
    validate_request(execution)
    return execution


def replay_chat(request: ChatCompletionRequest, claim: dict, payload_hash: str) -> dict:
    if claim["payload_hash"] != payload_hash:
        raise HTTPException(status_code=409, detail={"code": "idempotency_conflict"})
    if claim["response"] is not None:
        return claim["response"]
    record = get_store().get(claim["request_id"]) if claim["request_id"] else None
    if record and record["result"]:
        return chat_response(
            request, ExecuteResult.model_validate(record["result"]),
            int(datetime.fromisoformat(record["created_at"]).timestamp()),
        )
    raise HTTPException(status_code=409, detail={
        "code": "request_in_progress_or_interrupted",
        "request_id": claim["request_id"],
        "message": "Inspect the original request; retry with the same key. No redispatch occurred.",
    }, headers={"Retry-After": "1"})


def chat_response(request: ChatCompletionRequest, result: ExecuteResult, created: int) -> dict:
    selected = result.final_plan or result.initial_plan
    advice = advise_routing_regime(
        result.profile,
        ComputeBudget(
            max_cost_usd=request.computeflow.max_cost_usd,
            max_latency_ms=request.computeflow.max_latency_ms,
            max_model_calls=request.computeflow.max_model_calls,
        ),
    )
    assistant_message: dict = {"role": "assistant", "content": result.answer or ""}
    finish_reason = "stop" if result.status == "completed" else None
    if result.tool_calls:
        assistant_message["tool_calls"] = [tc.model_dump() for tc in result.tool_calls]
        finish_reason = "tool_calls"
    response = {
        "id": f"chatcmpl-{result.request_id}",
        "object": "chat.completion",
        "created": created,
        "model": selected.model_id if selected else request.model,
        "choices": [
            {
                "index": 0,
                "message": assistant_message,
                "finish_reason": finish_reason,
            }
        ],
        "computeflow": {
            "request_id": result.request_id,
            "status": result.status,
            "stop_reason": result.stop_reason,
            "synthetic": result.synthetic,
            "cost_micro_usd": result.cost_micro_usd,
            "cost_basis": result.cost_basis,
            "usage_status": result.budget.get("usage_status", "unknown"),
            "routing_priority": request.computeflow.routing_priority,
            "selection_basis": selected.selection_basis if selected else None,
            "elapsed_ms": result.elapsed_ms,
            "trace_url": f"/v1/traces/{result.request_id}",
            "v11_regime": advice.model_dump(),
            "routing_evidence": (
                f"v1.1_{advice.regime}"
                if advice.externally_validated
                else "heuristic_or_user_assigned_tier; general_chat_quality_not_validated"
            ),
        },
    }
    if result.usage is not None and result.usage.known:
        response["usage"] = {
            "prompt_tokens": result.usage.input_tokens,
            "completion_tokens": result.usage.output_tokens,
            "total_tokens": result.usage.input_tokens + result.usage.output_tokens,
        }
    return response


@app.post("/v1/requests", status_code=202)
async def create_request_endpoint(request: ExecuteRequest) -> dict:
    request_id, _ = submit_with_allowance(reserve_execute_allowance(request), request)
    return {"request_id": request_id, "trace_id": request_id, "status": "queued"}


@app.get("/v1/requests")
def requests_endpoint(
    limit: int = Query(default=100, ge=1, le=1000), status: str | None = None
) -> dict:
    return {"requests": get_store().list_requests(limit, status)}


@app.get("/v1/requests/{request_id}")
def request_endpoint(request_id: str) -> dict:
    record = get_store().get(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Request not found")
    return record


@app.post("/v1/requests/{request_id}/cancel")
async def cancel_endpoint(request_id: str) -> dict:
    record = request_endpoint(request_id)
    cancelled = get_service().cancel(request_id)
    return {
        "request_id": request_id,
        "cancel_requested": cancelled,
        "status": record["status"],
        "remote_cancellation_confirmed": False,
    }


@app.get("/v1/requests/{request_id}/events")
async def events_endpoint(
    request_id: str,
    after: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    request_endpoint(request_id)
    try:
        cursor = max(after, int(last_event_id or 0))
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Invalid Last-Event-ID") from error

    async def stream():
        nonlocal cursor
        while True:
            for event in get_store().events(request_id, cursor):
                cursor = event["sequence"]
                yield f"id: {cursor}\nevent: trace\ndata: {json.dumps(event)}\n\n"
            record = get_store().get(request_id)
            if record["status"] not in ("queued", "planning", "executing"):
                yield "event: complete\ndata: {}\n\n"
                break
            yield ": heartbeat\n\n"
            await asyncio.sleep(0.3)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/v1/traces/{trace_id}")
def trace_endpoint(trace_id: str) -> dict:
    request_endpoint(trace_id)
    return {"trace_id": trace_id, "events": get_store().events(trace_id)}


@app.get("/v1/overview")
def overview() -> dict:
    records = get_store().list_requests(1000)
    results = [record["result"] for record in records if record["result"]]
    latencies = sorted(result.get("elapsed_ms", 0) for result in results)
    known_costs = [r["cost_micro_usd"] for r in results if r.get("cost_micro_usd") is not None]
    live_usage = {"provider_reported": 0, "price_estimated": 0, "unresolved": 0}
    live_cost = {"provider_reported": 0, "price_estimated": 0}
    for result in results:
        budget = result.get("budget", {})
        if result.get("synthetic", True) or not budget.get("model_calls"):
            continue
        cost = result.get("cost_micro_usd")
        basis = result.get("cost_basis")
        if cost is None or budget.get("usage_status") != "known" or basis not in {
            "provider_reported",
            "user_price_estimate",
            # Workflow and agent runs: known usage at the configured (free) prices.
            "owner_attested_free_quota_invoice_not_verified",
            "local_zero_or_user_unverified",
        }:
            live_usage["unresolved"] += 1
            continue
        bucket = "provider_reported" if basis == "provider_reported" else "price_estimated"
        live_usage[bucket] += 1
        live_cost[bucket] += cost
    return {
        "request_count": len(records),
        "scope": "latest_1000_requests",
        "synthetic": all(result.get("synthetic", True) for result in results),
        "completed": sum(r["status"] == "completed" for r in records),
        "known_cost_micro_usd": sum(known_costs),
        "live_usage": {"request_count": live_usage, "cost_micro_usd": live_cost},
        "unknown_usage_count": sum(r.get("cost_micro_usd") is None for r in results),
        "total_tokens_known": sum(
            r["usage"]["input_tokens"] + r["usage"]["output_tokens"] for r in results if r.get("usage")
        ),
        "p95_latency_ms": latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
        if latencies
        else None,
        "replanned_requests": sum(len(r.get("plans", [])) > 1 for r in results),
        "violation_count": sum(len(r.get("violations", [])) for r in results),
        "quality": None,
        "quality_notice": "No independent external evaluation yet",
    }


@app.post("/v1/benchmarks/validate")
def validate_experiment(config: ExperimentConfig) -> dict:
    try:
        return validate_config(config, get_store())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/v1/benchmarks/run", status_code=202)
async def run_experiment(config: ExperimentConfig) -> dict:
    ensure_defaults(get_store())
    try:
        experiment_id = get_experiments().create(config)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"id": experiment_id, "status": "queued", "synthetic": True}


@app.get("/v1/experiments")
def list_experiments() -> dict:
    return {"experiments": get_store().list_experiments()}


@app.get("/v1/experiments/{experiment_id}")
def get_experiment(experiment_id: str) -> dict:
    record = get_store().experiment(experiment_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return record


@app.post("/v1/experiments/{experiment_id}/cancel")
async def cancel_experiment(experiment_id: str) -> dict:
    get_experiment(experiment_id)
    get_experiments().cancel(experiment_id)
    return {"id": experiment_id, "cancel_requested": True}


@app.post("/v1/experiments/{experiment_id}/resume")
async def resume_experiment(experiment_id: str) -> dict:
    get_experiment(experiment_id)
    try:
        get_experiments().resume(experiment_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"id": experiment_id, "resume_requested": True}


@app.get("/v1/experiments/{experiment_id}/export")
def export_experiment(experiment_id: str) -> dict:
    record = get_experiment(experiment_id)
    traces = {
        item["request_id"]: get_store().events(item["request_id"]) for item in record["items"]
    }
    bundle = {"experiment": record, "traces": traces}
    return {
        **bundle,
        "bundle_sha256": hash_json(bundle),
        "checksum_algorithm": "sha256_sorted_json",
        "privacy_notice": "Outputs can contain prompt fragments. Review before sharing.",
    }


@app.post("/v1/research/paired-gain/demo")
def paired_gain_demo(config: GainDemoRequest) -> dict:
    """Bounded synthetic fixtures only; shares the API authentication/origin guards."""
    return run_gain_demo(config)


@app.post("/v1/conversations", status_code=201)
def create_conversation(kind: conversations.ConversationKind = "chat") -> dict:
    return conversations.create(get_store(), kind)


@app.get("/v1/conversations")
def list_conversations(kind: conversations.ConversationKind = "chat") -> dict:
    return {"conversations": conversations.listing(get_store(), kind)}


@app.get("/v1/conversations/{conversation_id}")
def read_conversation(conversation_id: str) -> dict:
    return conversations.public_view(conversations.get(get_store(), conversation_id))


@contextmanager
def discard_if_refused(conversation_id: str, turn_id: str):
    """A turn refused before dispatch must not stay pending and lock its conversation."""
    try:
        yield
    except HTTPException:
        conversations.discard_undispatched(get_store(), conversation_id, turn_id)
        raise


async def _send_turn(conversation_id: str, request: conversations.TurnInput) -> dict:
    body = conversations.prepare(get_store(), conversation_id, request, validate=chat_execution)
    with discard_if_refused(conversation_id, request.turn_id):
        await chat_completions_endpoint(
            body, conversations.key_for(conversation_id, request.turn_id)
        )
    return conversations.get(get_store(), conversation_id)


@app.post("/v1/conversations/{conversation_id}/turns")
async def send_turn(conversation_id: str, request: conversations.TurnInput) -> dict:
    return conversations.public_view(await _send_turn(conversation_id, request))


@app.post("/v1/conversations/{conversation_id}/turns/stream")
async def send_turn_stream(
    conversation_id: str, request: conversations.TurnInput
) -> StreamingResponse:
    body = conversations.prepare(get_store(), conversation_id, request, validate=chat_execution)
    stream_body = body.model_copy(update={"stream": True})
    idem_key = conversations.key_for(conversation_id, request.turn_id)
    key_hash = hashlib.sha256(idem_key.encode()).hexdigest()
    payload_hash = chat_payload_hash(stream_body)

    if get_store().has_chat_key(key_hash):
        _, claim = get_store().claim_chat(key_hash, payload_hash)
        replay_chat(stream_body, claim, payload_hash)

        async def replay_turn_stream():
            conv = read_conversation(conversation_id)
            yield f"event: done\ndata: {json.dumps(conv)}\n\n"

        return StreamingResponse(
            replay_turn_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    with discard_if_refused(conversation_id, request.turn_id):
        execution = chat_execution(stream_body)
        allowance_action = reserve_chat_allowance(stream_body)
    claimed, claim = get_store().claim_chat(key_hash, payload_hash)
    if not claimed:
        if allowance_action is not None:
            get_allowance().release_unsent(allowance_action)
        replay_chat(stream_body, claim, payload_hash)

        async def replay_claimed_stream():
            conv = read_conversation(conversation_id)
            yield f"event: done\ndata: {json.dumps(conv)}\n\n"

        return StreamingResponse(
            replay_claimed_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    delta_queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def on_delta(chunk: str) -> None:
        await delta_queue.put(chunk)

    with discard_if_refused(conversation_id, request.turn_id):
        request_id, task = submit_with_allowance(
            allowance_action,
            execution,
            claimed_key=key_hash,
            initial_output_allowance=stream_body.max_tokens,
            stream=True,
            on_delta=on_delta,
        )
    get_store().link_chat(key_hash, request_id)
    created = int(datetime.fromisoformat(get_store().get(request_id)["created_at"]).timestamp())

    async def _signal_turn_done(_t: asyncio.Task) -> None:
        await delta_queue.put(None)

    def _on_turn_done(done_task: asyncio.Task) -> None:
        asyncio.get_running_loop().create_task(_signal_turn_done(done_task))

    task.add_done_callback(_on_turn_done)

    async def turn_event_stream():
        yield f"event: started\ndata: {json.dumps({'request_id': request_id, 'turn_id': request.turn_id})}\n\n"
        while True:
            piece = await delta_queue.get()
            if piece is None:
                break
            yield f"event: delta\ndata: {json.dumps({'content': piece})}\n\n"
        result = await asyncio.shield(task)
        response = chat_response(stream_body, result, created)
        get_store().finish_chat(key_hash, response)
        conv = read_conversation(conversation_id)
        yield f"event: done\ndata: {json.dumps(conv)}\n\n"

    return StreamingResponse(
        turn_event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/v1/conversations/{conversation_id}/delete")
def delete_conversation(conversation_id: str) -> dict:
    return conversations.delete(get_store(), conversation_id)


class DeleteSavedData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["delete all saved content"]


@app.post("/v1/saved-data/delete")
def delete_saved_data(_request: DeleteSavedData) -> dict:
    try:
        if get_videos().busy:
            raise saved_data.WorkInProgress("Wait for the video to finish, or stop it, then try again")
        result = saved_data.delete_all(get_store(), get_workflows())
        return {**result, "videos": get_videos().delete_all()}
    except (saved_data.WorkInProgress, VideoBusy) as error:
        raise HTTPException(409, str(error)) from error


class TaskRunInput(TaskFiles):
    turn_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,72}$")
    revision: int = Field(ge=0)
    content: str = Field(min_length=1, max_length=6000)
    route: Literal["local", "zero_price", "cloud_and_local", "plan_local", "demo"] = "local"
    usd_cap: Decimal = Decimal(0)
    adaptive: bool = False
    resume_plan_id: str | None = Field(default=None, max_length=80)
    allow_cloud_files: bool = False


class TaskEditApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval: str = Field(pattern=r"^[a-f0-9]{64}$")


def _task_thread(task_id: str) -> dict:
    if not task_id.startswith("task-"):
        raise HTTPException(404, "Task thread not found")
    return conversations.get(get_store(), task_id)


def _task_turn(task: dict, turn_id: str) -> dict:
    match = next((turn for turn in task["turns"] if turn["id"] == turn_id), None)
    if match is None:
        raise HTTPException(404, "Task turn not found")
    return match


def _task_edit_result(task_id: str, turn_id: str, approval: str | None = None) -> dict:
    turn = _task_turn(_task_thread(task_id), turn_id)
    metadata = turn.get("task", {})
    edit = metadata.get("edit")
    result = turn.get("result")
    if edit and metadata.get("applied_at"):
        if approval is not None and secrets.compare_digest(approval, metadata["applied_approval"]):
            resp: dict = {"path": metadata.get("applied_path") or edit["path"], "applied": True}
            if "applied_paths" in metadata:
                resp["paths"] = metadata["applied_paths"]
            return resp
        raise HTTPException(409, "This edit has already been applied")
    if not edit:
        raise HTTPException(404, "This turn has no proposed file edit")
    if (
        not result or result.get("synthetic") or result["status"] != "completed"
        or not result.get("answer") or result.get("violations")
        or result.get("budget", {}).get("usage_status") != "known"
    ):
        raise HTTPException(409, "There is no completed file edit with known usage to review")
    try:
        changed = task_edit(edit, result["answer"], approval)
    except StaleFile as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except OSError as error:
        raise HTTPException(409, "Cannot access the workspace file") from error
    if approval is not None:
        conversations.record_task_edit(
            get_store(),
            task_id,
            turn_id,
            approval,
            applied_path=changed.get("path"),
            applied_paths=changed.get("paths"),
        )
    return changed


@app.get("/v1/tasks/{task_id}/turns/{turn_id}/edit")
def preview_task_edit(task_id: str, turn_id: str) -> dict:
    return _task_edit_result(task_id, turn_id)


@app.post("/v1/tasks/{task_id}/turns/{turn_id}/edit")
def apply_task_edit(task_id: str, turn_id: str, request: TaskEditApproval) -> dict:
    return _task_edit_result(task_id, turn_id, request.approval)


@app.post("/v1/tasks/{task_id}/run")
async def run_saved_task(task_id: str, request: TaskRunInput) -> dict:
    current = _task_thread(task_id)
    if not request.usd_cap.is_finite() or request.usd_cap < 0:
        raise HTTPException(422, "Set a finite, nonnegative USD limit")
    if request.route in {"cloud_and_local", "plan_local"} and request.usd_cap <= 0:
        raise HTTPException(422, "Set a positive USD limit before using paid routing")
    if request.resume_plan_id is not None and request.route != "local":
        raise HTTPException(422, "A saved cloud plan can only be used by local implementation")
    try:
        selected_targets = request.selected_edit_targets()
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if request.route == "demo" and (request.paths or selected_targets):
        raise HTTPException(422, "Select a connected model to work with files")

    work_revision = request.revision
    plan_turn_id = request.resume_plan_id
    if request.route == "plan_local":
        plan_turn_id = f"{request.turn_id}-plan"
        saved_plan = next((t for t in current["turns"] if t["id"] == plan_turn_id), None)
        if saved_plan is None:
            # Validate inputs before requesting a paid plan. Never send this file context to it.
            try:
                _, images, _ = workspace_context(request, request.content)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            except OSError as error:
                raise HTTPException(422, "Cannot open the selected workspace file") from error
            local_providers = {p["id"] for p in list_connections(get_store()) if p["local"]}
            candidates = [m for m in catalog(get_store(), "live") if m.enabled]
            if not any(m.provider in local_providers and (not images or m.supports_vision)
                       for m in candidates):
                raise HTTPException(422, "Connect an eligible local model before buying a plan")
            if not any(m.provider not in local_providers for m in candidates):
                raise HTTPException(422, "Connect a cloud model to request a plan")
        planned = await _send_turn(task_id, conversations.TurnInput(
            turn_id=plan_turn_id,
            revision=request.revision,
            content=request.content,
            max_tokens=240,
            computeflow=ChatComputeOptions(
                mode="live", provider_scope="cloud_planner", max_cost_usd=request.usd_cap,
                routing_priority="balanced", max_model_calls=1, max_latency_ms=120_000,
            ),
            task=conversations.TaskTurnContext(
                phase="planning",
                resume_files=TaskFiles(
                    paths=request.paths,
                    edit_target=request.edit_target,
                    edit_targets=request.edit_targets,
                ),
            ),
        ))
        result = _task_turn(planned, plan_turn_id)["result"]
        if (
            not result or result["status"] != "completed" or not result.get("answer")
            or result.get("violations") or result.get("budget", {}).get("usage_status") != "known"
        ):
            return conversations.public_view(planned)
        work_revision += 1

    scope = "local" if request.route in {"local", "plan_local"} else request.route
    adaptive = request.adaptive and not request.paths and not selected_targets
    mode = "mock" if request.route == "demo" else "live"
    cap = request.usd_cap if scope == "cloud_and_local" else Decimal(0)
    finished = await _send_turn(task_id, conversations.TurnInput(
        turn_id=request.turn_id,
        revision=work_revision,
        content=request.content,
        max_tokens=1500 if len(selected_targets) > 1 else (1100 if selected_targets else 768),
        computeflow=ChatComputeOptions(
            mode=mode,
            provider_scope=None if mode == "mock" else scope,
            max_cost_usd=cap,
            policy="openflow-v1.1" if adaptive else "computeflow-v0",
            routing_priority="cost",
            max_model_calls=2 if adaptive else 1,
            max_latency_ms=120_000,
        ),
        task=conversations.TaskTurnContext(
            paths=request.paths,
            edit_target=request.edit_target,
            edit_targets=request.edit_targets,
            plan_turn_id=plan_turn_id,
            allow_cloud_files=request.allow_cloud_files,
        ),
    ))
    return conversations.public_view(finished)


@app.get("/v1/workflows/models")
def workflow_models():
    models, attestation = free_pool(get_store())
    local = {provider["id"] for provider in list_connections(get_store()) if provider["local"]}
    return {"models": [{**m.model_dump(), "local": m.provider in local} for m in models], "free_quota_attested": bool(attestation),
            "max_paid_usd": "0", "routing": "planner-tier heuristic, not trained routing",
            "invoice_verified": False}


@app.post("/v1/workflows")
async def start_workflow(request: WorkflowRequest):
    try:
        return get_workflows().start(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/v1/workflows/unresolved")
def unresolved_workflow_runs() -> dict:
    """Earlier runs whose usage is unknown and that hold back a new run."""
    return {"runs": get_workflows().unresolved()}


@app.post("/v1/workflows/{request_id}/reconcile")
def reconcile_workflow(request_id: str) -> dict:
    """Count each unknown call of a stopped run at its full reservation."""
    try:
        settled = get_workflows().settle_at_reservation(request_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"request_id": request_id, "settled_calls": settled, "runs": get_workflows().unresolved()}


@app.get("/v1/workflows/{request_id}")
def inspect_workflow(request_id: str):
    result = get_workflows().get(request_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return result


class CompanionProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=8000)
    attached_files: list[str] = Field(default_factory=list, max_length=6)


@app.get("/v1/companion/status")
async def companion_status():
    local = await discover_local_llms()
    return {
        "workspace_root": workspace_root().name,
        "models": companion_models(get_store()),
        "local_llms": local,
    }


@app.get("/v1/companion/files")
def companion_files(dir: str = Query(default=".", max_length=240)):
    try:
        return list_workspace_directory(dir)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/v1/companion/file")
def companion_file(path: str = Query(min_length=1, max_length=240)):
    try:
        return preview_workspace_file(path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/v1/companion/propose")
def companion_propose(body: CompanionProposeRequest):
    return {
        "proposed_actions": [a.model_dump() for a in propose_pc_actions(body.prompt, body.attached_files)],
        "models": companion_models(get_store()),
    }


@app.post("/v1/companion/run")
async def companion_run(body: CompanionRunRequest):
    allowance_action = None
    if body.execution_mode == "live" and any(
        is_priced(model) for _, _, model in select_live_pool(get_store(), body.max_cost_usd)
    ):
        allowance_action = reserve_allowance(
            "companion", body.max_cost_usd, short_label(body.prompt)
        )
    try:
        result = await run_companion(get_store(), body)
    except BaseException as exc:
        if allowance_action is not None:
            get_allowance().settle(allowance_action, None)
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=422, detail=str(exc)) from None
        raise
    if allowance_action is not None:
        settle_allowance(allowance_action, result["budget"] or {"model_calls": 0})
    return result


@app.post("/v1/workflows/{request_id}/cancel")
def cancel_workflow(request_id: str):
    return {"stop_requested": get_workflows().cancel(request_id)}


@app.post("/v1/workflow-proxy/chat/completions")
async def workflow_proxy_chat_completions(request: Request):
    """Drop-in OpenAI-compatible 6D workflow budget proxy (buffered JSON and real SSE)."""
    try:
        body = await request.json()
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid JSON request body") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")
    if body.get("stream") is True:
        status_code, payload, resp_headers, stream_iter = (
            await get_workflow_proxy().handle_chat_completions_stream(body, dict(request.headers))
        )
        if stream_iter is not None:
            return StreamingResponse(
                stream_iter,
                status_code=status_code,
                media_type="text/event-stream",
                headers=resp_headers,
            )
        return JSONResponse(status_code=status_code, content=payload, headers=resp_headers)
    status_code, payload, resp_headers = await get_workflow_proxy().handle_chat_completions(
        body, dict(request.headers)
    )
    return JSONResponse(status_code=status_code, content=payload, headers=resp_headers)


@app.get("/v1/workflow-proxy/workflows/{workflow_id}")
def inspect_workflow_proxy_state(workflow_id: str):
    info = get_workflow_proxy().inspect_workflow(workflow_id)
    if info is None:
        raise HTTPException(status_code=404, detail="Workflow proxy ledger not found")
    return info


class LateUsageReconciliation(BaseModel):
    """Trusted late usage for an unknown-usage hold, or an operator release at the reservation."""

    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=160)
    input_tokens: int | None = Field(default=None, ge=0, le=2_147_483_647)
    output_tokens: int | None = Field(default=None, ge=0, le=2_147_483_647)
    reported_cost_usd: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    source: Literal["provider_usage_api", "provider_invoice", "operator_attested"] = (
        "provider_usage_api"
    )
    settle_at_reservation: bool = False
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def usage_or_release(self):
        has_usage = self.input_tokens is not None and self.output_tokens is not None
        if self.settle_at_reservation == has_usage:
            raise ValueError(
                "Give input_tokens and output_tokens, or settle_at_reservation=true, not both"
            )
        if self.settle_at_reservation and self.source != "operator_attested":
            raise ValueError("Settling at the reservation is an operator_attested release")
        return self


@app.post("/v1/workflow-proxy/workflows/{workflow_id}/reconcile")
def reconcile_workflow_proxy_hold(workflow_id: str, request: LateUsageReconciliation):
    """Close an unknown-usage hold so a paused workflow can continue (recorded in the event log)."""
    usage = None
    if not request.settle_at_reservation:
        usage = Usage(
            input_tokens=request.input_tokens or 0,
            output_tokens=request.output_tokens or 0,
            reported_cost_micro_usd=(
                int((request.reported_cost_usd * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
                if request.reported_cost_usd is not None
                else None
            ),
        )
    try:
        return get_workflow_proxy().reconcile_late_usage(
            workflow_id,
            request.action_id,
            usage,
            source=request.source,
            settle_at_reservation=request.settle_at_reservation,
            note=request.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class AllowanceSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_cap_usd: Decimal = Field(ge=0, le=2000)
    pacing: float = Field(default=3.0, ge=1, le=31)
    wrap_up_fraction: float = Field(default=0.1, ge=0, le=0.5)


@app.get("/v1/allowance")
def read_allowance() -> dict:
    """Quiet meter: month and day caps, known spend, held-for-unknown usage, and what remains."""
    allowance = get_allowance()
    return {**allowance.snapshot(), "uncertain_turns": allowance.uncertain_actions()}


@app.put("/v1/allowance")
def configure_allowance(request: AllowanceSettingsInput) -> dict:
    allowance = get_allowance()
    allowance.configure(
        monthly_cap_micro_usd=int(
            (request.monthly_cap_usd * 1_000_000).to_integral_value(rounding=ROUND_CEILING)
        ),
        pacing=request.pacing,
        wrap_up_fraction=request.wrap_up_fraction,
    )
    return read_allowance()


class AllowanceSettleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=80)
    cost_usd: Decimal | None = Field(default=None, ge=0, le=2000)
    settle_at_reservation: bool = False

    @model_validator(mode="after")
    def one_basis(self):
        if (self.cost_usd is None) != self.settle_at_reservation:
            raise ValueError("Give cost_usd or settle_at_reservation=true, not both")
        return self


@app.post("/v1/allowance/reconcile")
def reconcile_allowance(request: AllowanceSettleInput) -> dict:
    """Close an unknown-cost hold with the provider's cost, or count the full reservation."""
    allowance = get_allowance()
    held = {a["action_id"]: a for a in allowance.uncertain_actions()}
    if request.action_id not in held:
        raise HTTPException(status_code=409, detail="That turn is not waiting on unknown usage")
    cost = (
        held[request.action_id]["held_micro_usd"]
        if request.settle_at_reservation
        else int((request.cost_usd * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    )
    try:
        allowance.reconcile(request.action_id, cost)
    except ValueError:  # a second click arrived first
        raise HTTPException(
            status_code=409, detail="That turn is not waiting on unknown usage"
        ) from None
    return read_allowance()


class AllowanceTightenInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=80)
    bounded_cost_usd: Decimal = Field(ge=0, le=2000)


@app.post("/v1/allowance/tighten")
def tighten_allowance_hold(request: AllowanceTightenInput) -> dict:
    """Stage-2 EOHT: ratchet an uncertain hold down to a certified post-execution upper bound."""
    allowance = get_allowance()
    bounded_micro = int(
        (request.bounded_cost_usd * 1_000_000).to_integral_value(rounding=ROUND_CEILING)
    )
    try:
        allowance.tighten_uncertain_hold(request.action_id, bounded_micro)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return read_allowance()


app.include_router(build_video_router(get_videos, ask_for_video, sees_pictures))

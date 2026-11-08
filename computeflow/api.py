"""Local research API with persisted request inspection and live trace events."""

import asyncio
import hashlib
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from functools import lru_cache

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from computeflow import conversations
from computeflow.connections import (
    ConnectionCreate,
    ConnectionUpdate,
    create_connection,
    list_connections,
    update_connection,
)
from computeflow.contracts import (
    AccountingMode,
    ChatCompletionRequest,
    ComputeBudget,
    ExecuteRequest,
    ExecuteResult,
    ExperimentConfig,
    PolicyConfig,
)
from computeflow.experiments import ExperimentService, hash_json, validate_config
from computeflow.live_provider import check_connection
from computeflow.planner import plan, profile, reservation_input_tokens
from computeflow.policies import checksum, ensure_defaults
from computeflow.registry import MODELS, catalog
from computeflow.research.gain_demo import GainDemoRequest, run_gain_demo
from computeflow.service import RequestService
from computeflow.storage import Store
from computeflow.task_router import analyze


@lru_cache
def get_store() -> Store:
    return Store()


@lru_cache
def get_service() -> RequestService:
    return RequestService(get_store())


@lru_cache
def get_experiments() -> ExperimentService:
    return ExperimentService(get_store(), get_service())


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = get_store()
    store.recover_interrupted()
    ensure_defaults(store)
    yield
    await get_experiments().shutdown()
    await get_service().shutdown()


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
    if key and not secrets.compare_digest(authorization or "", f"Bearer {key}"):
        raise HTTPException(status_code=401, detail="Invalid API credential")


app = FastAPI(
    title="ComputeFlow", version="0.2.0", lifespan=lifespan, dependencies=[Depends(require_auth)]
)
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
    return PolicyConfig.model_validate(stored["config"])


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
    get_store()
    return {"status": "ready", "provider": "mock", "version": "0.2.0", "synthetic": True}


@app.get("/v1/models")
def models() -> dict:
    return {
        "models": [model.model_dump() for model in catalog(get_store())],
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


@app.post("/v1/providers", status_code=201)
def add_provider(config: ConnectionCreate) -> dict:
    try:
        return create_connection(get_store(), config)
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
    except (ValueError, OSError) as error:
        raise HTTPException(
            status_code=503, detail="Provider credential vault is unavailable"
        ) from error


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


@app.post("/v1/plan")
def plan_endpoint(request: ExecuteRequest) -> dict:
    policy = validate_request(request)
    task_analysis = (
        analyze(request.prompt)
        if policy.routing_mode in ("task_aware", "compound", "bard_sr")
        else None
    )
    task_profile = task_analysis.to_profile() if task_analysis else profile(request.prompt)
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
        )
    return {
        "profile": task_profile.model_dump(),
        "task_analysis": task_analysis.model_dump() if task_analysis else None,
        "subtask_dag": bard_dag.model_dump() if bard_dag else None,
        "plan": selected.model_dump() if selected else None,
        "estimate_only": True,
        "synthetic": request.execution_mode == "mock",
    }


def submit(request: ExecuteRequest, initial_output_allowance: int | None = None):
    validate_request(request)
    try:
        return get_service().submit(request, initial_output_allowance=initial_output_allowance)
    except RuntimeError as error:
        raise HTTPException(status_code=429, detail=str(error)) from error


@app.post("/v1/execute", response_model=ExecuteResult)
async def execute_endpoint(request: ExecuteRequest) -> ExecuteResult:
    _, task = submit(request)
    return await asyncio.shield(task)


@app.post("/v1/chat/completions")
async def chat_completions_endpoint(
    request: ChatCompletionRequest,
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=128),
) -> dict:
    key_hash = None
    claim = None
    if idempotency_key is not None:
        if not idempotency_key.isascii() or not all(33 <= ord(c) <= 126 for c in idempotency_key):
            raise HTTPException(status_code=422, detail="Use a visible ASCII Idempotency-Key")
        key_hash = hashlib.sha256(idempotency_key.encode()).hexdigest()
        payload_hash = hash_json(request.model_dump(mode="json"))
        # Lookups happen before current catalog checks so old results survive model disabling.
        # Validation and claim insertion are separated below to avoid consuming invalid requests.
        if get_store().has_chat_key(key_hash):
            _, claim = get_store().claim_chat(key_hash, payload_hash)
            return replay_chat(request, claim, payload_hash)

    execution = chat_execution(request)
    if key_hash is not None:
        claimed, claim = get_store().claim_chat(key_hash, payload_hash)
        if not claimed:
            return replay_chat(request, claim, payload_hash)
    request_id, task = submit(execution, initial_output_allowance=request.max_tokens)
    if key_hash is not None:
        get_store().link_chat(key_hash, request_id)
    result = await asyncio.shield(task)
    created = int(datetime.fromisoformat(get_store().get(request_id)["created_at"]).timestamp())
    response = chat_response(request, result, created)
    if key_hash is not None:
        get_store().finish_chat(key_hash, response)
    return response


def chat_execution(request: ChatCompletionRequest) -> ExecuteRequest:
    if request.stream:
        raise HTTPException(
            status_code=422,
            detail="Streaming token responses are not supported; set stream=false",
        )
    options = request.computeflow
    if options.mode == "live" and options.max_cost_usd is None:
        raise HTTPException(
            status_code=422, detail="Live chat completions require a finite max_cost_usd"
        )
    models = catalog(get_store(), options.mode)
    if request.model == "computeflow/auto":
        model_pool = None
    else:
        model_pool = [model.id for model in models if model.id == request.model]
        if not model_pool:
            raise HTTPException(status_code=422, detail="Unknown model for the selected mode")

    from computeflow.contracts import context_text
    prompt = context_text(request.messages)
    if len(prompt) > 100_000:
        raise HTTPException(status_code=422, detail="Complete message context exceeds 100000 characters")
    task_profile = profile(prompt)
    input_tokens = max(
        (reservation_input_tokens(task_profile, model) for model in models
         if model.enabled and (model_pool is None or model.id in model_pool)),
        default=task_profile.context_tokens,
    )
    execution = ExecuteRequest(
        prompt=prompt,
        messages=request.messages,
        constraints=ComputeBudget(
            max_cost_usd=options.max_cost_usd,
            max_latency_ms=options.max_latency_ms,
            max_total_tokens=input_tokens + request.max_tokens,
            max_model_calls=options.max_model_calls,
            accounting_mode=(
                AccountingMode.BEST_EFFORT if options.mode == "live" else AccountingMode.STRICT
            ),
        ),
        policy=options.policy,
        routing_priority=options.routing_priority,
        model_pool=model_pool,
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
    response = {
        "id": f"chatcmpl-{result.request_id}",
        "object": "chat.completion",
        "created": created,
        "model": selected.model_id if selected else request.model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": result.answer or ""},
                "finish_reason": "stop" if result.status == "completed" else None,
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
            "routing_evidence": "heuristic_or_user_assigned_tier; general_chat_quality_not_validated",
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
    request_id, _ = submit(request)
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
    known_costs = [r["cost_micro_usd"] for r in results if r["cost_micro_usd"] is not None]
    return {
        "request_count": len(records),
        "scope": "latest_1000_requests",
        "synthetic": all(result.get("synthetic", True) for result in results),
        "completed": sum(r["status"] == "completed" for r in records),
        "known_cost_micro_usd": sum(known_costs),
        "unknown_usage_count": sum(r["cost_micro_usd"] is None for r in results),
        "total_tokens_known": sum(
            r["usage"]["input_tokens"] + r["usage"]["output_tokens"] for r in results if r["usage"]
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
def create_conversation() -> dict:
    return conversations.create(get_store())


@app.get("/v1/conversations")
def list_conversations() -> dict:
    return {"conversations": conversations.listing(get_store())}


@app.get("/v1/conversations/{conversation_id}")
def read_conversation(conversation_id: str) -> dict:
    return conversations.get(get_store(), conversation_id)


@app.post("/v1/conversations/{conversation_id}/turns")
async def send_turn(conversation_id: str, request: conversations.TurnInput) -> dict:
    body = conversations.prepare(get_store(), conversation_id, request, validate=chat_execution)
    await chat_completions_endpoint(body, conversations.key_for(conversation_id, request.turn_id))
    return conversations.get(get_store(), conversation_id)


@app.post("/v1/conversations/{conversation_id}/delete")
def delete_conversation(conversation_id: str) -> dict:
    return conversations.delete(get_store(), conversation_id)

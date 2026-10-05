"""Local research API with persisted request inspection and live trace events."""

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from computeflow.contracts import ExecuteRequest, ExecuteResult, ExperimentConfig, PolicyConfig
from computeflow.experiments import ExperimentService, hash_json, validate_config
from computeflow.planner import plan, profile
from computeflow.policies import checksum, ensure_defaults
from computeflow.registry import MODELS
from computeflow.service import RequestService
from computeflow.storage import Store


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


def validate_request(request: ExecuteRequest) -> PolicyConfig:
    ensure_defaults(get_store())
    stored = get_store().get_policy(request.policy)
    if stored is None:
        raise HTTPException(status_code=422, detail="Unknown policy revision")
    if request.model_pool is not None and any(
        model_id not in {m.id for m in MODELS} for model_id in request.model_pool
    ):
        raise HTTPException(status_code=422, detail="Unknown model in pool")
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
    settings = get_store().model_settings()
    return {
        "models": [
            model.model_copy(update={"enabled": settings.get(model.id, model.enabled)}).model_dump()
            for model in MODELS
        ],
        "notice": "Synthetic capability and price fixtures",
    }


class EnabledUpdate(BaseModel):
    enabled: bool


@app.patch("/v1/models/{model_id}")
def update_model(model_id: str, update: EnabledUpdate) -> dict:
    if model_id not in {m.id for m in MODELS}:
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
    }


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
    task_profile = profile(request.prompt)
    settings = get_store().model_settings()
    pool = tuple(
        m
        for m in MODELS
        if settings.get(m.id, m.enabled)
        and (request.model_pool is None or m.id in request.model_pool)
    )
    selected = plan(task_profile, request.constraints, pool, policy)
    return {
        "profile": task_profile.model_dump(),
        "plan": selected.model_dump() if selected else None,
        "estimate_only": True,
        "synthetic": True,
    }


def submit(request: ExecuteRequest):
    validate_request(request)
    try:
        return get_service().submit(request)
    except RuntimeError as error:
        raise HTTPException(status_code=429, detail=str(error)) from error


@app.post("/v1/execute", response_model=ExecuteResult)
async def execute_endpoint(request: ExecuteRequest) -> ExecuteResult:
    _, task = submit(request)
    return await asyncio.shield(task)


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
        "synthetic": True,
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

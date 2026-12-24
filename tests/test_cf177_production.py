"""CF-177: production readiness of the local, single-user installation.

Every provider here is a local httpx mock. No test makes a network or paid call.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import computeflow
import run_dashboard
from computeflow import api, backup, conversations, live_provider
from computeflow.connections import (
    ConnectionCreate,
    ConnectionUpdate,
    configured_models,
    create_connection,
    delete_connection,
    is_embedding_model,
    list_connections,
    load_connection,
    update_connection,
)
from computeflow.contracts import (
    ChatMessage,
    ExecuteRequest,
    PolicyConfig,
    Usage,
    context_text,
)
from computeflow.policies import checksum
from computeflow.provider import ProviderObservation
from computeflow.registry import catalog
from computeflow.storage import (
    SCHEMA_VERSION,
    NewerDatabaseError,
    ProviderConnectionRow,
    Store,
)
from computeflow.workflow_proxy import WorkflowProxy
from tests.test_connections import connection_config

SECRET = "zebra-crossing-7731"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "provider.key"))
    return Store(f"sqlite:///{tmp_path / 'computeflow.db'}")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "provider.key"))
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'computeflow.db'}")
    monkeypatch.setenv("COMPUTEFLOW_WORKFLOW_DIR", str(tmp_path / "workflows"))
    monkeypatch.delenv("COMPUTEFLOW_API_KEY", raising=False)
    caches = [value for value in vars(api).values() if hasattr(value, "cache_clear")]
    for cached in caches:
        cached.cache_clear()
    with TestClient(api.app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    for cached in caches:
        cached.cache_clear()


def local_config(*models: dict) -> ConnectionCreate:
    base = {
        "tier": "small", "context_limit": 4096, "output_limit": 1024,
        "input_micro_usd_per_1k": 0, "output_micro_usd_per_1k": 0,
        "price_source": "https://ollama.com/library", "price_checked_on": "2026-12-24",
    }
    return ConnectionCreate(
        name="Local Ollama", kind="ollama", models=[{**base, **model} for model in models]
    )


def serve(monkeypatch, handler) -> None:
    real = httpx.AsyncClient
    monkeypatch.setattr(
        live_provider.httpx, "AsyncClient",
        lambda **_kwargs: real(transport=httpx.MockTransport(handler)),
    )


# --- Local models -----------------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "nomic-embed-text:latest", "bge-m3", "BAAI/bge-large-en-v1.5", "mxbai-embed-large",
    "all-minilm:l6-v2", "text-embedding-3-small", "snowflake-arctic-embed2", "jina-reranker-v2",
])
def test_embedding_names_are_recognized(name):
    assert is_embedding_model(name)


@pytest.mark.parametrize("name", [
    "qwen3:1.7b", "llama3.2:3b", "gemma3:27b", "smollm2:360m", "phi4-mini", "gpt-oss:20b",
    "mistral-small3.2", "deepseek-r1:8b", "granite4:e5b",
])
def test_chat_model_names_are_kept(name):
    assert not is_embedding_model(name)


def test_a_model_named_in_millions_is_small():
    assert live_provider._infer_local_tier("smollm2:360m") == "small"
    assert live_provider._infer_local_tier("gemma3:270m-it-q8_0") == "small"
    assert live_provider._infer_local_tier("llama3-gradient:70b-1m") == "large"


def test_an_embedding_model_saved_earlier_is_never_chosen(store):
    create_connection(store, local_config(
        {"alias": "chat", "provider_model_id": "qwen3:1.7b"},
        {"alias": "embed", "provider_model_id": "nomic-embed-text:latest"},
    ))
    enabled = {m.provider_model_id: m.enabled for m in catalog(store, "live")}
    assert enabled == {"qwen3:1.7b": True, "nomic-embed-text:latest": False}


# The shape Ollama 0.40.25 returned on 2026-12-24.
TAGS = {"models": [
    {"name": "qwen3:1.7b", "details": {"context_length": 40960},
     "capabilities": ["tools", "thinking", "completion"]},
    {"name": "smollm2:360m", "details": {"context_length": 8192}, "capabilities": ["completion"]},
    {"name": "tiny:latest", "details": {"context_length": 2048},
     "capabilities": ["completion", "vision"]},
    {"name": "my-vectors:latest", "details": {"context_length": 2048},
     "capabilities": ["embedding"]},
    {"name": "gpt-oss:120b-cloud", "details": {}, "capabilities": ["completion"]},
]}


def test_discovery_uses_what_ollama_reports_about_each_model(monkeypatch):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=TAGS)
        raise httpx.ConnectError("closed", request=request)

    serve(monkeypatch, handler)
    ollama, lmstudio = asyncio.run(live_provider.discover_local_llms())["runtimes"]
    assert lmstudio["status"] == "offline"
    assert ollama["skipped_models"] == ["my-vectors:latest"]
    found = {m["provider_model_id"]: m for m in ollama["models"]}
    assert set(found) == {"qwen3:1.7b", "smollm2:360m", "tiny:latest"}
    assert [m["context_limit"] for m in found.values()] == [32768, 8192, 2048]
    assert [m["output_limit"] for m in found.values()] == [4096, 4096, 1024]
    assert found["qwen3:1.7b"]["supports_tools"] and not found["smollm2:360m"]["supports_tools"]
    assert found["tiny:latest"]["supports_vision"]
    # Every offered entry can be saved exactly as it was listed.
    ConnectionCreate(name="Local Ollama", kind="ollama", models=ollama["models"])


def test_discovery_falls_back_to_names_when_a_runtime_reports_less(monkeypatch):
    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [
                {"id": "qwen3-4b"}, {"id": "text-embedding-nomic-embed-text-v1.5"},
            ]})
        return httpx.Response(404)

    serve(monkeypatch, handler)
    for runtime in asyncio.run(live_provider.discover_local_llms())["runtimes"]:
        assert runtime["status"] == "running"
        assert [m["provider_model_id"] for m in runtime["models"]] == ["qwen3-4b"]
        assert runtime["skipped_models"] == ["text-embedding-nomic-embed-text-v1.5"]


@pytest.mark.parametrize("stream", [False, True])
def test_a_prompt_longer_than_the_window_is_refused_not_cut(monkeypatch, store, stream):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        # Ollama's own wording, 0.40.25.
        return httpx.Response(400, json={"error": (
            "request (6036 tokens) exceeds the available context size (4096 tokens), "
            "try increasing it")})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        live_provider, "make_client", lambda: real(transport=httpx.MockTransport(handler))
    )
    create_connection(store, local_config({"alias": "chat", "provider_model_id": "qwen3:1.7b"}))
    (model,) = catalog(store, "live")
    result = asyncio.run(live_provider.generate(store, model, "hello", 32, stream=stream))
    assert sent[0]["truncate"] is False
    assert result.error == "provider_prompt_too_long"
    assert result.answer is None and result.usage is None


def test_the_window_allows_for_scripts_that_need_a_token_per_character():
    chinese = [ChatMessage(role="user", content="天" * 6000)]
    size = live_provider._prompt_bytes("", chinese)
    assert live_provider.ollama_num_ctx(size, 512, 32768) == 8192
    assert live_provider._prompt_bytes("abc", None) == 3


# --- Deleting a provider ----------------------------------------------------------------


def test_deleting_a_provider_removes_its_key_and_its_models(client, tmp_path):
    body = {**connection_config(), "api_key": SECRET}
    provider = client.post("/v1/providers", json=body).json()["id"]
    with sqlite3.connect(tmp_path / "computeflow.db") as db:
        old_key = db.execute("SELECT encrypted_key FROM provider_connections").fetchone()[0]

    assert client.post(f"/v1/providers/{provider}/delete").json()["deleted"]

    assert [p["id"] for p in client.get("/v1/providers").json()["providers"]] == ["mock"]
    assert all(m["synthetic"] for m in client.get("/v1/models").json()["models"])
    with sqlite3.connect(tmp_path / "computeflow.db") as db:
        assert db.execute("SELECT encrypted_key FROM provider_connections").fetchone()[0] != old_key
    for path, call in (("", client.patch), ("/delete", client.post)):
        response = call(f"/v1/providers/{provider}{path}", json={"enabled": True})
        assert response.status_code in (404, 422)
    with pytest.raises(ValueError):
        load_connection(api.get_store(), provider)
    with pytest.raises(ValueError):
        update_connection(api.get_store(), provider, ConnectionUpdate(enabled=True))


def test_a_backup_still_works_after_a_provider_is_deleted(store, tmp_path):
    provider = create_connection(store, ConnectionCreate(**connection_config()))["id"]
    delete_connection(store, provider)
    backup.create_backup(
        tmp_path / "computeflow.db", tmp_path / "copy", tmp_path / "provider.key"
    )
    assert (tmp_path / "copy/manifest.json").is_file()


def test_the_price_of_an_earlier_call_survives_its_provider(store):
    provider = create_connection(store, ConnectionCreate(**connection_config()))["id"]
    (model,) = catalog(store, "live")
    delete_connection(store, provider)
    proxy = WorkflowProxy(store)
    with pytest.raises(ValueError):
        proxy._resolve_model(model.id)
    kept = proxy._priced_model(model.id)
    assert kept.input_micro_usd_per_1k == model.input_micro_usd_per_1k
    assert not kept.enabled
    assert list_connections(store) == [] and configured_models(store) == ()


# --- Replanning -------------------------------------------------------------------------


def test_a_second_call_keeps_the_need_for_an_image_model(store, monkeypatch):
    from computeflow import controller

    create_connection(store, local_config(
        {"alias": "sees", "provider_model_id": "sees:4b", "tier": "small",
         "supports_vision": True},
        {"alias": "blind", "provider_model_id": "blind:14b", "tier": "medium"},
    ))
    used = []

    async def fail(_store, model, *_args, **_kwargs):
        used.append(model.provider_model_id)
        return ProviderObservation(
            "", Usage(input_tokens=5, output_tokens=0), "error", "provider_http_500"
        )

    monkeypatch.setattr(live_provider, "generate", fail)
    messages = [ChatMessage(role="user", content=[
        {"type": "text", "text": "What is in this image?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
    ])]
    request = ExecuteRequest(
        prompt=context_text(messages),
        messages=messages,
        execution_mode="live",
        policy="escalates",
        constraints={"max_cost_usd": "0", "max_model_calls": 3, "accounting_mode": "best_effort"},
    )
    policy = PolicyConfig(name="escalates", escalation_enabled=True)
    store.add_policy("escalates", policy.model_dump(mode="json"), checksum(policy))
    asyncio.run(controller.execute(request, store))
    assert used and "blind:14b" not in used


# --- Deleting saved content -------------------------------------------------------------


def _bytes_on_disk(folder) -> bytes:
    return b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())


def test_delete_all_removes_the_text_from_disk_and_keeps_the_costs(client, tmp_path):
    chat = client.post("/v1/conversations").json()["id"]
    sent = client.post(f"/v1/conversations/{chat}/turns", json={
        "turn_id": "turn-0001", "revision": 0, "content": f"Remember {SECRET}",
        "computeflow": {"mode": "mock"},
    })
    assert sent.status_code == 200, sent.text
    client.post("/v1/execute", json={"prompt": f"Repeat {SECRET}"})
    companion = client.post("/v1/companion/run", json={
        "prompt": f"Summarize {SECRET}", "decision_submitted": True,
    })
    assert companion.status_code == 200, companion.text
    saved = api.get_store()
    request_id = "11111111-2222-4333-8444-555555555555"
    saved.create(request_id, "0" * 64)
    saved.finish(request_id, "completed", json.dumps({
        "request_id": request_id, "status": "completed", "answer": SECRET, "stop_reason": SECRET + " !",
        "cost_micro_usd": 42, "workflow_demo": {"nodes": [{"output": SECRET}]},
    }))
    run = tmp_path / "workflows" / request_id
    run.mkdir(parents=True)
    (run / "memory.sqlite3").write_text(SECRET)
    unrelated = tmp_path / "workflows" / "notes"
    unrelated.mkdir()
    assert SECRET.encode() in _bytes_on_disk(tmp_path)
    before = {r["request_id"]: r["result"].get("cost_micro_usd")
              for r in client.get("/v1/requests").json()["requests"]}

    assert client.post("/v1/saved-data/delete", json={}).status_code == 422
    result = client.post("/v1/saved-data/delete", json={"confirm": "delete all saved content"})
    assert result.status_code == 200, result.text
    assert result.json()["conversations"] == 1 and result.json()["workflow_runs"] == 1

    assert client.get("/v1/conversations").json()["conversations"] == []
    after = client.get("/v1/requests").json()["requests"]
    assert {r["request_id"]: r["result"].get("cost_micro_usd") for r in after} == before
    assert before[request_id] == 42 and all(r["result"]["answer"] is None for r in after)
    assert result.json()["compacted"]
    assert SECRET.encode() not in _bytes_on_disk(tmp_path)
    assert unrelated.is_dir()
    # The app keeps working afterwards.
    assert client.get("/v1/overview").status_code == 200
    assert client.get(f"/v1/requests/{request_id}").status_code == 200


def test_delete_all_waits_for_running_work(client):
    chat = client.post("/v1/conversations").json()["id"]
    api.get_store().create("running-request", "0" * 64)
    response = client.post(
        "/v1/saved-data/delete", json={"confirm": "delete all saved content"}
    )
    assert response.status_code == 409
    assert [c["id"] for c in client.get("/v1/conversations").json()["conversations"]] == [chat]


# --- Health, versions and updates ---------------------------------------------------------


def test_ready_reports_the_real_version_and_a_broken_database(client, tmp_path):
    ready = client.get("/health/ready")
    assert ready.json() == {
        "status": "ready", "version": computeflow.__version__, "database": "ok"
    }
    with Session(api.get_store().engine) as session:
        session.connection().exec_driver_sql("ALTER TABLE requests RENAME TO broken")
        session.commit()
    assert client.get("/health/ready").status_code == 503
    assert client.get("/health/live").status_code == 200


def test_every_package_file_has_the_same_version():
    root = run_dashboard.ROOT
    assert f'version = "{computeflow.__version__}"' in (root / "pyproject.toml").read_text()
    package = json.loads((root / "apps/dashboard/package.json").read_text())
    assert package["version"] == computeflow.__version__


def _set_user_version(path, version: int) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"PRAGMA user_version={version}")
        db.commit()


def test_an_older_openflow_refuses_newer_data(store, tmp_path):
    store.engine.dispose()
    _set_user_version(tmp_path / "computeflow.db", SCHEMA_VERSION + 1)
    with pytest.raises(NewerDatabaseError, match="newer OpenFlow"):
        Store(f"sqlite:///{tmp_path / 'computeflow.db'}")


def test_data_from_an_older_version_is_copied_once_before_it_changes(store, tmp_path):
    database, vault = tmp_path / "computeflow.db", tmp_path / "provider.key"
    create_connection(store, ConnectionCreate(**connection_config()))
    store.engine.dispose()
    assert backup.backup_before_update(database, vault) is None  # already current

    _set_user_version(database, 0)
    copy = backup.backup_before_update(database, vault)
    assert copy.parent == tmp_path / "Backups" and copy.parent.stat().st_mode & 0o077 == 0
    backup.restore_backup(copy, tmp_path / "restored")
    with closing(sqlite3.connect(tmp_path / "restored/computeflow.db")) as db:
        assert db.execute("SELECT count(*) FROM provider_connections").fetchone() == (1,)

    Store(f"sqlite:///{database}").engine.dispose()
    assert backup.backup_before_update(database, vault) is None
    for _ in range(4):
        _set_user_version(database, 0)
        newest = backup.backup_before_update(database, vault)
    kept = sorted((tmp_path / "Backups").iterdir())
    assert len(kept) == backup.AUTOMATIC_BACKUPS_KEPT and kept[-1] == newest
    assert backup.backup_before_update(tmp_path / "missing.db", vault) is None


def test_the_launcher_stops_when_the_backup_fails(tmp_path, monkeypatch, capsys):
    calls = []

    def failed(command, **_kwargs):
        calls.append([str(part) for part in command])
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(run_dashboard, "is_port_open", lambda *_: False)
    monkeypatch.setattr(run_dashboard, "required_program", lambda name, _env: name)
    monkeypatch.setattr(run_dashboard, "ROOT", tmp_path)
    for name in ("node_modules/next/dist/bin/next", ".venv/bin/python",
                 "apps/dashboard/.next/BUILD_ID"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
    monkeypatch.setattr(run_dashboard.subprocess, "run", failed)
    monkeypatch.setattr(
        run_dashboard.subprocess, "Popen", lambda *_a, **_k: pytest.fail("started process")
    )
    for name in ("COMPUTEFLOW_DATABASE_URL", "COMPUTEFLOW_VAULT_PATH"):
        monkeypatch.delenv(name, raising=False)
    assert run_dashboard.main(["--no-browser", "--data-dir", str(tmp_path / "data")]) == 1
    assert "could not be backed up" in capsys.readouterr().err
    assert "before-update" in calls[0] and str(tmp_path / "data/computeflow.db") in calls[0]


def test_a_deleted_row_is_still_readable_by_the_vault_check(store):
    provider = create_connection(store, ConnectionCreate(**connection_config()))["id"]
    delete_connection(store, provider)
    with Session(store.engine) as session:
        row = session.get(ProviderConnectionRow, provider)
        assert row.health == "deleted" and not row.enabled
        assert "unit-secret" not in row.config_json


# --- Work on a slow computer, and long files ------------------------------------------------


def test_a_workflow_gives_local_models_more_time_and_no_hidden_thinking(
    store, tmp_path, monkeypatch
):
    from computeflow import live_workflow

    create_connection(store, local_config({"alias": "chat", "provider_model_id": "qwen3:1.7b"}))
    (model,) = catalog(store, "live")
    seen = []

    async def slow(_store, _model, _text, _cap, **options):
        seen.append((options, live_provider.current_settings().http_timeout_seconds))
        raise TimeoutError

    monkeypatch.setattr(live_workflow, "generate", slow)
    job = live_workflow.HostedWorkflow(
        live_workflow.WorkflowRequest(
            prompt="Two steps, please.", planner_model=model.id, worker_models=[model.id],
            authorize_live=True, max_latency_ms=900_000,
        ),
        store, tmp_path / "workflows",
    )
    result = asyncio.run(job.run())
    assert seen == [({"ollama_reasoning_effort": "none"}, 300)]
    assert result["status"] == "halted" and result["stop_reason"] == "model_took_too_long"
    hosted = model.model_copy(update={"provider": "elsewhere"})
    assert job.call_timeout(hosted) == 75


def test_one_attached_file_gets_the_whole_reading_allowance(tmp_path, monkeypatch):
    from computeflow import task_files

    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    (tmp_path / "notes.txt").write_text("a" * 20_000)
    (tmp_path / "chinese.txt").write_text("天" * 20_000)
    (tmp_path / "short.txt").write_text("short")

    def lengths(*paths):
        found, _, _ = task_files.workspace_context(task_files.TaskFiles(paths=list(paths)), "read")
        return [(item["content"].count("a") + item["content"].count("天"), item["partial"])
                for item in found]

    # "a" also appears four times in the marker that introduces an excerpt.
    assert lengths("notes.txt")[0][0] >= 7200 and lengths("notes.txt")[0][1]
    assert lengths("chinese.txt")[0][0] < 2500
    assert lengths("notes.txt", "short.txt")[0][0] < 3700
    assert lengths("short.txt") == [(0, False)]


def test_a_task_records_which_files_were_only_partly_read(client, tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    (tmp_path / "notes.txt").write_text("word " * 4000)
    (tmp_path / "short.txt").write_text("short")
    task = client.post("/v1/conversations?kind=task").json()["id"]
    conversations.prepare(api.get_store(), task, conversations.TurnInput(
        turn_id="turn-0001", revision=0, content="Summarize",
        computeflow={"mode": "live", "provider_scope": "local", "max_cost_usd": "0"},
        task={"paths": ["notes.txt", "short.txt"]},
    ))
    saved = client.get(f"/v1/conversations/{task}").json()
    assert saved["turns"][0]["task"]["partial_paths"] == ["notes.txt"]


def test_free_workflow_and_agent_runs_are_not_listed_as_unknown_cost(client):
    saved = api.get_store()
    for number, basis in enumerate((
        "owner_attested_free_quota_invoice_not_verified", "local_zero_or_user_unverified",
    )):
        saved.create(f"run-{number}", "0" * 64)
        saved.finish(f"run-{number}", "completed", json.dumps({
            "synthetic": False, "cost_micro_usd": 0, "cost_basis": basis,
            "budget": {"model_calls": 2, "usage_status": "known"},
        }))
    usage = client.get("/v1/overview").json()["live_usage"]["request_count"]
    assert usage == {"provider_reported": 0, "price_estimated": 2, "unresolved": 0}

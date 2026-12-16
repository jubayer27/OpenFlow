"""Tests for permission-gated Local PC Companion, failover, and local free_pool support."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from computeflow.api import app, get_store
from computeflow.connections import ConnectionCreate, create_connection
from computeflow.contracts import ModelDescriptor, Usage
from computeflow.live_workflow import HostedWorkflow, WorkflowRequest, free_pool, parse_graph
from computeflow.local_companion import (
    CompanionHistoryItem,
    CompanionProposedAction,
    CompanionRunRequest,
    _resolve_safe_path,
    execute_pc_action,
    propose_pc_actions,
    run_companion,
)
from computeflow.provider import ProviderObservation
from computeflow.storage import Store


def test_safe_path_blocks_traversal_secrets_and_final_holdouts(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "README.md").write_text("hello", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("escape", encoding="utf-8")
    (ws / "escape_link.txt").symlink_to(outside)
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(ws))

    assert _resolve_safe_path("README.md") == (ws / "README.md").resolve()
    for bad in ("../outside.txt", "/etc/passwd", ".env", "provider.key", "FINAL_holdout.json", "docs/final_answers.md", "escape_link.txt", ".git/config"):
        with pytest.raises(ValueError):
            _resolve_safe_path(bad)
    # Writes only permitted under workspace-output/ with safe text/markdown/json/csv suffixes.
    out_md = _resolve_safe_path("summary.md", for_write=True)
    assert out_md == (ws / "workspace-output/summary.md").resolve()
    with pytest.raises(ValueError):
        _resolve_safe_path("workspace-output/script.py", for_write=True)


def test_permission_gate_blocks_execution_until_approved(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "README.md").write_text("OpenFlow local test workspace", encoding="utf-8")
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(ws))
    store = Store(f"sqlite:///{tmp_path / 'companion.db'}")

    async def scenario():
        prompt = "Read README.md, list files, and save summary to workspace-output/summary.md"
        proposal = await run_companion(store, CompanionRunRequest(prompt=prompt, decision_submitted=False))
        assert proposal["status"] == "awaiting_pc_approval"
        assert proposal["request_id"] is None
        assert not (ws / "workspace-output/summary.md").exists()
        actions = proposal["proposed_actions"]
        kinds = {a["kind"]: a["action_id"] for a in actions}
        assert "read_file" in kinds and "list_files" in kinds and "write_file" in kinds

        # Approve read_file only; decline list_files and write_file.
        res = await run_companion(
            store,
            CompanionRunRequest(
                prompt=prompt,
                decision_submitted=True,
                approved_action_ids=[kinds["read_file"]],
                proposed_actions=[CompanionProposedAction(**a) for a in actions],
            ),
        )
        assert res["status"] == "completed"
        receipt_by_kind = {r["kind"]: r for r in res["pc_receipts"]}
        assert receipt_by_kind["read_file"]["status"] == "executed"
        assert receipt_by_kind["list_files"]["status"] == "skipped_by_user"
        assert receipt_by_kind["write_file"]["status"] == "skipped_by_user"
        assert not (ws / "workspace-output/summary.md").exists()

    asyncio.run(scenario())


def test_companion_failover_rescues_failed_first_model_and_writes_approved_output(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(ws))
    store = Store(f"sqlite:///{tmp_path / 'failover.db'}")

    async def scenario():
        prompt = "Analyze our budget setup and save the answer to workspace-output/result.md"
        actions = propose_pc_actions(prompt)
        res = await run_companion(
            store,
            CompanionRunRequest(
                prompt=prompt,
                execution_mode="mock",
                decision_submitted=True,
                approved_action_ids=[a.action_id for a in actions],
                proposed_actions=actions,
                simulate_first_model_failover=True,
            ),
        )
        assert res["status"] == "completed"
        assert res["failover_count"] >= 1
        assert res["attempts"][0]["state"] == "needs_repair"
        assert res["attempts"][1]["state"] == "accepted"
        assert res["steps"][0]["rescued_from"] == res["attempts"][0]["model"]
        assert res["budget"]["violations"] == []
        saved_file = ws / "workspace-output/result.md"
        assert saved_file.is_file() and "Completed your request cleanly" in saved_file.read_text(encoding="utf-8")

    asyncio.run(scenario())


def test_free_pool_includes_local_ollama_without_cloud_attestation(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "provider.key"))
    store = Store(f"sqlite:///{tmp_path / 'pool.db'}")
    create_connection(
        store,
        ConnectionCreate(
            name="Local Ollama",
            kind="ollama",
            base_url="http://127.0.0.1:11434/v1",
            models=[
                {
                    "alias": "qwen3-5-0-8b",
                    "provider_model_id": "qwen3.5:0.8b",
                    "tier": "small",
                    "context_limit": 32768,
                    "output_limit": 4096,
                    "input_micro_usd_per_1k": 0,
                    "output_micro_usd_per_1k": 0,
                    "price_source": "https://ollama.com/library",
                    "price_checked_on": datetime.now(UTC).date().isoformat(),
                    "token_parameter": "max_tokens",
                }
            ],
        ),
    )
    models, att = free_pool(store, attestation_path=tmp_path / "missing-attestation.json")
    assert att is not None and att["maximum_authorized_paid_usd"] == "0"
    assert len(models) == 1 and models[0].provider_model_id == "qwen3.5:0.8b"


def test_hosted_workflow_3_attempt_failover_and_parse_graph_prose_extraction(tmp_path):
    wrapped = 'Sure! Here is the plan:\n{"nodes":[{"key":"a","title":"Step A","task":"Solve A","depends_on":[],"tier":"small"}]}\nDone.'
    assert len(parse_graph(wrapped)) == 1

    small = ModelDescriptor(
        id="local:small", provider="p1", tier="small", context_limit=8192, output_limit=1024,
        input_micro_usd_per_1k=0, output_micro_usd_per_1k=0, price_snapshot_id="local", provider_model_id="qwen3.5:0.8b",
    )
    large = ModelDescriptor(
        id="cloud:large", provider="p2", tier="large", context_limit=8192, output_limit=2048,
        input_micro_usd_per_1k=0, output_micro_usd_per_1k=0, price_snapshot_id="free", provider_model_id="nemotron-large",
    )
    calls = []

    async def transport(model, text, cap):
        calls.append(model.id)
        if len(calls) == 1:
            return ProviderObservation(
                json.dumps({"nodes": [{"key": "a", "title": "Compute", "task": "Compute x", "depends_on": [], "tier": "small"}]}),
                Usage(input_tokens=15, output_tokens=20), "stop", None,
            )
        if len(calls) in (2, 3):
            return ProviderObservation("bare", Usage(input_tokens=10, output_tokens=2), "stop", None)
        return ProviderObservation("1. Computed x step cleanly.\n2. Final result is 42.", Usage(input_tokens=20, output_tokens=20), "stop", None)

    async def scenario():
        store = Store(f"sqlite:///{tmp_path / 'wf3.db'}")
        req = WorkflowRequest(
            prompt="Compute x", planner_model=small.id, worker_models=[small.id, large.id], authorize_live=True,
        )
        job = HostedWorkflow(req, store, tmp_path / "wfmem", pool=(small, large), transport=transport, attestation={"attested_on": "test"})
        out = await job.run()
        assert out["status"] == "completed", out
        assert len(calls) == 4  # 1 planner + 3 worker attempts
        assert out["outputs"]["a"]["repaired"] is True

    asyncio.run(scenario())


def test_companion_http_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    (tmp_path / "notes.txt").write_text("alpha beta", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123", encoding="utf-8")
    (tmp_path / "FINAL_labels.json").write_text("{}", encoding="utf-8")
    store = Store(f"sqlite:///{tmp_path / 'api.db'}")
    app.dependency_overrides[get_store] = lambda: store
    try:
        # Patch module-level get_store directly because companion endpoints call get_store().
        import computeflow.api as api_mod

        old_get_store = api_mod.get_store
        api_mod.get_store = lambda: store
        try:
            with TestClient(app, base_url="http://127.0.0.1:8000") as client:
                listing = client.get("/v1/companion/files", params={"dir": "."})
                assert listing.status_code == 200
                names = [e["name"] for e in listing.json()["entries"]]
                assert "notes.txt" in names
                assert ".env" not in names and "FINAL_labels.json" not in names

                preview = client.get("/v1/companion/file", params={"path": "notes.txt"})
                assert preview.status_code == 200 and preview.json()["content"] == "alpha beta"
                for blocked in (".env", "../escape.txt", "FINAL_labels.json"):
                    assert client.get("/v1/companion/file", params={"path": blocked}).status_code == 422

                prop = client.post("/v1/companion/propose", json={"prompt": "Read notes.txt"})
                assert prop.status_code == 200
                actions = prop.json()["proposed_actions"]
                assert any(a["kind"] == "read_file" and a["target"] == "notes.txt" for a in actions)

                gate = client.post("/v1/companion/run", json={"prompt": "Read notes.txt", "execution_mode": "mock", "decision_submitted": False})
                assert gate.status_code == 200 and gate.json()["status"] == "awaiting_pc_approval"

                run = client.post(
                    "/v1/companion/run",
                    json={
                        "prompt": "Read notes.txt",
                        "execution_mode": "mock",
                        "decision_submitted": True,
                        "approved_action_ids": [a["action_id"] for a in actions],
                        "proposed_actions": actions,
                    },
                )
                assert run.status_code == 200 and run.json()["status"] == "completed"
                assert client.get("/v1/overview").status_code == 200
        finally:
            api_mod.get_store = old_get_store
    finally:
        app.dependency_overrides.clear()


def test_agent_studio_attached_files_auto_read_only_and_history(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "spec.txt").write_text("Attached file marker ZYX987", encoding="utf-8")
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(ws))
    store = Store(f"sqlite:///{tmp_path / 'studio.db'}")

    async def scenario():
        # Read-only request with auto_approve_read_only=True executes directly and includes @attached file.
        res1 = await run_companion(
            store,
            CompanionRunRequest(
                prompt="Summarize the attached spec",
                execution_mode="mock",
                decision_submitted=False,
                attached_files=["spec.txt"],
                auto_approve_read_only=True,
                history=[CompanionHistoryItem(role="user", content="Prior question"), CompanionHistoryItem(role="assistant", content="Prior answer")],
            ),
        )
        assert res1["status"] == "completed"
        assert any(r["kind"] == "read_file" and r["target"] == "spec.txt" and r["status"] == "executed" for r in res1["pc_receipts"])
        assert "ZYX987" in res1["steps"][1]["output"]

        # Write request MUST still pause for explicit user approval even when auto_approve_read_only=True.
        res2 = await run_companion(
            store,
            CompanionRunRequest(
                prompt="Summarize spec and save to workspace-output/out.md",
                execution_mode="mock",
                decision_submitted=False,
                attached_files=["spec.txt"],
                auto_approve_read_only=True,
            ),
        )
        assert res2["status"] == "awaiting_pc_approval"
        assert not (ws / "workspace-output/out.md").exists()

    asyncio.run(scenario())


def test_companion_creates_outputs_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    action = CompanionProposedAction(
        action_id="save", kind="write_file", target="workspace-output/draft.md",
        reason="Approved draft", risk_level="write_workspace",
    )
    asyncio.run(execute_pc_action(action, content_to_write="First draft"))
    with pytest.raises(ValueError, match="already exists"):
        asyncio.run(execute_pc_action(action, content_to_write="Replacement"))
    assert (tmp_path / "workspace-output/draft.md").read_text() == "First draft"

import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from computeflow.api import app, get_experiments, get_service, get_store
from computeflow.contracts import Usage, message_text
from computeflow.conversations import TaskTurnContext, TurnInput, key_for, prepare
from computeflow.provider import ProviderObservation
from tests.test_connections import connection_config


@pytest.fixture
def task_client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTEFLOW_COMPANION_ROOT", str(tmp_path))
    monkeypatch.setenv("COMPUTEFLOW_DATABASE_URL", f"sqlite:///{tmp_path / 'task.db'}")
    monkeypatch.setenv("COMPUTEFLOW_VAULT_PATH", str(tmp_path / "key"))
    monkeypatch.delenv("COMPUTEFLOW_PROVIDER_HOSTS", raising=False)
    for getter in (get_store, get_service, get_experiments):
        getter.cache_clear()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield client
    for getter in (get_store, get_service, get_experiments):
        getter.cache_clear()


def setup_worker(client, kind, price=0, *, vision=False):
    config = connection_config(kind)
    config["models"][0].update(
        {
            "input_micro_usd_per_1k": price,
            "output_micro_usd_per_1k": price,
            "cache_write_micro_usd_per_1k": price,
            "supports_vision": vision,
            "output_limit": 2048,
        }
    )
    response = client.post("/v1/providers", json=config)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def create_task(client):
    return client.post("/v1/conversations?kind=task").json()


def run(client, task, **options):
    return client.post(
        f"/v1/tasks/{task['id']}/run",
        json={
            "turn_id": "saved-task-001",
            "revision": task["revision"],
            "content": "Fix the result in calc.py",
            **options,
        },
    )


def test_task_history_reopens_and_keeps_chat_list_separate(task_client, monkeypatch):
    setup_worker(task_client, "ollama")
    contexts = []

    async def generate(_store, _model, _prompt, _cap, **kwargs):
        contexts.append([message_text(message) for message in kwargs["messages"]])
        return ProviderObservation(
            "Saved draft reply", Usage(input_tokens=20, output_tokens=5), "stop"
        )

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    separate = task_client.post("/v1/conversations").json()
    task = create_task(task_client)
    first = run(task_client, task)
    assert first.status_code == 200, first.text
    current = task_client.get(f"/v1/conversations/{task['id']}").json()
    second = run(task_client, current, turn_id="saved-task-002", content="Make the draft shorter.")
    assert second.status_code == 200, second.text
    assert contexts[1][1:3] == ["Fix the result in calc.py", "Saved draft reply"]
    assert [
        t["id"] for t in task_client.get("/v1/conversations?kind=task").json()["conversations"]
    ] == [task["id"]]
    assert [t["id"] for t in task_client.get("/v1/conversations").json()["conversations"]] == [
        separate["id"]
    ]


def test_hybrid_plan_excludes_file_and_retries_are_idempotent(task_client, tmp_path, monkeypatch):
    local = setup_worker(task_client, "ollama")
    paid = setup_worker(task_client, "openai", 10)
    (tmp_path / "calc.py").write_text("def value():\n    return 7\n")
    contexts = []

    async def generate(_store, model, _prompt, cap, **kwargs):
        text = "\n".join(message_text(message) for message in kwargs["messages"])
        contexts.append((model.provider, cap, text))
        answer = (
            "Check the existing return value." if model.provider == paid else "It returns seven."
        )
        return ProviderObservation(answer, Usage(input_tokens=20, output_tokens=8), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    kwargs = {"route": "plan_local", "usd_cap": "0.03", "paths": ["calc.py"]}
    first = run(task_client, task, **kwargs)
    assert first.status_code == 200, first.text
    assert [t["task"]["phase"] for t in first.json()["turns"]] == ["planning", "work"]
    assert [provider for provider, _, _ in contexts] == [paid, local]
    assert all(t["result"]["budget"]["model_calls"] == 1 for t in first.json()["turns"])
    assert contexts[0][1] == 240
    assert "return 7" not in contexts[0][2]
    assert "return 7" in contexts[1][2]
    assert "Check the existing return value." in contexts[1][2]
    assert run(task_client, task, **kwargs).status_code == 200
    assert len(contexts) == 2


def test_hybrid_unknown_usage_stops_before_local_work(task_client, monkeypatch):
    setup_worker(task_client, "ollama")
    paid = setup_worker(task_client, "openai", 10)
    calls = []

    async def generate(_store, model, *_args, **_kwargs):
        calls.append(model.provider)
        return ProviderObservation(None, None, "error", "provider_timeout_usage_unknown")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    result = run(task_client, create_task(task_client), route="plan_local", usd_cap="0.03")
    assert result.status_code == 200, result.text
    assert len(result.json()["turns"]) == 1
    assert result.json()["turns"][0]["result"]["budget"]["usage_status"] == "unknown"
    assert calls == [paid]


def test_cloud_task_context_excludes_local_history_and_requires_file_consent(
    task_client, tmp_path, monkeypatch
):
    local = setup_worker(task_client, "ollama")
    cloud = setup_worker(task_client, "openai", 50)
    (tmp_path / "notes.txt").write_text("selected-file-text")
    dispatched = []

    async def generate(_store, model, _prompt, _cap, **kwargs):
        text = "\n".join(message_text(message) for message in kwargs["messages"])
        dispatched.append((model.provider, text))
        answer = "private-local-answer" if model.provider == local else (
            "file-derived-answer" if "selected-file-text" in text else "cloud-answer"
        )
        return ProviderObservation(answer, Usage(input_tokens=80, output_tokens=8), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    first = run(task_client, task, content="private-local-prompt", paths=["notes.txt"])
    assert first.status_code == 200, first.text
    task = first.json()
    assert "body" not in task["turns"][0]
    assert "fingerprint" not in task["turns"][0]
    payload = {"route": "cloud_and_local", "usd_cap": "0.03", "turn_id": "saved-task-002"}
    blocked = run(task_client, task, **payload, paths=["notes.txt"])
    assert blocked.status_code == 422
    assert len(dispatched) == 1
    assert task_client.get(f"/v1/conversations/{task['id']}").json()["revision"] == 1

    # Disable the local worker after the first turn so the mixed route uses the cloud worker.
    assert task_client.patch(f"/v1/providers/{local}", json={"enabled": False}).status_code == 200
    second = run(task_client, task, **payload, content="cloud-text-prompt")
    assert second.status_code == 200, second.text
    third = run(task_client, second.json(), route="cloud_and_local", usd_cap="0.03",
                turn_id="saved-task-003", content="cloud-file-prompt", paths=["notes.txt"],
                allow_cloud_files=True)
    assert third.status_code == 200, third.text
    fourth = run(task_client, third.json(), route="cloud_and_local", usd_cap="0.03",
                 turn_id="saved-task-004", content="current question")
    assert fourth.status_code == 200, fourth.text
    assert [provider for provider, _ in dispatched] == [local, cloud, cloud, cloud]
    assert "selected-file-text" in dispatched[2][1]
    assert "cloud-text-prompt" in dispatched[3][1]
    for forbidden in ("private-local-prompt", "private-local-answer"):
        assert all(forbidden not in text for _, text in dispatched[1:])
    for forbidden in ("selected-file-text", "cloud-file-prompt", "file-derived-answer"):
        assert forbidden not in dispatched[3][1]


def test_interrupted_task_reopens_and_accepts_a_new_turn_without_redispatch(task_client):
    store = get_store()
    task = create_task(task_client)
    turn = TurnInput(turn_id="interrupted-01", revision=0, content="Before restart",
                     task=TaskTurnContext())
    prepare(store, task["id"], turn)
    key = sha256(key_for(task["id"], turn.turn_id).encode()).hexdigest()
    store.claim_chat(key, "original-payload")
    store.create("interrupted-run", "original-prompt")
    store.link_chat(key, "interrupted-run")
    assert store.recover_interrupted() == 1
    reopened = task_client.get(f"/v1/conversations/{task['id']}").json()
    assert reopened["turns"][0]["status"] == "failed"
    assert reopened["turns"][0]["result"] is None
    finished = run(task_client, reopened, route="demo", content="After restart")
    assert finished.status_code == 200, finished.text
    assert finished.json()["turns"][0]["request_id"] == "interrupted-run"
    assert finished.json()["turns"][1]["result"]["status"] == "completed"
    assert task_client.post(f"/v1/conversations/{task['id']}/delete").status_code == 200
    assert store.get("interrupted-run")["status"] == "failed"


def test_overview_never_combines_demo_estimated_reported_or_unresolved_cost(task_client):
    store = get_store()
    cases = [
        (True, "synthetic_prices", "known", 8000, 1),
        (False, "provider_reported", "known", 850, 1),
        (False, "user_price_estimate", "known", 0, 1),
        (False, "user_price_estimate", "known", 1700, 1),
        (False, "unknown", "unknown", None, 1),
        (False, "user_price_estimate", "unknown", 50, 1),
        (False, "user_price_estimate", "known", 0, 0),
    ]
    for index, (synthetic, basis, status, cost, calls) in enumerate(cases):
        request_id = f"usage-{index}"
        store.create(request_id, "fixture-hash")
        store.finish(request_id, "completed", json.dumps({
            "synthetic": synthetic, "cost_basis": basis, "cost_micro_usd": cost,
            "budget": {"model_calls": calls, "usage_status": status},
        }))
    overview = task_client.get("/v1/overview").json()
    assert overview["request_count"] == 7
    assert overview["live_usage"] == {
        "request_count": {"provider_reported": 1, "price_estimated": 2, "unresolved": 2},
        "cost_micro_usd": {"provider_reported": 850, "price_estimated": 1700},
    }


def test_edit_requires_exact_preview_rejects_stale_file_and_saves_receipt(
    task_client, tmp_path, monkeypatch
):
    setup_worker(task_client, "ollama")
    source = tmp_path / "calc.py"
    original = "def value():\n    return 7\n"
    source.write_text(original)

    async def generate(*_args, **_kwargs):
        answer = json.dumps(
            {"summary": "Return eight", "edits": [{"old": "return 7", "new": "return 8"}]}
        )
        return ProviderObservation(answer, Usage(input_tokens=20, output_tokens=5), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    response = run(task_client, task, edit_target="calc.py")
    assert response.status_code == 200, response.text
    assert source.read_text() == original
    url = f"/v1/tasks/{task['id']}/turns/saved-task-001/edit"
    preview = task_client.get(url)
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert "-    return 7" in result["diff"] and "+    return 8" in result["diff"]
    assert task_client.post(url, json={"approval": "0" * 64}).status_code == 409
    source.write_text(original + "# changed separately\n")
    assert task_client.post(url, json={"approval": result["approval"]}).status_code == 409
    assert "changed separately" in source.read_text()
    source.write_text(original)
    assert task_client.post(url, json={"approval": result["approval"]}).status_code == 200
    assert source.read_text() == original.replace("return 7", "return 8")
    assert task_client.post(url, json={"approval": result["approval"]}).status_code == 200
    history = task_client.get(f"/v1/conversations/{task['id']}").json()
    assert history["turns"][0]["task"]["applied_at"]


def test_word_and_image_context_and_no_workspace_escape(task_client, tmp_path, monkeypatch):
    setup_worker(task_client, "ollama", vision=True)
    with ZipFile(tmp_path / "notes.docx", "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:t>Meeting notes</w:t></w:p></w:document>',
        )
    (tmp_path / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfixture")
    (tmp_path / "symlink.txt").symlink_to(Path(__file__))
    captured = []

    async def generate(_store, _model, _prompt, _cap, **kwargs):
        captured.append(kwargs["messages"][-1])
        return ProviderObservation("Task response", Usage(input_tokens=20, output_tokens=5), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    assert run(task_client, task, paths=["symlink.txt"]).status_code == 422
    result = run(task_client, task, paths=["notes.docx", "diagram.png"])
    assert result.status_code == 200, result.text
    assert "Meeting notes" in message_text(captured[0])
    assert captured[0].content[1].image_url.url.startswith("data:image/png;base64,")


def test_compact_chat_can_omit_history_without_deleting_turns(task_client, monkeypatch):
    setup_worker(task_client, "ollama")
    contexts = []

    async def generate(_store, _model, _prompt, _cap, **kwargs):
        contexts.append([message_text(message) for message in kwargs["messages"]])
        return ProviderObservation("Local reply", Usage(input_tokens=20, output_tokens=5), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    chat = task_client.post("/v1/conversations").json()
    endpoint = f"/v1/conversations/{chat['id']}/turns"
    for i in range(3):
        result = task_client.post(
            endpoint,
            json={
                "turn_id": f"compact-chat-{i}",
                "revision": i,
                "content": f"Message {i}",
                "computeflow": {
                    "mode": "live",
                    "provider_scope": "local",
                    "max_cost_usd": "0",
                    "history_pairs": 1,
                },
            },
        )
        assert result.status_code == 200, result.text
    assert contexts[2][1:] == ["Message 1", "Local reply", "Message 2"]
    assert len(result.json()["turns"]) == 3


def test_multifile_edit_atomic_preview_stale_rejection_and_idempotent_retry(
    task_client, tmp_path, monkeypatch
):
    setup_worker(task_client, "ollama")
    calc = tmp_path / "calc.py"
    helper = tmp_path / "helper.py"
    orig_calc = "from helper import STEP\n\n\ndef value(x: int) -> int:\n    return x + STEP\n"
    orig_helper = "STEP = 1\n"
    calc.write_text(orig_calc)
    helper.write_text(orig_helper)

    async def generate(*_args, **_kwargs):
        answer = json.dumps(
            {
                "summary": "Bump STEP to 2 and multiply in value()",
                "files": [
                    {
                        "path": "calc.py",
                        "edits": [{"old": "return x + STEP", "new": "return x * STEP"}],
                    },
                    {
                        "path": "helper.py",
                        "edits": [{"old": "STEP = 1", "new": "STEP = 2"}],
                    },
                ],
            }
        )
        return ProviderObservation(answer, Usage(input_tokens=42, output_tokens=18), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    response = run(
        task_client,
        task,
        content="Update STEP to 2 in helper.py and multiply in calc.py",
        paths=["calc.py", "helper.py"],
        edit_targets=["calc.py", "helper.py"],
    )
    assert response.status_code == 200, response.text
    assert calc.read_text() == orig_calc
    assert helper.read_text() == orig_helper

    url = f"/v1/tasks/{task['id']}/turns/saved-task-001/edit"
    preview_resp = task_client.get(url)
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["paths"] == ["calc.py", "helper.py"]
    assert len(preview["files"]) == 2
    assert "-    return x + STEP" in preview["diff"]
    assert "+STEP = 2" in preview["diff"]

    # Wrong approval token rejected before any disk write.
    assert task_client.post(url, json={"approval": "f" * 64}).status_code == 409
    assert calc.read_text() == orig_calc
    assert helper.read_text() == orig_helper

    # Stale mutation in the SECOND file rejects the ENTIRE patch atomically (calc.py untouched).
    helper.write_text("STEP = 99\n")
    stale_apply = task_client.post(url, json={"approval": preview["approval"]})
    assert stale_apply.status_code == 409
    assert calc.read_text() == orig_calc
    assert helper.read_text() == "STEP = 99\n"

    # Restoring original snapshot permits atomic multi-file commit.
    helper.write_text(orig_helper)
    applied = task_client.post(url, json={"approval": preview["approval"]})
    assert applied.status_code == 200, applied.text
    assert applied.json() == {
        "path": "calc.py, helper.py",
        "paths": ["calc.py", "helper.py"],
        "applied": True,
    }
    assert "return x * STEP" in calc.read_text()
    assert helper.read_text() == "STEP = 2\n"

    # Retrying with the identical approval digest is idempotent; a different token returns 409.
    retry_same = task_client.post(url, json={"approval": preview["approval"]})
    assert retry_same.status_code == 200
    assert retry_same.json()["paths"] == ["calc.py", "helper.py"]
    assert task_client.post(url, json={"approval": "0" * 64}).status_code == 409


def test_multifile_edit_rejects_unselected_file_and_syntax_error_across_patch(
    task_client, tmp_path, monkeypatch
):
    setup_worker(task_client, "ollama")
    (tmp_path / "a.py").write_text("A = 1\n")
    (tmp_path / "b.py").write_text("B = 2\n")
    (tmp_path / "secret_other.py").write_text("C = 3\n")
    answers = iter(
        [
            json.dumps(
                {
                    "summary": "Touches unselected file",
                    "files": [
                        {"path": "a.py", "edits": [{"old": "A = 1", "new": "A = 10"}]},
                        {
                            "path": "secret_other.py",
                            "edits": [{"old": "C = 3", "new": "C = 30"}],
                        },
                    ],
                }
            ),
            json.dumps(
                {
                    "summary": "Breaks syntax in second file",
                    "files": [
                        {"path": "a.py", "edits": [{"old": "A = 1", "new": "A = 10"}]},
                        {"path": "b.py", "edits": [{"old": "B = 2", "new": "def broken(:"}]},
                    ],
                }
            ),
        ]
    )

    async def generate(*_args, **_kwargs):
        return ProviderObservation(next(answers), Usage(input_tokens=30, output_tokens=15), "stop")

    monkeypatch.setattr("computeflow.live_provider.generate", generate)
    task = create_task(task_client)
    first = run(
        task_client,
        task,
        turn_id="saved-task-unselected",
        paths=["a.py", "b.py"],
        edit_targets=["a.py", "b.py"],
    )
    assert first.status_code == 200
    assert (
        task_client.get(f"/v1/tasks/{task['id']}/turns/saved-task-unselected/edit").status_code
        == 422
    )

    second = run(
        task_client,
        first.json(),
        turn_id="saved-task-bad-syntax",
        paths=["a.py", "b.py"],
        edit_targets=["a.py", "b.py"],
    )
    assert second.status_code == 200
    assert (
        task_client.get(f"/v1/tasks/{task['id']}/turns/saved-task-bad-syntax/edit").status_code
        == 422
    )
    assert (tmp_path / "a.py").read_text() == "A = 1\n"
    assert (tmp_path / "b.py").read_text() == "B = 2\n"
    assert (tmp_path / "secret_other.py").read_text() == "C = 3\n"

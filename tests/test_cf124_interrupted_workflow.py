"""Offline regression for an adapter body failure during a parallel workflow."""

import asyncio
import json

import httpx

from computeflow import live_provider
from computeflow.live_workflow import HostedWorkflow, WorkflowRequest
from computeflow.registry import MODELS
from computeflow.storage import Store


class InterruptedResponse(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'{"choices":[{"message":{"content":"partial'
        raise httpx.ReadError("fixture disconnected mid-body")

    async def aclose(self):
        pass


def test_interrupted_branch_retains_reservation_and_reloads_verified_sibling(tmp_path, monkeypatch):
    async def scenario():
        db_url = f"sqlite:///{tmp_path / 'study.sqlite3'}"
        store = Store(db_url)
        models = tuple(m.model_copy(update={"provider_model_id": m.id}) for m in MODELS)
        request = WorkflowRequest.model_validate(
            {
                "prompt": "Compute two independent results and combine them.",
                "planner_model": models[0].id,
                "worker_models": [m.id for m in models],
                "authorize_live": True,
            }
        )
        graph = {
            "nodes": [
                {
                    "key": "keep",
                    "title": "Keep",
                    "task": "KEEP_BRANCH",
                    "depends_on": [],
                    "tier": "small",
                },
                {
                    "key": "fault",
                    "title": "Fault",
                    "task": "FAULT_BRANCH",
                    "depends_on": [],
                    "tier": "small",
                },
                {
                    "key": "join",
                    "title": "Join",
                    "task": "JOIN_BRANCH",
                    "depends_on": ["keep", "fault"],
                    "tier": "small",
                },
            ]
        }
        calls = []
        sibling_saved = asyncio.Event()

        async def handler(req):
            payload = json.loads(req.content)
            prompt = payload["messages"][0]["content"]
            if "Decompose the user request" in prompt:
                calls.append("planner")
                answer = json.dumps(graph)
            elif "FAULT_BRANCH" in prompt:
                calls.append("fault")
                await asyncio.wait_for(sibling_saved.wait(), timeout=2)
                return httpx.Response(200, stream=InterruptedResponse())
            elif "KEEP_BRANCH" in prompt:
                calls.append("keep")
                answer = "1. Compute 7 + 10 = 17.\n2. The verified sibling result is 17."
            else:
                raise AssertionError("Unexpected downstream provider dispatch")
            return httpx.Response(
                200,
                json={
                    "model": payload["model"],
                    "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 20},
                },
            )

        monkeypatch.setattr(
            live_provider,
            "load_connection",
            lambda *_: (
                {"kind": "compatible", "base_url": "https://fixture.invalid/v1"},
                "fixture-key",
            ),
        )
        monkeypatch.setattr(
            live_provider,
            "make_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        job = HostedWorkflow(
            request,
            store,
            tmp_path / "memory",
            pool=models,
            attestation={"attested_on": "fixture"},
        )
        persist = job.persist

        def signal_after_persist():
            persist()
            if "keep" in job.outputs:
                sibling_saved.set()

        monkeypatch.setattr(job, "persist", signal_after_persist)
        result = await job.run()

        assert result["status"] == "halted", result
        assert result["budget"]["usage_status"] == "unknown"
        assert result["budget"]["consumed_tokens"] is None
        assert result["budget"]["reserved_tokens"] > 80
        assert sorted(calls) == ["fault", "keep", "planner"]
        assert next(a for a in job.attempts if a["node"] == "fault")["provider_error"] == (
            "provider_response_or_transport_error"
        )
        reopened = Store(db_url).get(job.id)["result"]["workflow_demo"]
        assert "result is 17" in reopened["outputs"]["keep"]["text"]
        assert "join" not in reopened["outputs"]

    asyncio.run(scenario())

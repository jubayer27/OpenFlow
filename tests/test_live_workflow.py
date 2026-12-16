import asyncio
import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from computeflow.contracts import Usage
from computeflow.live_workflow import HostedWorkflow, WorkflowRequest, parse_graph
from computeflow.provider import ProviderObservation
from computeflow.registry import MODELS
from computeflow.storage import Store


def request(**changes):
    args = {
        "prompt": "Compute two dependent totals.",
        "planner_model": MODELS[0].id,
        "worker_models": [m.id for m in MODELS],
        "authorize_live": True,
    }
    return WorkflowRequest.model_validate(args | changes)


def graph():
    return json.dumps(
        {
            "nodes": [
                {
                    "key": "first",
                    "title": "First result",
                    "task": "Calculate first.",
                    "depends_on": [],
                    "tier": "small",
                },
                {
                    "key": "second",
                    "title": "Second result",
                    "task": "Use first.",
                    "depends_on": ["first"],
                    "tier": "medium",
                },
            ]
        }
    )


def obs(text, known=True, finish="stop"):
    return ProviderObservation(
        text, Usage(input_tokens=20, output_tokens=20) if known else None, finish, None
    )


def test_graph_and_spend_consent_limits():
    assert len(parse_graph(graph())) == 2
    bad = json.loads(graph())
    bad["nodes"][0]["depends_on"] = ["second"]
    with pytest.raises(ValueError):
        parse_graph(json.dumps(bad))
    bad = json.loads(graph())
    bad["nodes"][1]["key"] = "first"
    with pytest.raises(ValueError):
        parse_graph(json.dumps(bad))
    with pytest.raises(ValidationError):
        request(max_cost_usd=Decimal(".01"))
    with pytest.raises(ValidationError):
        request(authorize_live=False)


def test_real_boundary_memory_reservations_and_repairs(tmp_path):
    async def scenario():
        calls = []

        async def transport(model, text, cap):
            calls.append((model.id, text, cap))
            if len(calls) == 1:
                return obs(graph())
            if len(calls) == 2:
                return obs("bare")
            if len(calls) == 3:
                return obs("1. Retain important original result ABC123.\n2. Final result is 17.")
            packet = json.loads(text)
            assert packet["all_ancestor_outputs"][0]["content"]["text"].endswith("17.")
            assert packet["all_ancestor_outputs"][0]["id"] in [
                a["id"] for a in packet["all_ancestor_outputs"]
            ]
            return obs("1. Used original ABC123 and 17.\n2. Final combined result is 34.")

        store = Store("sqlite:///" + str(tmp_path / "db"))
        job = HostedWorkflow(
            request(),
            store,
            tmp_path / "memory",
            pool=MODELS,
            transport=transport,
            attestation={"attested_on": "fixture"},
        )
        result = await job.run()
        assert result["status"] == "completed", result
        assert result["budget"]["model_calls"] == 4
        assert result["budget"]["usage_status"] == "known"
        assert not result["budget"]["violations"]
        assert "ABC123" in result["answer"] and "34." in result["answer"]
        assert len(job.memory.current()) == 0  # Separate schema, not synthetic active pointers.
        assert len(job.outputs) == 2
        assert job.attempts[1]["state"] == "needs_repair"
        assert job.attempts[2]["version"] == 2
        assert store.get(job.id)["result"]["workflow_demo"]["answer"] == result["answer"]

    asyncio.run(scenario())


def test_unknown_usage_stops_and_blocks_next_workflow(tmp_path):
    async def scenario():
        calls = []

        async def transport(model, text, cap):
            calls.append(model.id)
            return obs(None, False)

        store = Store("sqlite:///" + str(tmp_path / "db"))
        kwargs = {"pool": MODELS, "transport": transport, "attestation": {"attested_on": "fixture"}}
        job = HostedWorkflow(request(), store, tmp_path / "memory", **kwargs)
        result = await job.run()
        assert result["status"] == "halted" and result["budget"]["usage_status"] == "unknown"
        assert len(calls) == 1
        assert result["budget"]["consumed_tokens"] is None
        with pytest.raises(ValueError, match="reconciliation"):
            HostedWorkflow(request(), store, tmp_path / "memory", **kwargs)

    asyncio.run(scenario())


def test_wave_halt_waits_for_an_admitted_sibling(tmp_path):
    async def scenario():
        both_started = asyncio.Event()
        allow_success = asyncio.Event()
        nodes = json.loads(graph())
        nodes["nodes"][1]["depends_on"] = []

        async def transport(model, text, cap):
            try:
                node = json.loads(text)["current_subtask"]["key"]
            except (ValueError, KeyError):
                return obs(json.dumps(nodes))
            if node == "first":
                await both_started.wait()
                return obs(None, False)
            both_started.set()
            await allow_success.wait()
            return obs("1. Compute the subtotal.\n2. Final answer is 17.")

        store = Store("sqlite:///" + str(tmp_path / "db"))
        job = HostedWorkflow(
            request(), store, tmp_path / "memory", pool=MODELS, transport=transport,
            attestation={"attested_on": "fixture"},
        )
        running = asyncio.create_task(job.run())
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2)
            for _ in range(15):
                await asyncio.sleep(0)
            assert job.ledger.snapshot().usage_status == "unknown"
            assert not running.done()
        finally:
            allow_success.set()
            result = await asyncio.wait_for(running, timeout=2)
        assert result["status"] == "halted"
        assert result["budget"]["usage_status"] == "unknown"
        assert result["budget"]["model_calls"] == 3
        assert "second" in job.outputs
        assert store.get(job.id)["result"]["workflow_demo"]["budget"] == result["budget"]

    asyncio.run(scenario())


def test_failed_or_truncated_planning_never_dispatches_workers(tmp_path):
    async def scenario():
        calls = []

        async def transport(model, text, cap):
            calls.append(model.id)
            return obs(graph(), finish="length")

        job = HostedWorkflow(
            request(),
            Store("sqlite:///" + str(tmp_path / "db")),
            tmp_path / "memory",
            pool=MODELS,
            transport=transport,
            attestation={"attested_on": "fixture"},
        )
        result = await job.run()
        assert result["stop_reason"] == "planner_truncated_or_empty" and len(calls) == 1
        assert result["answer"] is None

    asyncio.run(scenario())


def test_context_overflow_prevents_dispatch(tmp_path):
    async def scenario():
        calls = []

        async def transport(model, text, cap):
            calls.append(model.id)
            return obs(graph())

        pool = tuple(m.model_copy(update={"context_limit": 32}) for m in MODELS)
        job = HostedWorkflow(
            request(),
            Store("sqlite:///" + str(tmp_path / "db")),
            tmp_path / "memory",
            pool=pool,
            transport=transport,
            attestation={"attested_on": "fixture"},
        )
        result = await job.run()
        assert result["stop_reason"] == "full_context_exceeds_worker_limit"
        assert result["budget"]["model_calls"] == 0 and calls == []

    asyncio.run(scenario())


@pytest.mark.parametrize("provide_metadata", [False, True])
def test_function_sample_bundle_assembles_without_an_extra_call(tmp_path, provide_metadata):
    async def scenario():
        metadata = {"service": "Ledger", "owner": "Ops", "version": "v1.3"}
        first_node = [
            {"key": "metadata", "title": "Metadata", "task": "Extract metadata.", "depends_on": [], "tier": "small"},
        ] if not provide_metadata else []
        plan = json.dumps({"nodes": [
            *first_node,
            {"key": "sample", "title": "Sample", "task": "Evaluate integer.", "depends_on": [], "tier": "small"},
        ]})
        calls = []

        async def transport(model, text, cap):
            try:
                key = json.loads(text)["current_subtask"]["key"]
            except (ValueError, KeyError):
                key = "planner"
            calls.append(key)
            return obs({
                "planner": plan,
                "metadata": json.dumps(metadata),
                "sample": "Result.\n#### -7",
            }[key])

        job = HostedWorkflow(
            request(
                function_sample_bundle="sample_fee",
                function_sample_metadata=metadata if provide_metadata else None,
            ),
            Store(f"sqlite:///{tmp_path / 'bundle.db'}"),
            tmp_path / "memory", pool=MODELS, transport=transport,
            attestation={"attested_on": "fixture"},
        )
        result = await job.run()
        assert result["status"] == "completed"
        assert result["combination"] == "deterministic_function_sample_json"
        assert json.loads(result["answer"]) == {
            **metadata,
            "function_name": "sample_fee", "sample_output": -7,
        }
        expected_calls = ["planner", "sample"] if provide_metadata else ["metadata", "planner", "sample"]
        assert sorted(calls) == expected_calls
        assert result["budget"]["model_calls"] == len(expected_calls)

    asyncio.run(scenario())

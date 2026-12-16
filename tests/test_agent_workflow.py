import asyncio
import json
import stat

import pytest

from computeflow.agent_workflow import AgentNode, AgentWorkflow, compile_agent_graph, ordered_nodes
from computeflow.contracts import ComputeBudget, Usage
from computeflow.planner import estimate_tokens
from computeflow.provider import ProviderObservation
from computeflow.registry import MODELS
from computeflow.storage import Store


class Workers:
    def __init__(self, fail_once=None, unknown=False):
        self.calls = []
        self.fail_once = fail_once
        self.unknown = unknown
        self.before = None

    async def generate(self, prompt, max_output_tokens, *, model_id, expected_format, attempt):
        if self.before:
            self.before()
        packet = json.loads(prompt)
        self.calls.append((packet, model_id))
        node = packet["node"]["node_id"]
        answer = (
            "{bad"
            if node == self.fail_once and attempt == 1
            else json.dumps(
                {
                    "node": node,
                    "version": attempt,
                    "marker": node + "-unique-output-" + str(attempt),
                }
            )
        )
        return ProviderObservation(
            answer,
            None
            if self.unknown
            else Usage(input_tokens=estimate_tokens(prompt), output_tokens=estimate_tokens(answer)),
            "stop",
        )


def graph():
    return (
        AgentNode(node_id="a", task="Extract facts", expected_format="json"),
        AgentNode(node_id="b", task="Extract other facts", expected_format="json"),
        AgentNode(node_id="c", task="Join facts", depends_on=("a", "b"), expected_format="json"),
        AgentNode(node_id="d", task="Format all facts", depends_on=("c",), expected_format="json"),
    )


def runner(tmp_path, provider=None, nodes=None, **kwargs):
    return AgentWorkflow(
        "Original full request: keep all outputs.",
        nodes or graph(),
        kwargs.pop(
            "budget",
            ComputeBudget(
                max_model_calls=12,
                max_total_tokens=100_000,
                max_verification_calls=12,
                max_latency_ms=None,
            ),
        ),
        MODELS,
        Store(f"sqlite:///{tmp_path / 'accounting.db'}"),
        tmp_path / "memory",
        provider=provider or Workers(),
        **kwargs,
    )


def test_branch_join_receives_all_ancestors_and_retains_every_output(tmp_path):
    workers = Workers()
    job = runner(tmp_path, workers)
    workers.before = lambda: assert_reserved(job, len(workers.calls) + 1)
    result = asyncio.run(job.run())
    assert result["status"] == "completed"
    assert len(workers.calls) == 4
    join_packet = workers.calls[2][0]
    assert {a["node_id"] for a in join_packet["parent_artifacts"]} == {"a", "b"}
    final_packet = workers.calls[3][0]
    assert {a["node_id"] for a in final_packet["parent_artifacts"]} == {"a", "b", "c"}
    assert not workers.calls[1][0]["parent_artifacts"]
    for node in "abcd":
        assert node + "-unique-output-1" in result["answer"]
    assert result["budget"]["model_calls"] == 4
    assert result["budget"]["verification_calls"] == 4
    assert not result["budget"]["violations"]
    events = str(job.store.events(job.request_id))
    assert "unique-output" not in events and "Original full request" not in events
    assert stat.S_IMODE(job.memory.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(job.memory.directory.stat().st_mode) == 0o700


def assert_reserved(job, calls):
    assert job.ledger.snapshot().model_calls == calls
    assert job.ledger.snapshot().verification_calls == calls


def test_repair_only_failed_node_preserves_parent_and_retries_with_previous_output(tmp_path):
    workers = Workers(fail_once="c")
    job = runner(tmp_path, workers)
    result = asyncio.run(job.run())
    assert result["status"] == "completed"
    assert [p["node"]["node_id"] for p, _ in workers.calls] == ["a", "b", "c", "c", "d"]
    repaired, model_id = workers.calls[3]
    assert repaired["previous_attempt"]["artifact"]["content"]["text"] == "{bad"
    assert model_id == "mock-large"
    assert len(repaired["parent_artifacts"]) == 2
    assert job.memory.attempts("c") == 2
    assert result["artifacts"][2]["version"] == 2


def test_restart_reuses_verified_outputs_and_repair_invalidates_descendants_only(tmp_path):
    first = runner(tmp_path)
    completed = asyncio.run(first.run())
    old = {a["node_id"]: a["id"] for a in completed["artifacts"]}
    workers = Workers()
    resumed = runner(tmp_path, workers)
    result = asyncio.run(resumed.run())
    assert result["status"] == "completed" and not workers.calls
    repaired = asyncio.run(resumed.run(repair_node="a"))
    assert repaired["status"] == "completed"
    assert [p["node"]["node_id"] for p, _ in workers.calls] == ["a", "c", "d"]
    new = {a["node_id"]: a["id"] for a in repaired["artifacts"]}
    assert old["b"] == new["b"]
    assert all(old[n] != new[n] for n in "acd")
    for identifier in old.values():
        assert resumed.memory.get(identifier)["content"]["text"]
    assert "a-unique-output-2" in workers.calls[1][0]["parent_artifacts"][0]["content"]["text"]
    assert "a-unique-output-1" not in repaired["answer"]


def test_unknown_usage_stops_all_following_dispatch_and_resume(tmp_path):
    workers = Workers(unknown=True)
    job = runner(tmp_path, workers)
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "usage_unreconciled"
    assert not result["answer"] and len(workers.calls) == 1
    resumed = runner(tmp_path, workers)
    assert asyncio.run(resumed.run())["stop_reason"] == "usage_unreconciled"
    assert len(workers.calls) == 1


def test_context_overflow_never_truncates_or_dispatches(tmp_path):
    workers = Workers()
    job = runner(tmp_path, workers, nodes=(AgentNode(node_id="a", task="x" * 100_000),))
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "context_or_budget_infeasible_no_truncation"
    assert not workers.calls


@pytest.mark.parametrize(
    "budget,reason",
    [
        (ComputeBudget(max_model_calls=0), "context_or_budget_infeasible_no_truncation"),
        (ComputeBudget(max_verification_calls=0), "verification_budget_exhausted"),
        (ComputeBudget(max_latency_ms=0), "deadline_exceeded"),
    ],
)
def test_admission_stops_before_dispatch(tmp_path, budget, reason):
    workers = Workers()
    result = asyncio.run(runner(tmp_path, workers, budget=budget).run())
    assert result["stop_reason"] == reason and not workers.calls


def test_cycle_and_unknown_dependencies_rejected():
    with pytest.raises(ValueError, match="cycle"):
        ordered_nodes(
            (
                AgentNode(node_id="a", task="a", depends_on=("b",)),
                AgentNode(node_id="b", task="b", depends_on=("a",)),
            )
        )
    with pytest.raises(ValueError, match="references"):
        ordered_nodes((AgentNode(node_id="a", task="a", depends_on=("missing",)),))
    ordered = ordered_nodes(tuple(reversed(graph())))
    assert [n.node_id for n in ordered] == list("abcd")


def test_persisted_contract_and_memory_integrity(tmp_path):
    job = runner(tmp_path)
    result = asyncio.run(job.run())
    with pytest.raises(ValueError, match="contract"):
        runner(tmp_path, max_repairs=2)
    identifier = result["artifacts"][0]["id"]
    with job.memory.connect() as db:
        db.execute("UPDATE artifacts SET body=? WHERE id=?", ("corrupt", identifier))
    with pytest.raises(ValueError, match="corrupted"):
        asyncio.run(job.run())


def test_decomposition_and_python_ast_scope(tmp_path):
    nodes, source = compile_agent_graph("Extract the facts; calculate the sum; format the result")
    assert source == "rule_fallback" and len(nodes) >= 2
    job = runner(tmp_path)
    ok, _ = job.verify(
        AgentNode(node_id="code", task="write Python", verifier="python_ast"),
        ProviderObservation("This is prose\nnot valid Python", None, "stop"),
    )
    assert not ok


def test_failed_node_exhausts_repair_without_running_children(tmp_path):
    class InvalidWorkers(Workers):
        async def generate(self, prompt, max_output_tokens, **kwargs):
            observation = await super().generate(prompt, max_output_tokens, **kwargs)
            return ProviderObservation("{always-invalid", observation.usage, "stop")

    workers = InvalidWorkers()
    job = runner(
        tmp_path,
        workers,
        nodes=(
            AgentNode(node_id="a", task="Extract", expected_format="json"),
            AgentNode(node_id="b", task="Join", depends_on=("a",), expected_format="json"),
        ),
    )
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "node_attempt_limit"
    assert len(workers.calls) == 2
    assert not result["artifacts"] and result["answer"] is None


def test_provider_exception_and_interrupted_reservation_are_not_replayed(tmp_path):
    class BrokenWorkers(Workers):
        async def generate(self, *args, **kwargs):
            self.calls.append("called")
            raise RuntimeError("SECRET_NOT_FOR_TRACE")

    workers = BrokenWorkers()
    job = runner(tmp_path, workers)
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "provider_failure_usage_unknown"
    assert result["budget"]["usage_status"] == "unknown"
    assert "SECRET_NOT_FOR_TRACE" not in str(job.store.events(job.request_id))
    assert asyncio.run(job.run())["stop_reason"] == "usage_unreconciled"
    assert len(workers.calls) == 1


def test_atomic_pending_call_recovered_as_unknown(tmp_path):
    from computeflow.planner import plan, profile

    job = runner(tmp_path)
    pending = plan(profile("hello"), job.budget, MODELS)
    assert job.ledger.reserve("interrupted", pending)
    resumed = runner(tmp_path)
    assert asyncio.run(resumed.run())["stop_reason"] == "usage_unreconciled"
    assert not resumed.provider.calls


def test_expired_inflight_call_and_exclusive_lock(tmp_path):
    class SlowWorkers(Workers):
        async def generate(self, *args, **kwargs):
            await asyncio.sleep(1)
            return await super().generate(*args, **kwargs)

    job = runner(tmp_path, SlowWorkers())
    job.deadline = __import__("time").time() + 0.02
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "provider_failure_usage_unknown"
    assert result["budget"]["usage_status"] == "unknown"
    with job.memory.exclusive(), pytest.raises(ValueError, match="already executing"):
        asyncio.run(job.run())


def test_no_forgetting_when_large_parent_exceeds_child_context(tmp_path):
    class LongWorkers(Workers):
        async def generate(self, prompt, max_output_tokens, **kwargs):
            packet = json.loads(prompt)
            if packet["node"]["node_id"] == "a":
                self.calls.append((packet, kwargs["model_id"]))
                answer = json.dumps({"entire_payload": "UNIQUE" * 400})
                return ProviderObservation(
                    answer,
                    Usage(
                        input_tokens=estimate_tokens(prompt), output_tokens=estimate_tokens(answer)
                    ),
                    "stop",
                )
            return await super().generate(prompt, max_output_tokens, **kwargs)

    workers = LongWorkers()
    nodes = (
        AgentNode(
            node_id="a",
            task="Extract",
            expected_format="json",
            output_tokens=2048,
            model_pool=("mock-medium",),
        ),
        AgentNode(
            node_id="b",
            task="Join",
            depends_on=("a",),
            expected_format="json",
            model_pool=("mock-small",),
        ),
    )
    small = MODELS[0].model_copy(update={"context_limit": 650})
    job = AgentWorkflow(
        "Original request.",
        nodes,
        ComputeBudget(
            max_model_calls=5, max_total_tokens=20000, max_verification_calls=5, max_latency_ms=None
        ),
        (small, MODELS[1], MODELS[2]),
        Store(f"sqlite:///{tmp_path / 'accounting.db'}"),
        tmp_path / "memory",
        provider=workers,
    )
    result = asyncio.run(job.run())
    assert result["stop_reason"] == "context_or_budget_infeasible_no_truncation"
    assert len(workers.calls) == 1
    assert "UNIQUE" * 400 in result["artifacts"][0]["content"]["text"]
    assert result["answer"] is None


def test_bounded_decomposer_does_not_drop_overflow_clauses():
    prompt = "; ".join(["extract facts"] * 17)
    with pytest.raises(ValueError, match="Too many clauses"):
        compile_agent_graph(prompt)


def test_failed_dependency_receipts_and_live_worker_rejection(tmp_path):
    workers = Workers(unknown=True)
    job = runner(tmp_path, workers)
    result = asyncio.run(job.run())
    assert result["node_states"]["a"] == "failed"
    assert result["node_states"]["c"] == "blocked"
    assert result["node_states"]["b"] == "pending"
    with pytest.raises(ValueError, match="synthetic workers only"):
        AgentWorkflow(
            "request",
            graph(),
            job.budget,
            (MODELS[0].model_copy(update={"synthetic": False}),),
            job.store,
            tmp_path / "live-memory",
        )

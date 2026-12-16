"""Flow-visualizer trace contract: BARD-SR chat turns emit node-tagged, prompt-free events."""
import json

from computeflow.api import get_store
from tests.test_chat_idempotency import client as chat_client

client = chat_client

SECRET = "zebra-quartz-7741"


def test_bard_sr_chat_turn_emits_flow_events_without_content(client):
    cid = client.post("/v1/conversations").json()["id"]
    prompt = (
        f"Summarize the release note about {SECRET} in two sentences "
        "and then calculate 12 * 5 + 3 step by step."
    )
    response = client.post(f"/v1/conversations/{cid}/turns", json={
        "turn_id": "flow-turn", "revision": 0, "content": prompt, "max_tokens": 2048,
        "computeflow": {"mode": "mock", "policy": "bard-sr-v1", "max_model_calls": 4},
    })
    assert response.status_code == 200, response.text
    turn = response.json()["turns"][-1]
    events = get_store().events(turn["request_id"])
    types = [e["event_type"] for e in events]

    allocated = next(e["payload"] for e in events if e["event_type"] == "bard_sr_allocated")
    node_ids = [n["node_id"] for n in allocated["nodes"]]
    assert len(node_ids) >= 2, allocated

    dispatched = [e["payload"].get("node_id") for e in events if e["event_type"] == "dispatch_started"]
    assert dispatched and all(d in node_ids for d in dispatched)
    verified = [e["payload"] for e in events if e["event_type"] == "subtask_verified"]
    assert verified and {v["node_id"] for v in verified} <= set(node_ids)
    assert all({"state", "confidence", "attempt", "model_id"} <= set(v) for v in verified)
    assert "subtask_resolved" in types and types[-1] == "finished"

    # Traces stay prompt-free and answer-free: neither user text nor sub-task text leaks.
    for e in events:
        if e["event_type"] == "policy_snapshot":
            continue
        assert SECRET not in json.dumps(e["payload"]), e["event_type"]

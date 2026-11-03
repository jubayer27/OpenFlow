"""Local single-owner conversations. Database claims precede any model dispatch."""
import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from computeflow.contracts import (
    ChatCompletionRequest,
    ChatComputeOptions,
    ChatMessage,
    context_text,
)
from computeflow.storage import ChatIdempotencyRow, ConversationRow, RequestRow, Store


class TurnInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    revision: int = Field(ge=0)
    content: str = Field(min_length=1, max_length=16000)
    model: str = "computeflow/auto"
    max_tokens: int = Field(default=512, ge=1, le=32768)
    computeflow: ChatComputeOptions = Field(default_factory=ChatComputeOptions)


def key_for(conversation: str, turn: str) -> str:
    return "conversation-" + hashlib.sha256(f"{conversation}:{turn}".encode()).hexdigest()


def create(store: Store) -> dict:
    with Session(store.engine) as session:
        row = ConversationRow(id=str(uuid4()), revision=0, data_json='{"turns":[]}',
                              created_at=datetime.now(UTC).isoformat())
        session.add(row)
        session.commit()
        return {"id": row.id, "revision": 0, "turns": [], "created_at": row.created_at}


def listing(store: Store) -> list[dict]:
    with Session(store.engine) as session:
        return [{"id": r.id, "revision": r.revision, "created_at": r.created_at}
                for r in session.scalars(select(ConversationRow).order_by(
                    ConversationRow.created_at.desc()).limit(100))]


def get(store: Store, conversation: str) -> dict:
    with Session(store.engine) as session:
        row = session.get(ConversationRow, conversation)
        if row is None:
            raise HTTPException(404, "Conversation not found")
        data = json.loads(row.data_json)
        for turn in data["turns"]:
            claim = session.get(ChatIdempotencyRow, hashlib.sha256(
                key_for(conversation, turn["id"]).encode()).hexdigest())
            turn["request_id"] = claim.request_id if claim else None
            record = session.get(RequestRow, claim.request_id) if claim and claim.request_id else None
            turn["status"] = record.status if record else "pending_or_interrupted"
            turn["result"] = json.loads(record.result_json) if record and record.result_json else None
        return {"id": row.id, "revision": row.revision, "created_at": row.created_at, **data}


def prepare(store: Store, conversation: str, request: TurnInput, validate=None) -> ChatCompletionRequest:
    current = get(store, conversation)
    fingerprint = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
    for turn in current["turns"]:
        if turn["id"] == request.turn_id:
            if turn["fingerprint"] != fingerprint:
                raise HTTPException(409, "Turn ID belongs to different content or settings")
            return ChatCompletionRequest.model_validate(turn["body"])
    if current["revision"] != request.revision:
        raise HTTPException(409, "Conversation changed; reload before sending")
    if any(not turn["result"] for turn in current["turns"]):
        raise HTTPException(409, "Previous turn pending or interrupted; inspect or retry its original ID")
    if len(current["turns"]) >= 100:
        raise HTTPException(422, "Conversation limit reached; start a new conversation")
    # Retain whole successful pairs only, newest first; never orphan an assistant
    # role. Failed/uncertain answers are visible in history but not sent onward.
    pairs = [[ChatMessage(role="user", content=t["content"]),
              ChatMessage(role="assistant", content=t["result"]["answer"])]
             for t in current["turns"] if t["result"]["status"] == "completed"
             and t["result"].get("answer")]
    messages = [ChatMessage(role="user", content=request.content)]
    kept = 0
    for pair in reversed(pairs):
        proposed = pair + messages
        if len(proposed) > 25 or len(context_text(proposed).encode()) > 24000:
            break
        messages = proposed
        kept += 1
    if len(context_text(messages).encode()) > 24000:
        raise HTTPException(422, "Message exceeds the 24000-byte context limit")
    body = ChatCompletionRequest(model=request.model, messages=messages,
                                 max_tokens=request.max_tokens, computeflow=request.computeflow)
    if body.computeflow.mode == "live" and body.computeflow.max_cost_usd is None:
        raise HTTPException(422, "Live turns require an explicit per-turn USD cap")
    if validate is not None:
        validate(body)
    # Freeze exact context and settings before submission. Compare-and-swap across
    # stores prevents two writers from appending at the same revision.
    turns = [{k: v for k, v in t.items() if k not in {"request_id", "status", "result"}}
             for t in current["turns"]]
    turns.append({"id": request.turn_id, "content": request.content, "fingerprint": fingerprint,
                  "body": body.model_dump(mode="json"), "omitted_turns": len(current["turns"]) - kept})
    with Session(store.engine) as session:
        changed = session.execute(update(ConversationRow).where(
            ConversationRow.id == conversation, ConversationRow.revision == request.revision
        ).values(revision=request.revision + 1, data_json=json.dumps({"turns": turns})))
        if changed.rowcount != 1:
            session.rollback()
            raise HTTPException(409, "Conversation changed; reload before sending")
        session.commit()
    return body


def delete(store: Store, conversation: str) -> dict:
    current = get(store, conversation)
    if any(not turn["result"] for turn in current["turns"]):
        raise HTTPException(409, "Resolve pending turns before deleting conversation content")
    with Session(store.engine) as session:
        row = session.get(ConversationRow, conversation)
        if row is None or row.revision != current["revision"]:
            raise HTTPException(409, "Conversation changed; reload before deletion")
        # Acquire a write lock via CAS before redaction; reject concurrent append.
        changed = session.execute(update(ConversationRow).where(
            ConversationRow.id == conversation, ConversationRow.revision == current["revision"]
        ).values(revision=current["revision"] + 1))
        if changed.rowcount != 1:
            raise HTTPException(409, "Conversation changed")
        for turn in current["turns"]:
            claim = session.get(ChatIdempotencyRow, hashlib.sha256(
                key_for(conversation, turn["id"]).encode()).hexdigest())
            record = session.get(RequestRow, turn["request_id"])
            result = json.loads(record.result_json)
            result["answer"] = None
            record.result_json = json.dumps(result)
            if claim and claim.response_json:
                response = json.loads(claim.response_json)
                response["choices"][0]["message"]["content"] = ""
                claim.response_json = json.dumps(response)
        session.delete(row)
        session.commit()
    return {"deleted": True, "accounting_retained": True,
            "notice": "Content removed from active records. Backups and SQLite free pages may retain copies."}

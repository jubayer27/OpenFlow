"""Remove everything the owner wrote or received, and keep the accounting."""

import json
import re
import shutil
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from computeflow.contracts import ExecuteResult
from computeflow.live_workflow import WorkflowService
from computeflow.storage import (
    ChatIdempotencyRow,
    ConversationRow,
    ExperimentItemRow,
    RequestRow,
    Store,
)

ACTIVE = ("queued", "planning", "executing")
# Kept by name, so a result field added later is removed unless someone decides otherwise.
_ACCOUNTING_FIELDS = frozenset(ExecuteResult.model_fields) - {"answer", "tool_calls"}
_REASON_CODE = re.compile(r"[A-Za-z0-9_:.-]{1,160}")


class WorkInProgress(RuntimeError):
    """Something is still running, so its result would be written after the deletion."""


def _accounting_only(result: dict) -> dict:
    kept = {key: value for key, value in result.items() if key in _ACCOUNTING_FIELDS}
    if not _REASON_CODE.fullmatch(str(kept.get("stop_reason", ""))):
        kept["stop_reason"] = "content_deleted"
    return {**kept, "answer": None}


def _without_reply(response: dict) -> dict:
    for choice in response.get("choices") or []:
        choice["message"] = {"role": "assistant", "content": ""}
    return response


def _delete_workflow_files(workflows: WorkflowService) -> int:
    removed = 0
    for path in workflows.base.iterdir() if workflows.base.is_dir() else ():
        try:
            UUID(path.name)
        except ValueError:
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
            removed += 1
    return removed


def delete_all(store: Store, workflows: WorkflowService) -> dict:
    """Delete chats, tasks, answers and workflow files. Costs, holds and settings stay."""
    if any(not task.done() for task in workflows.tasks.values()):
        raise WorkInProgress("Wait for running work to finish, or stop it, then try again")
    with Session(store.engine) as session:
        # The write comes first so that no new request can start inside this transaction.
        conversations = session.execute(delete(ConversationRow)).rowcount
        if session.scalar(select(RequestRow.id).where(RequestRow.status.in_(ACTIVE)).limit(1)):
            raise WorkInProgress("Wait for running work to finish, or stop it, then try again")
        # Experiments use built-in demo tasks, not the owner's text.
        demo = {
            json.loads(payload).get("request_id")
            for payload in session.scalars(select(ExperimentItemRow.payload_json))
        }
        results = 0
        for row in session.scalars(select(RequestRow).where(RequestRow.result_json.is_not(None))):
            if row.id not in demo:
                row.result_json = json.dumps(_accounting_only(json.loads(row.result_json)))
                results += 1
        for claim in session.scalars(
            select(ChatIdempotencyRow).where(ChatIdempotencyRow.response_json.is_not(None))
        ):
            claim.response_json = json.dumps(_without_reply(json.loads(claim.response_json)))
        session.commit()
    workflows.jobs.clear()
    workflows.tasks.clear()
    workflow_files = _delete_workflow_files(workflows)
    return {
        "deleted": True,
        "conversations": conversations,
        "results": results,
        "workflow_runs": workflow_files,
        "accounting_retained": True,
        "compacted": _compact(store),
        "notice": "Backups and files you saved in your workspace are not changed.",
    }


def _compact(store: Store) -> bool:
    """Empty the write-ahead log, which can still hold the old pages."""
    if store.engine.dialect.name != "sqlite":
        return False
    try:
        with store.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM")
            busy = conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").first()
    except OperationalError:
        return False
    return busy is not None and busy[0] == 0

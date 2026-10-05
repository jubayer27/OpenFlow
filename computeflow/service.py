"""One-process bounded asynchronous request scheduling."""

import asyncio
import time

from computeflow.contracts import ExecuteRequest, ExecuteResult
from computeflow.controller import create_request, execute
from computeflow.planner import profile
from computeflow.storage import Store


class RequestService:
    def __init__(self, store: Store):
        self.store = store
        self.tasks: dict[str, asyncio.Task] = {}
        self.semaphore = asyncio.Semaphore(4)

    def submit(self, request: ExecuteRequest) -> tuple[str, asyncio.Task]:
        if len(self.tasks) >= 32:
            raise RuntimeError("Request queue is full")
        request_id = create_request(request, self.store)
        started = time.monotonic()
        task = asyncio.create_task(self._run(request_id, request, started))
        self.tasks[request_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(request_id, None))
        return request_id, task

    async def _run(self, request_id: str, request: ExecuteRequest, started: float) -> ExecuteResult:
        try:
            async with self.semaphore:
                return await execute(request, self.store, request_id, started)
        except asyncio.CancelledError:
            result = ExecuteResult(
                request_id=request_id,
                trace_id=request_id,
                status="cancelled",
                stop_reason="cancelled_before_dispatch",
                profile=profile(request.prompt),
                budget={"model_calls": 0, "usage_status": "known"},
            )
            self.store.event(
                request_id, "finished", {"status": "cancelled", "stop_reason": result.stop_reason}
            )
            self.store.finish(request_id, "cancelled", result.model_dump_json())
            return result

    def cancel(self, request_id: str) -> bool:
        task = self.tasks.get(request_id)
        if task is None:
            return False
        self.store.event(request_id, "cancel_requested", {"remote_cancellation_confirmed": False})
        task.cancel()
        return True

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

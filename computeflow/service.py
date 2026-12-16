"""One-process bounded asynchronous request scheduling."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict

from computeflow.contracts import ExecuteRequest, ExecuteResult, Usage
from computeflow.controller import create_request, execute
from computeflow.durable_ledger import DurableBudgetLedger
from computeflow.planner import profile
from computeflow.storage import Store

logger = logging.getLogger(__name__)


class RequestService:
    def __init__(self, store: Store):
        self.store = store
        self.tasks: dict[str, asyncio.Task] = {}
        self.semaphore = asyncio.Semaphore(4)
        self.started: set[str] = set()
        self.cancelled: set[str] = set()

    def submit(
        self,
        request: ExecuteRequest,
        initial_output_allowance: int | None = None,
        *,
        stream: bool = False,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> tuple[str, asyncio.Task]:
        if len(self.tasks) >= 32:
            raise RuntimeError("Request queue is full")
        request_id = create_request(request, self.store)
        started = time.monotonic()
        task = asyncio.create_task(
            self._run(
                request_id,
                request,
                started,
                initial_output_allowance,
                stream=stream,
                on_delta=on_delta,
            )
        )
        self.tasks[request_id] = task
        task.add_done_callback(lambda completed: self._completed(request_id, completed))
        return request_id, task

    def _completed(self, request_id: str, task: asyncio.Task) -> None:
        self.tasks.pop(request_id, None)
        if not task.cancelled() and task.exception() is not None:
            # Consume failed background tasks without printing sensitive exception contents.
            logger.error("Request worker could not persist a terminal result: %s", request_id)

    async def _run(
        self,
        request_id: str,
        request: ExecuteRequest,
        started: float,
        initial_output_allowance: int | None = None,
        *,
        stream: bool = False,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ExecuteResult:
        self.started.add(request_id)
        try:
            if request_id in self.cancelled:
                raise asyncio.CancelledError
            async with self.semaphore:
                extra: dict[str, object] = {}
                if stream:
                    extra["stream"] = True
                if on_delta is not None:
                    extra["on_delta"] = on_delta
                return await execute(
                    request,
                    self.store,
                    request_id,
                    started,
                    initial_output_allowance=initial_output_allowance,
                    **extra,
                )
        except asyncio.CancelledError:
            return self._terminal(request_id, request, started, "cancelled")
        except Exception:  # noqa: BLE001 - persist safe failure, never exception text or secrets.
            return self._terminal(request_id, request, started, "failed")
        finally:
            self.started.discard(request_id)
            self.cancelled.discard(request_id)

    def _terminal(
        self, request_id: str, request: ExecuteRequest, started: float, status: str
    ) -> ExecuteResult:
        ledger = DurableBudgetLedger(request.constraints, self.store, request_id)
        ledger.mark_interrupted()
        snapshot = ledger.snapshot()
        unknown = snapshot.usage_status == "unknown"
        reason = "internal_error" if status == "failed" else (
            "cancelled_before_dispatch" if snapshot.model_calls == 0 else "cancelled"
        )
        if unknown:
            reason = "internal_error_usage_unknown" if status == "failed" else "cancelled_usage_unknown"
        result = ExecuteResult(
            request_id=request_id,
            trace_id=request_id,
            status=status,
            stop_reason=reason,
            profile=profile(request.prompt),
            budget=asdict(snapshot),
            cost_micro_usd=snapshot.consumed_micro_usd,
            usage=Usage(input_tokens=0, output_tokens=0) if snapshot.model_calls == 0 else None,
            elapsed_ms=round((time.monotonic() - started) * 1000, 2),
            synthetic=request.execution_mode == "mock",
            cost_basis="unknown" if unknown else "no_dispatch" if snapshot.model_calls == 0
            else "user_price_estimate",
        )
        self.store.event(
            request_id, "finished", {"status": status, "stop_reason": result.stop_reason}
        )
        self.store.finish(request_id, status, result.model_dump_json())
        return result

    def cancel(self, request_id: str) -> bool:
        task = self.tasks.get(request_id)
        if task is None or task.done():
            return False
        self.store.event(request_id, "cancel_requested", {"remote_cancellation_confirmed": False})
        self.cancelled.add(request_id)
        # Cancelling before the coroutine starts skips its exception/finally handlers.
        # Let it start and persist the terminal result without dispatch instead.
        if request_id in self.started:
            task.cancel()
        return True

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for request_id in list(self.tasks):
            self.cancel(request_id)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

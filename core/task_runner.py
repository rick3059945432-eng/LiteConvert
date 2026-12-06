"""Asynchronous background task runner for conversion jobs."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from core.engine_base import BaseEngine, ConversionResult, ConversionTask


ItemProgressCallback = Callable[[str, float, str], None]
ItemDoneCallback = Callable[[str, ConversionResult], None]


@dataclass
class QueuedJob:
    """A queued conversion job bound to a UI item identifier."""

    item_id: str
    engine: BaseEngine
    task: ConversionTask


class TaskRunner:
    """Executes conversion jobs in a background worker pool."""

    def __init__(self, max_workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="liteconvert")
        self._futures: list[Future[None]] = []
        self._cancelled = False

    def reset_cancel(self) -> None:
        """Clear cancellation flag before starting a new batch."""
        self._cancelled = False

    def cancel_pending(self) -> None:
        """Cancel queued jobs that have not started yet."""
        self._cancelled = True
        for fut in self._futures:
            fut.cancel()
        self._futures.clear()

    def submit(
        self,
        job: QueuedJob,
        on_progress: ItemProgressCallback | None = None,
        on_done: ItemDoneCallback | None = None,
    ) -> Future[None]:
        """Submit a QueuedJob to run asynchronously."""

        def _run() -> None:
            if self._cancelled:
                if on_done:
                    on_done(
                        job.item_id,
                        ConversionResult(
                            success=False,
                            message="Cancelled before start.",
                            engine_id=job.engine.engine_id,
                        ),
                    )
                return

            def _progress(pct: float, msg: str) -> None:
                if on_progress:
                    on_progress(job.item_id, pct, msg)

            try:
                result = job.engine.convert(job.task, on_progress=_progress)
            except Exception as exc:  # noqa: BLE001
                result = ConversionResult(
                    success=False,
                    message=f"Unexpected error: {exc}",
                    engine_id=job.engine.engine_id,
                )

            if on_done:
                on_done(job.item_id, result)

        future = self._executor.submit(_run)
        self._futures.append(future)
        return future

    def shutdown(self) -> None:
        """Shutdown worker threads gracefully."""
        self._executor.shutdown(wait=False, cancel_futures=True)

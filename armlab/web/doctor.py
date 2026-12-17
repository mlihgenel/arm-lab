"""On-demand installation checks. The ASGI loop owns the cache, not the control worker."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable

from starlette.concurrency import run_in_threadpool

log = logging.getLogger(__name__)
DOCTOR_CACHE_S = 30.0


class DoctorCache:
    def __init__(self, provider: Callable[[], dict], *, clock=time.monotonic) -> None:
        self._provider = provider
        self._clock = clock
        self._checked_at: float | None = None
        self._report: dict | None = None
        self._error: str | None = None
        self._task: asyncio.Task | None = None

    def snapshot(self) -> dict:
        age = None if self._checked_at is None else max(0.0, self._clock() - self._checked_at)
        return {
            "report": self._report,
            "age_s": age,
            "retry_after_s": 0 if age is None else math.ceil(max(0.0, DOCTOR_CACHE_S - age)),
            "error": self._error,
        }

    async def _collect(self) -> None:
        try:
            self._report = await run_in_threadpool(self._provider)
            self._error = None
        except Exception as exc:  # noqa: BLE001 - a failed check must leave the agent usable
            log.warning("installation checks failed: %s", type(exc).__name__)
            self._report = None
            self._error = "Installation checks could not finish. Check the agent log."
        finally:
            self._checked_at = self._clock()

    async def run(self) -> dict:
        # No await between inspecting the cache and creating the task. Every concurrent caller
        # joins the same work, and cancelling a single request cannot cancel the shared check.
        if self._task is None or self._task.done():
            if self.snapshot()["retry_after_s"] == 0:
                self._task = asyncio.create_task(self._collect())
        if self._task is not None and not self._task.done():
            await asyncio.shield(self._task)
        return self.snapshot()

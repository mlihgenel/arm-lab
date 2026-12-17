"""On-demand doctor checks share one off-loop, rate-limited result."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from armlab.web import app as webapp
from armlab.web.doctor import DOCTOR_CACHE_S, DoctorCache
from tests.test_web_app import FakeWorker

REPORT = {"ok": True, "failed": 0, "warnings": 0, "checks": []}


def test_doctor_cache_expires_and_also_limits_failures():
    clock = [0.0]
    calls = []

    def provider():
        calls.append(threading.get_ident())
        if len(calls) == 2:
            raise RuntimeError("sensitive diagnostic error")
        return REPORT

    async def exercise():
        cache = DoctorCache(provider, clock=lambda: clock[0])
        assert cache.snapshot()["report"] is None and not calls
        initial = await cache.run()
        assert initial["report"] == REPORT and initial["retry_after_s"] == DOCTOR_CACHE_S
        assert calls[0] != threading.get_ident()
        clock[0] = DOCTOR_CACHE_S - 0.5
        assert (await cache.run())["report"] == REPORT and len(calls) == 1
        clock[0] = DOCTOR_CACHE_S
        failure = await cache.run()
        assert failure["report"] is None and "sensitive" not in failure["error"]
        assert failure["retry_after_s"] == DOCTOR_CACHE_S
        assert await cache.run() == failure and len(calls) == 2
        clock[0] += DOCTOR_CACHE_S
        assert (await cache.run())["report"] == REPORT and len(calls) == 3

    asyncio.run(exercise())


def test_doctor_requests_share_one_check_and_do_not_block_status_or_estop():
    worker = FakeWorker()
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def provider():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return REPORT

    app = webapp.create_app(worker, sessions=None, doctor_report=provider)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/doctor").json()["report"] is None
        assert calls == []
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(client.post, "/api/doctor")
            try:
                assert entered.wait(2)
                second = pool.submit(client.post, "/api/doctor")
                started = time.monotonic()
                status = client.get("/api/status")
                assert status.json()["type"] == "status"
                assert client.post("/api/estop").json()["type"] == "ack"
                assert time.monotonic() - started < 1.0
                assert not release.is_set() and not first.done()
                assert client.get("/api/doctor").json()["report"] is None
            finally:
                release.set()
            assert first.result(timeout=3).json()["report"] == REPORT
            assert second.result(timeout=3).json()["report"] == REPORT
        assert calls == [True]
        assert client.get("/api/doctor").headers["cache-control"] == "no-store"
        assert client.post("/api/doctor").json()["report"] == REPORT
        assert calls == [True]


def test_cancelling_one_request_leaves_shared_doctor_check_running():
    calls = []
    release = threading.Event()
    entered = threading.Event()

    def provider():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return REPORT

    async def exercise():
        cache = DoctorCache(provider)
        first = asyncio.create_task(cache.run())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            first.cancel()
            try:
                await first
            except asyncio.CancelledError:
                pass
            second = asyncio.create_task(cache.run())
            await asyncio.sleep(0)
        finally:
            release.set()
        assert (await second)["report"] == REPORT and calls == [True]

    asyncio.run(exercise())

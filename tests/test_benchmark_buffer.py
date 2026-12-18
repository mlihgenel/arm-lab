"""Lock-free control-loop tick ring, process memory helper, and /api/benchmark/samples auth."""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi.testclient import TestClient

from armlab import benchmark, sysload
from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import MockArm
from armlab.paths import BUILTIN_DEVICES
from armlab.web.app import create_app
from armlab.web.sessions import PANEL_HEADER, PanelSessions
from armlab.worker import Worker
from tests.test_panel_sessions import ORIGIN, issue, tab


def test_tick_ring_records_and_reads_incrementally():
    ring = benchmark.TickRing(maxlen=8)
    assert ring.read(0) == ([], 0, 0)

    ring.record(1.0, None, 0.5, 16.667, "IDLE", None)
    ring.record(1.017, 17.0, 0.6, 16.667, "TELEOP", "follow")
    samples, next_seq, dropped = ring.read(0)
    assert [s.seq for s in samples] == [1, 2]
    assert samples[0].dt_ms is None
    assert samples[1].dt_ms == 17.0
    assert samples[1].state == "TELEOP" and samples[1].phase == "follow"
    assert next_seq == 2 and dropped == 0

    ring.record(1.033, 16.0, 0.4, 16.667, "TELEOP", "follow")
    more, next_seq2, dropped2 = ring.read(next_seq)
    assert [s.seq for s in more] == [3]
    assert next_seq2 == 3 and dropped2 == 0
    assert ring.read(next_seq2) == ([], 3, 0)


def test_tick_ring_counts_dropped_on_overflow():
    ring = benchmark.TickRing(maxlen=4)
    for i in range(3):
        ring.record(float(i), 16.6, 0.5, 16.667, "IDLE", None)
    samples, cursor, dropped = ring.read(0)
    assert [s.seq for s in samples] == [1, 2, 3]
    assert cursor == 3 and dropped == 0

    for i in range(3, 10):  # seq 4..10; ring keeps 7..10, drops 4..6
        ring.record(float(i), 16.6, 0.5, 16.667, "IDLE", None)
    samples, cursor, dropped = ring.read(cursor)
    assert [s.seq for s in samples] == [7, 8, 9, 10]
    assert cursor == 10 and dropped == 3


def test_tick_ring_concurrent_reader_retries_without_locking_writer():
    ring = benchmark.TickRing(maxlen=64)
    stop = threading.Event()
    errors: list[BaseException] = []

    def writer():
        for i in range(15_000):
            ring.record(i * 0.001, 1.0, 0.1, 16.667, "IDLE", None)
        stop.set()

    def reader():
        cursor = 0
        try:
            while not stop.is_set():
                batch, cursor, _ = ring.read(cursor)
                assert all(a.seq < b.seq for a, b in zip(batch, batch[1:], strict=False))
        except BaseException as exc:
            errors.append(exc)

    t_w = threading.Thread(target=writer)
    t_r = threading.Thread(target=reader)
    t_w.start()
    t_r.start()
    t_w.join(10)
    t_r.join(10)
    assert not t_w.is_alive() and not t_r.is_alive()
    assert errors == []

    # Explicit mutation error during iteration: reader must retry and succeed.
    class FlakyDeque(deque):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.failed_once = False

        def __iter__(self):
            if not self.failed_once:
                self.failed_once = True
                raise RuntimeError("deque mutated during iteration")
            return super().__iter__()

    ring2 = benchmark.TickRing(maxlen=8)
    ring2._buf = FlakyDeque(maxlen=8)
    ring2.record(1.0, None, 0.2, 16.667, "IDLE", None)
    got, next_seq, dropped = ring2.read(0)
    assert len(got) == 1 and next_seq == 1 and dropped == 0


def test_tick_ring_record_overhead_is_low():
    ring = benchmark.TickRing(maxlen=4096)
    n = 5000
    t0 = time.perf_counter()
    for i in range(n):
        ring.record(i * 0.016, 16.6, 0.5, 16.667, "TELEOP", "follow")
    us_per_call = (time.perf_counter() - t0) * 1e6 / n
    assert us_per_call < 50.0, f"TickRing.record took {us_per_call:.2f} us/call"


def test_sysload_rss_mb_returns_numbers_or_none(tmp_path):
    current, peak = sysload.rss_mb()
    assert current is None or current > 0
    assert peak is None or peak > 0

    fake_status = tmp_path / "status"
    fake_status.write_text("Name:\tpython\nVmHWM:\t  102400 kB\nVmRSS:\t   51200 kB\n")
    c, p = sysload.rss_mb(proc_status=fake_status)
    assert c == 50.0 and p == 100.0


def _mock_worker() -> Worker:
    cfg = load_device(BUILTIN_DEVICES / "mock.yaml")
    leader = MockArm("leader", cfg.teleop)
    follower = MockArm("follower", cfg.robot, leader=leader)
    return Worker(cfg, SafetyConfig(), follower, leader)


def test_worker_tick_populates_benchmark_samples():
    worker = _mock_worker()
    worker._tick(100.0)
    worker._tick(100.0167)
    worker._tick(100.0334)

    reply = worker.benchmark_samples(after=0)
    assert reply["next_seq"] == 3 and reply["dropped"] == 0
    assert len(reply["samples"]) == 3
    assert reply["samples"][0]["dt_ms"] is None
    assert reply["samples"][1]["dt_ms"] > 0
    assert reply["samples"][1]["period_ms"] > 0
    assert reply["samples"][1]["state"] == "DISCONNECTED"

    again = worker.benchmark_samples(after=reply["next_seq"])
    assert again["samples"] == [] and again["next_seq"] == 3 and again["dropped"] == 0


def test_benchmark_samples_route_uses_existing_auth_without_exemptions():
    worker = _mock_worker()
    worker._tick(10.0)
    worker._tick(10.017)

    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        # Unauthenticated request is rejected.
        assert client.get("/api/benchmark/samples").status_code == 401
        # Local panel key alone must NOT bypass pairing (no new auth exemption).
        assert (
            client.get("/api/benchmark/samples", headers={PANEL_HEADER: sessions.key}).status_code
            == 401
        )
        # Paired viewer tab (without taking control) can read samples.
        viewer = tab(client, issue(client, sessions))
        # Cookie alone without tab header is rejected.
        assert client.get("/api/benchmark/samples").status_code == 403
        # Invalid after parameter is rejected.
        bad = client.get("/api/benchmark/samples", params={"after": -1}, headers=viewer)
        assert bad.status_code == 422

        ok = client.get("/api/benchmark/samples", params={"after": 0}, headers=viewer)
        assert ok.status_code == 200
        body = ok.json()
        assert body["next_seq"] == 2 and body["dropped"] == 0
        assert body["generation"] == 0
        assert len(body["samples"]) == 2
        assert body["samples"][0]["seq"] == 1
        assert body["samples"][1]["seq"] == 2


def test_runtime_benchmark_samples_does_not_hold_lock_while_reading():
    from armlab.agent.runtime import AgentRuntime

    worker = _mock_worker()
    worker._tick(10.0)
    runtime = AgentRuntime(worker)
    lock_free: list[bool] = []
    real_read = worker.benchmark_samples

    def spy(after: int = 0) -> dict:
        acquired = runtime._lock.acquire(blocking=False)
        if acquired:
            runtime._lock.release()
        lock_free.append(acquired)
        return real_read(after)

    worker.benchmark_samples = spy  # type: ignore[method-assign]
    reply = runtime.benchmark_samples(0)
    assert reply["next_seq"] == 1
    assert lock_free == [True]


def test_benchmark_samples_route_runs_in_threadpool():
    import asyncio

    worker = _mock_worker()
    worker._tick(10.0)
    on_event_loop: list[bool] = []
    real_read = worker.benchmark_samples

    def spy(after: int = 0) -> dict:
        try:
            asyncio.get_running_loop()
            on_event_loop.append(True)
        except RuntimeError:
            on_event_loop.append(False)
        return real_read(after)

    worker.benchmark_samples = spy  # type: ignore[method-assign]
    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        viewer = tab(client, issue(client, sessions))
        ok = client.get("/api/benchmark/samples", params={"after": 0}, headers=viewer)
        assert ok.status_code == 200
        assert ok.json()["next_seq"] == 1
    assert on_event_loop == [False]

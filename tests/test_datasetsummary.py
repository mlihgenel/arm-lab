"""Tests for dataset summary aggregation, background size scanning, caching, and API route."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from armlab import datasetsummary
from armlab.recording import list_datasets
from armlab.web import app as webapp
from armlab.web.sessions import PanelSessions
from tests.test_web_app import FakeWorker


def _make_dataset(
    root: Path,
    name: str,
    *,
    episodes: int = 10,
    frames: int = 300,
    fps: int = 30,
    source: str | None = "real",
    task: str | None = "Pick up the pencil",
    recording_status: str = "complete",
    payload_bytes: int = 1024,
    merged: dict | None = None,
    extra_sidecar: dict | None = None,
) -> Path:
    ds = root / name
    meta = ds / "meta"
    data = ds / "data" / "chunk-000"
    meta.mkdir(parents=True)
    data.mkdir(parents=True)
    info = {
        "fps": fps,
        "total_episodes": episodes,
        "total_frames": frames,
        "features": {"observation.images.front": {"dtype": "video", "shape": [480, 640, 3]}},
    }
    (meta / "info.json").write_text(json.dumps(info), encoding="utf-8")
    side: dict = {
        "recording_status": recording_status,
        "episodes_saved": episodes,
    }
    if source is not None:
        side["source"] = source
    if task is not None:
        side["task"] = task
    if merged is not None:
        side["merged"] = merged
    if extra_sidecar:
        side.update(extra_sidecar)
    (meta / "armlab.json").write_text(json.dumps(side), encoding="utf-8")
    if payload_bytes:
        (data / "episode_000000.parquet").write_bytes(b"x" * payload_bytes)
    return ds


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if not p.is_symlink() and p.is_file():
            total += p.stat().st_size
    return total


def _wait_settled(
    summary: datasetsummary.DatasetSummary,
    rows: list[dict],
    *,
    timeout: float = 3.0,
) -> dict:
    deadline = time.monotonic() + timeout
    result = summary.summarize(rows)
    while result["pending"] > 0 and time.monotonic() < deadline:
        time.sleep(0.01)
        result = summary.summarize(rows)
    return result


def test_a_merged_set_is_counted_by_its_parts(tmp_path):
    rows = [
        {
            "dataset_id": "m1",
            "name": "combo",
            "linked": False,
            "path": None,
            "episodes": 30,
            "frames": 900,
            "fps": 30,
            "source": "mixed",
            "merged": {"sources": [], "by_source": {"real": 10, "sim": 18, "mock": 2}},
            "task": "Pick pencil",
            "recording_status": "complete",
        },
        {
            "dataset_id": "m2",
            "name": "partial-merged",
            "linked": False,
            "path": None,
            "episodes": 10,
            "frames": 300,
            "fps": 30,
            "source": "mixed",
            "merged": {"sources": [], "by_source": {"real": 4, "sim": 3}},
            "task": "Pick pencil",
            "recording_status": "complete",
        },
    ]
    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = summary.summarize(rows)
    finally:
        summary.close()

    assert "mixed" not in out["by_source"]
    assert out["by_source"] == {"real": 14, "sim": 21, "mock": 2, "unknown": 3}
    assert out["datasets"] == 2
    assert out["episodes"] == 40
    assert out["seconds"] == 40.0
    assert out["tasks"] == [{"text": "Pick pencil", "episodes": 40}]


def test_unknown_sources_are_not_called_real(tmp_path):
    rows = [
        {
            "dataset_id": "u1",
            "name": "old-ds",
            "linked": False,
            "path": None,
            "episodes": 5,
            "frames": 150,
            "fps": 30,
            "source": None,
            "merged": None,
            "task": "Legacy",
            "recording_status": "complete",
        },
        {
            "dataset_id": "u2",
            "name": "weird-ds",
            "linked": False,
            "path": None,
            "episodes": 7,
            "frames": 210,
            "fps": 30,
            "source": "mystery",
            "merged": None,
            "task": "Legacy",
            "recording_status": "complete",
        },
        {
            "dataset_id": "u3",
            "name": "mixed-no-parts",
            "linked": False,
            "path": None,
            "episodes": 4,
            "frames": 120,
            "fps": 30,
            "source": "mixed",
            "merged": None,
            "task": None,
            "recording_status": "complete",
        },
    ]
    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = summary.summarize(rows)
    finally:
        summary.close()

    assert out["by_source"] == {"real": 0, "sim": 0, "mock": 0, "unknown": 16}
    assert out["datasets"] == 3
    assert out["episodes"] == 16


def test_sizes_are_cached_until_the_set_changes(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    ds = _make_dataset(write_root, "pencil", payload_bytes=2048)
    expected_before = _dir_size(ds)
    rows = list_datasets(write_root, [])
    cache_file = tmp_path / "dataset-sizes.json"

    scans = 0
    real_measure = datasetsummary._measure_dir

    def spy_measure(path: Path, stop):
        nonlocal scans
        scans += 1
        return real_measure(path, stop)

    monkeypatch.setattr(datasetsummary, "_measure_dir", spy_measure)

    summary = datasetsummary.DatasetSummary(cache_path=cache_file)
    try:
        first = summary.summarize(rows)
        assert first["pending"] == 1
        assert first["bytes"] == 0

        settled = _wait_settled(summary, rows)
        assert settled["pending"] == 0
        assert settled["bytes"] == expected_before
        assert scans == 1

        # Second call uses cache, no additional scan.
        again = summary.summarize(rows)
        assert again["pending"] == 0
        assert again["bytes"] == expected_before
        assert scans == 1
    finally:
        summary.close()

    # A new instance loads the persisted cache and still does not rescan.
    reloaded = datasetsummary.DatasetSummary(cache_path=cache_file)
    try:
        from_disk = reloaded.summarize(rows)
        assert from_disk["pending"] == 0
        assert from_disk["bytes"] == expected_before
        assert scans == 1

        # Now change the dataset (add another file + update info.json).
        (ds / "data" / "extra.bin").write_bytes(b"y" * 4096)
        info_path = ds / "meta" / "info.json"
        info = json.loads(info_path.read_text(encoding="utf-8"))
        info["total_episodes"] = 11
        info["total_frames"] = 330
        info_path.write_text(json.dumps(info), encoding="utf-8")
        expected_after = _dir_size(ds)
        assert expected_after > expected_before

        updated_rows = list_datasets(write_root, [])
        after_change = reloaded.summarize(updated_rows)
        assert after_change["pending"] == 1
        assert after_change["bytes"] == 0

        resettled = _wait_settled(reloaded, updated_rows)
        assert resettled["pending"] == 0
        assert resettled["bytes"] == expected_after
        assert scans == 2
    finally:
        reloaded.close()


def test_no_scanning_while_recording(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    ds = _make_dataset(write_root, "cube", payload_bytes=1500)
    rows = list_datasets(write_root, [])

    recording_name: str | None = "cube"
    scans = 0
    started = threading.Event()
    proceed = threading.Event()
    real_measure = datasetsummary._measure_dir

    def controlled_measure(path: Path, stop):
        nonlocal scans
        scans += 1
        started.set()
        proceed.wait(timeout=2.0)
        return real_measure(path, stop)

    monkeypatch.setattr(datasetsummary, "_measure_dir", controlled_measure)

    summary = datasetsummary.DatasetSummary(
        cache_path=tmp_path / "sizes.json",
        recording=lambda: recording_name,
    )
    try:
        # 1. Recording active: scanning does not start.
        out = summary.summarize(rows)
        assert out["pending"] == 1
        assert out["bytes"] == 0
        time.sleep(0.05)
        assert scans == 0

        # 2. Recording stops -> scan starts, then recording resumes mid-scan -> scan aborts.
        recording_name = None
        out2 = summary.summarize(rows)
        assert out2["pending"] == 1
        assert started.wait(timeout=2.0)
        recording_name = "another-ds"
        proceed.set()
        time.sleep(0.05)

        # Result from aborted scan must NOT be cached.
        still_pending = summary.summarize(rows)
        assert still_pending["pending"] == 1
        assert still_pending["bytes"] == 0

        # 3. Recording ends again -> scan completes and caches.
        recording_name = None
        settled = _wait_settled(summary, rows)
        assert settled["pending"] == 0
        assert settled["bytes"] == _dir_size(ds)
    finally:
        proceed.set()
        summary.close()


def test_linked_datasets_not_double_counted_and_symlinks_not_followed(tmp_path):
    write_root = tmp_path / "write"
    read_root = tmp_path / "read"
    outside = tmp_path / "outside"
    read_root.mkdir()
    outside.mkdir()

    ds = _make_dataset(write_root, "pencil", episodes=8, frames=240, fps=30, payload_bytes=512)
    big_outside = outside / "huge.bin"
    big_outside.write_bytes(b"z" * 50_000)

    # Symlink inside dataset to a huge external file, plus a directory cycle symlink.
    (ds / "data" / "link-outside.bin").symlink_to(big_outside)
    (ds / "data" / "loop").symlink_to(ds, target_is_directory=True)
    # Symlinked alias of the whole dataset in read_root.
    (read_root / "pencil-alias").symlink_to(ds, target_is_directory=True)

    rows = list_datasets(write_root, [str(read_root)])
    assert len(rows) == 2
    alias = next(r for r in rows if r["linked"])

    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = _wait_settled(summary, rows)
    finally:
        summary.close()

    assert out["datasets"] == 1
    assert out["episodes"] == 8
    assert out["seconds"] == 8.0
    assert out["by_source"] == {"real": 8, "sim": 0, "mock": 0, "unknown": 0}
    assert out["bytes"] == _dir_size(ds)
    assert out["bytes"] < 50_000
    assert alias["dataset_id"] in out["attention"]


def test_attention_tasks_and_duration(tmp_path):
    rows = [
        {
            "dataset_id": "ok1",
            "name": "good",
            "linked": False,
            "path": None,
            "episodes": 10,
            "frames": 300,
            "fps": 30,
            "source": "sim",
            "merged": None,
            "task": "Stack cubes",
            "recording_status": "complete",
            "problems": [],
            "warnings": [],
            "timing_problems": 0,
        },
        {
            "dataset_id": "open1",
            "name": "live",
            "linked": False,
            "path": None,
            "episodes": 2,
            "frames": 60,
            "fps": 30,
            "source": "real",
            "merged": None,
            "task": "Pick pencil",
            "recording_status": "in_progress",
            "problems": [],
            "warnings": ["still"],
            "timing_problems": 1,
        },
        {
            "dataset_id": "bad1",
            "name": "broken",
            "linked": False,
            "path": None,
            "episodes": 5,
            "frames": 100,
            "fps": 0,
            "source": "real",
            "merged": None,
            "task": "Pick pencil",
            "recording_status": "incomplete",
            "problems": [],
            "warnings": [],
            "timing_problems": 0,
        },
        {
            "dataset_id": "warn1",
            "name": "jittery",
            "linked": False,
            "path": None,
            "episodes": 3,
            "frames": 90,
            "fps": 30,
            "source": "mock",
            "merged": None,
            "task": "Stack cubes",
            "recording_status": "complete",
            "problems": [],
            "warnings": ["Arm did not move"],
            "timing_problems": 0,
        },
    ]
    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = summary.summarize(rows)
    finally:
        summary.close()

    assert out["datasets"] == 4
    assert out["episodes"] == 20
    assert out["seconds"] == 15.0  # 10 + 2 + 0 + 3
    assert out["attention"] == ["bad1", "warn1"]
    assert out["tasks"] == [
        {"text": "Stack cubes", "episodes": 13},
        {"text": "Pick pencil", "episodes": 7},
    ]


def test_missing_and_unreadable_folders_do_not_crash(tmp_path):
    write_root = tmp_path / "datasets"
    ds_missing = _make_dataset(write_root, "vanished", payload_bytes=500)
    ds_locked = _make_dataset(write_root, "locked", payload_bytes=500)
    rows = list_datasets(write_root, [])

    # Delete vanished folder after listing.
    for p in sorted(ds_missing.rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()
    ds_missing.rmdir()

    can_chmod = sys.platform != "win32" and getattr(os, "geteuid", lambda: 1)() != 0
    locked_sub = ds_locked / "data"
    if can_chmod:
        locked_sub.chmod(0o000)

    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = _wait_settled(summary, rows)
        assert out["pending"] == 0
        if can_chmod:
            assert out["bytes"] == 0
        else:
            assert out["bytes"] == _dir_size(ds_locked)
    finally:
        if can_chmod:
            locked_sub.chmod(0o755)
        summary.close()


def test_dataset_changing_during_scan_is_not_cached(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    ds = _make_dataset(write_root, "changing", payload_bytes=1000)
    rows = list_datasets(write_root, [])
    cache_file = tmp_path / "sizes.json"

    real_measure = datasetsummary._measure_dir
    mutated = False

    def mutate_mid_scan(path: Path, stop):
        nonlocal mutated
        size = real_measure(path, stop)
        if not mutated:
            mutated = True
            # Dataset changes right before scan finishes storing.
            (ds / "data" / "added.bin").write_bytes(b"a" * 3000)
        return size

    monkeypatch.setattr(datasetsummary, "_measure_dir", mutate_mid_scan)

    summary = datasetsummary.DatasetSummary(cache_path=cache_file)
    try:
        first = summary.summarize(rows)
        assert first["pending"] == 1
        # Wait briefly for the first scan to run and discard its stale measurement.
        deadline = time.monotonic() + 2.0
        while not mutated and time.monotonic() < deadline:
            time.sleep(0.01)
        assert mutated
        time.sleep(0.05)

        # Because the dataset changed during scan, the stale size was NOT cached.
        after = _wait_settled(summary, rows)
        assert after["pending"] == 0
        assert after["bytes"] == _dir_size(ds)
    finally:
        summary.close()


def test_close_stops_background_thread(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    _make_dataset(write_root, "slow", payload_bytes=512)
    rows = list_datasets(write_root, [])

    entered = threading.Event()
    real_measure = datasetsummary._measure_dir

    def slow_measure(path: Path, stop):
        entered.set()
        while not stop():
            time.sleep(0.01)
        return real_measure(path, stop)

    monkeypatch.setattr(datasetsummary, "_measure_dir", slow_measure)

    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    summary.summarize(rows)
    assert entered.wait(timeout=2.0)

    t0 = time.monotonic()
    summary.close()
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert summary._thread is None or not summary._thread.is_alive()


def test_summary_route_auth_and_no_local_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    write_root = tmp_path / "secret-local-folder" / "datasets"
    ds = _make_dataset(write_root, "pencil", episodes=6, frames=180, fps=30, payload_bytes=2000)
    rows = list_datasets(write_root, [])

    class DatasetWorker(FakeWorker):
        def datasets(self):
            return rows

        def recording_dataset(self):
            return None

    sessions = PanelSessions()
    app = webapp.create_app(DatasetWorker(), sessions=sessions)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Unpaired request -> 401 (same auth as /api/datasets).
        assert client.get("/api/datasets/summary").status_code == 401

        # Pair browser.
        ticket = sessions.issue("127.0.0.1:8000")
        sess = client.post(
            "/api/session",
            json={"ticket": ticket},
            headers={"origin": "http://127.0.0.1:8000"},
        )
        assert sess.status_code == 200
        tab = sess.json()["tab"]

        # Cookie without tab header -> 403.
        assert client.get("/api/datasets/summary").status_code == 403

        # Paired viewer tab -> 200.
        deadline = time.monotonic() + 3.0
        resp = client.get("/api/datasets/summary", headers={"X-Armlab-Tab": tab})
        assert resp.status_code == 200
        body = resp.json()
        while body["pending"] > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
            resp = client.get("/api/datasets/summary", headers={"X-Armlab-Tab": tab})
            assert resp.status_code == 200
            body = resp.json()

        assert body == {
            "datasets": 1,
            "episodes": 6,
            "seconds": 6.0,
            "bytes": _dir_size(ds),
            "by_source": {"real": 6, "sim": 0, "mock": 0, "unknown": 0},
            "attention": [],
            "tasks": [{"text": "Pick up the pencil", "episodes": 6}],
            "pending": 0,
        }
        assert str(tmp_path) not in resp.text
        assert "secret-local-folder" not in resp.text
        assert resp.headers["cache-control"] == "no-store"


def test_protocol_doc_lists_summary_endpoint():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "protocol.md").read_text(encoding="utf-8")
    assert "`/api/datasets/summary`" in doc


def test_nested_file_growth_is_detected_after_recheck_interval_without_pending(tmp_path):
    write_root = tmp_path / "datasets"
    ds = _make_dataset(write_root, "nested", payload_bytes=1000)
    rows = list_datasets(write_root, [])
    initial_size = _dir_size(ds)

    now = 1000.0
    summary = datasetsummary.DatasetSummary(
        cache_path=tmp_path / "sizes.json",
        recheck_after_s=600.0,
        clock=lambda: now,
    )
    try:
        settled = _wait_settled(summary, rows)
        assert settled["pending"] == 0
        assert settled["bytes"] == initial_size

        # Grow a nested parquet file in place without changing top-level dirs or info.json.
        parquet = ds / "data" / "chunk-000" / "episode_000000.parquet"
        with parquet.open("ab") as fh:
            fh.write(b"y" * 2500)
        grown_size = _dir_size(ds)
        assert grown_size == initial_size + 2500

        # Before recheck interval: cached size is served without rescanning.
        before_due = summary.summarize(rows)
        assert before_due["pending"] == 0
        assert before_due["bytes"] == initial_size

        # After recheck interval: old size is still returned with pending=0 while background
        # re-measurement runs and updates the cached size.
        now += 601.0
        at_due = summary.summarize(rows)
        assert at_due["pending"] == 0
        assert at_due["bytes"] == initial_size

        deadline = time.monotonic() + 3.0
        current = at_due
        while current["bytes"] != grown_size and time.monotonic() < deadline:
            time.sleep(0.01)
            current = summary.summarize(rows)
        assert current["pending"] == 0
        assert current["bytes"] == grown_size
    finally:
        summary.close()


def test_unreadable_folder_is_retried_after_recheck_interval(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    ds = _make_dataset(write_root, "flaky", payload_bytes=1200)
    rows = list_datasets(write_root, [])
    expected = _dir_size(ds)

    now = 1000.0
    fail_once = True
    real_measure = datasetsummary._measure_dir

    def flaky_measure(path: Path, stop):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise PermissionError("temporarily unreadable")
        return real_measure(path, stop)

    monkeypatch.setattr(datasetsummary, "_measure_dir", flaky_measure)

    summary = datasetsummary.DatasetSummary(
        cache_path=tmp_path / "sizes.json",
        recheck_after_s=600.0,
        clock=lambda: now,
    )
    try:
        # First attempt hits PermissionError and settles to pending=0, bytes=0.
        first = _wait_settled(summary, rows)
        assert first["pending"] == 0
        assert first["bytes"] == 0

        # Still before retry interval: stays 0 without spinning.
        assert summary.summarize(rows)["bytes"] == 0

        # After recheck interval: unreadable folder is retried and succeeds.
        now += 601.0
        summary.summarize(rows)
        deadline = time.monotonic() + 3.0
        current = summary.summarize(rows)
        while current["bytes"] != expected and time.monotonic() < deadline:
            time.sleep(0.01)
            current = summary.summarize(rows)
        assert current["pending"] == 0
        assert current["bytes"] == expected
    finally:
        summary.close()


def test_merged_duplicate_indices_and_excess_parts_do_not_exceed_episodes(tmp_path):
    from armlab.recording import _merged

    # Duplicate indices and out-of-range indices in sidecar must not be counted twice.
    side = {
        "merged": {"sources": [{"digest": "d1", "name": "a", "source": "real"}]},
        "episodes": [
            {"index": 0, "source": "real", "from": {"digest": "d1"}},
            {"index": 0, "source": "real", "from": {"digest": "d1"}},
            {"index": 0, "source": "real", "from": {"digest": "d1"}},
            {"index": 5, "source": "real", "from": {"digest": "d1"}},
            {"index": -1, "source": "sim", "from": {"digest": "d1"}},
        ],
    }
    merged = _merged(side, 1)
    assert merged is not None
    assert merged["by_source"] == {"real": 1}
    assert merged["sources"][0]["episodes"] == 1

    # Corrupt row whose merged.by_source exceeds total episodes must never push sum above episodes.
    rows = [
        {
            "dataset_id": "bad-merged",
            "name": "corrupt",
            "linked": False,
            "path": None,
            "episodes": 3,
            "frames": 90,
            "fps": 30,
            "source": "mixed",
            "merged": {"sources": [], "by_source": {"real": 7}},
            "task": "Pick",
            "recording_status": "complete",
        }
    ]
    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = summary.summarize(rows)
    finally:
        summary.close()

    assert sum(out["by_source"].values()) == out["episodes"] == 3
    assert out["by_source"] == {"real": 0, "sim": 0, "mock": 0, "unknown": 3}


def test_unexpected_error_in_scanner_does_not_kill_worker_or_stick_pending(tmp_path, monkeypatch):
    write_root = tmp_path / "datasets"
    ds1 = _make_dataset(write_root, "boom", payload_bytes=800)
    ds2 = _make_dataset(write_root, "good", payload_bytes=1600)
    rows = list_datasets(write_root, [])

    real_measure = datasetsummary._measure_dir

    def crash_on_boom(path: Path, stop):
        if path == ds1:
            raise RuntimeError("unexpected crash")
        return real_measure(path, stop)

    monkeypatch.setattr(datasetsummary, "_measure_dir", crash_on_boom)

    summary = datasetsummary.DatasetSummary(cache_path=tmp_path / "sizes.json")
    try:
        out = _wait_settled(summary, rows)
        assert out["pending"] == 0
        assert out["bytes"] == _dir_size(ds2)
    finally:
        summary.close()


def test_folders_are_measured_on_windows_where_a_listing_has_no_identity(tmp_path, monkeypatch):
    """Simulated: `os.scandir` gives 0 for `st_dev` and `st_ino` there. Each folder then looked as
    if it had been replaced during the scan, and no size was ever shown."""
    ds = _make_dataset(tmp_path, "pencil", payload_bytes=2048)
    listing = os.scandir

    class Entry:
        def __init__(self, entry):
            self.path, self.name, self.is_symlink = entry.path, entry.name, entry.is_symlink
            self._entry = entry

        def stat(self, **kwargs):
            st = list(self._entry.stat(**kwargs))
            st[1] = st[2] = 0  # st_ino, st_dev
            return os.stat_result(st)

    @contextlib.contextmanager
    def scandir(path):
        with listing(path) as entries:
            yield [Entry(entry) for entry in entries]

    expected = _dir_size(ds)
    monkeypatch.setattr(datasetsummary.os, "scandir", scandir)
    assert datasetsummary._measure_dir(ds, lambda: False) == expected

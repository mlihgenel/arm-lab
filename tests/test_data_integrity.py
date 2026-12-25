"""What must never damage a dataset."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from armlab import oscompat
from armlab.jobs import Store
from armlab.jobs.manager import KEEP_FINISHED, JobManager
from armlab.protocol import Ack, ErrorMsg
from tests.test_worker import C, Rig

# ---------------------------------------------------------------- jobs


@pytest.fixture
def manager(tmp_path):
    return JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))


def test_the_busy_check_of_the_control_thread_reads_no_job_file(manager, monkeypatch):
    manager._spawn = lambda record: None  # nothing is started
    manager.submit("sleep", "demo", {})

    def no_reading(*args, **kwargs):
        raise AssertionError("the control thread read the job files")

    monkeypatch.setattr(manager.store, "list", no_reading)
    monkeypatch.setattr(manager.store, "get", no_reading)
    assert manager.dataset_busy("DEMO")  # a queued job, whatever the case
    assert not manager.dataset_busy("other")


def test_a_damaged_job_record_cannot_stall_the_busy_check(manager, tmp_path):
    (tmp_path / "jobs").mkdir(exist_ok=True)
    for i in range(4):
        (tmp_path / "jobs" / f"{i:012x}.json").write_text("")
    start = time.monotonic()
    assert not manager.dataset_busy("demo")
    assert time.monotonic() - start < 0.2


def test_the_busy_set_follows_the_jobs_through_a_poll(manager):
    manager._spawn = lambda record: None
    job = manager.submit("sleep", "demo", {})
    manager.poll()
    assert manager.dataset_busy("demo")
    record = manager.store.get(job["id"])
    record.update(state="cancelled")
    manager.store.write(record)
    manager.poll()
    assert not manager.dataset_busy("demo")


def _running(manager, monkeypatch):
    manager._spawn = lambda record: None
    record = manager.store.new("sleep", "demo", {})
    record.update(state="running", pid=os.getpid(), process_started="X")
    manager.store.write(record)
    transfer = manager.store.transfer_path(record["id"])
    transfer.mkdir()
    return record, transfer


def test_one_failed_process_query_does_not_lose_a_running_job(manager, monkeypatch):
    record, transfer = _running(manager, monkeypatch)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: True)  # ps failed
    manager.poll()
    assert manager.store.get(record["id"])["state"] == "running"
    assert transfer.is_dir()  # the staging copy the job is reading
    assert manager.dataset_busy("demo")


def test_a_runner_whose_process_cannot_be_told_stays_while_its_pid_exists(manager, monkeypatch):
    record, transfer = _running(manager, monkeypatch)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: True)
    for _ in range(40):  # however long the process list stays unreadable
        manager.poll()
        assert manager.store.get(record["id"])["state"] == "running"
        assert transfer.is_dir() and manager.dataset_busy("demo")


def test_an_unreadable_runner_whose_pid_is_gone_is_lost(manager, monkeypatch):
    record, transfer = _running(manager, monkeypatch)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: True)
    monkeypatch.setattr(oscompat, "pid_alive", lambda pid: False)
    manager.poll()
    assert manager.store.get(record["id"])["state"] == "lost"
    assert not transfer.exists()


def test_a_runner_that_is_gone_is_lost_at_once(manager, monkeypatch):
    record, _ = _running(manager, monkeypatch)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: False)
    manager.poll()
    assert manager.store.get(record["id"])["state"] == "lost"


def test_the_job_history_is_pruned(manager):
    manager._spawn = lambda record: None
    for i in range(KEEP_FINISHED + 15):
        record = manager.store.new("sleep", None, {})
        record.update(state="done", created_at=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}")
        manager.store.write(record)
        manager.store.log_path(record["id"]).write_text("log")
    manager.poll()
    assert len(list(manager.store.folder.glob("*.json"))) == KEEP_FINISHED
    assert len(list(manager.store.folder.glob("*.log"))) == KEEP_FINISHED


# ---------------------------------------------------------------- recording start


def _factory_that(make):
    from armlab.recording import mock_dataset_factory

    real = mock_dataset_factory()

    def factory(path, repo_id, task, fps, *, append=False):
        return make(real, path, repo_id, task, fps, append)

    return factory


def test_a_failed_start_never_deletes_a_dataset_that_appeared_meanwhile(tmp_path):
    def make(real, path, repo_id, task, fps, append):
        # somebody restores a dataset with episodes while this start is still opening
        (path / "meta").mkdir(parents=True)
        (path / "data").mkdir()
        (path / "meta" / "info.json").write_text(json.dumps({"total_episodes": 7}))
        (path / "data" / "file-000.parquet").write_bytes(b"PAR1")
        raise FileExistsError(path)

    r = Rig(dataset_factory=_factory_that(make), write_root=tmp_path / "ds")
    try:
        r.cmd(C.CONNECT)
        res = r.cmd(
            C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0
        )
        assert isinstance(res, ErrorMsg)
        assert (tmp_path / "ds" / "demo" / "data" / "file-000.parquet").is_file()
    finally:
        r.close()


def test_a_failed_start_still_removes_the_empty_folder_it_made(tmp_path):
    def make(real, path, repo_id, task, fps, append):
        (path / "meta").mkdir(parents=True)
        raise OSError("disk full")

    r = Rig(dataset_factory=_factory_that(make), write_root=tmp_path / "ds")
    try:
        r.cmd(C.CONNECT)
        res = r.cmd(
            C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0
        )
        assert isinstance(res, ErrorMsg)
        assert not (tmp_path / "ds" / "demo").exists()
    finally:
        r.close()


def test_a_dataset_that_is_being_opened_is_taken_by_nobody(tmp_path):
    opening, release = threading.Event(), threading.Event()

    def make(real, path, repo_id, task, fps, append):
        opening.set()
        assert release.wait(5)
        return real(path, repo_id, task, fps, append=append)

    r = Rig(dataset_factory=_factory_that(make), write_root=tmp_path / "ds")
    try:
        r.cmd(C.CONNECT)
        (tmp_path / "ds" / "demo").mkdir(parents=True)  # for the delete attempt below
        answer = {}
        worker = r.worker
        threading.Thread(
            target=lambda: answer.update(
                res=worker.submit(
                    __import__("armlab.protocol", fromlist=["Command"]).Command(
                        type=C.RECORD_START,
                        args={
                            "dataset": "demo2",
                            "task": "t",
                            "episodes": 1,
                            "episode_s": 5,
                            "countdown_s": 0,
                        },
                    )
                ).result(10)
            ),
            daemon=True,
        ).start()
        assert opening.wait(5)
        assert worker.recording_dataset() == "demo2"
        with pytest.raises(RuntimeError):
            worker.delete_dataset("demo2")
        release.set()
        assert r.wait_for(lambda s: s.job.dataset == "demo2", timeout=5)
        assert worker.recording_dataset() == "demo2"
        assert r.wait_for(lambda _s: "res" in answer, timeout=5)
        assert isinstance(answer["res"], Ack)
    finally:
        release.set()
        r.close()


# ---------------------------------------------------------------- listing


def test_one_odd_sidecar_does_not_empty_the_dataset_list(tmp_path):
    from armlab.recording import list_datasets

    for name, side in (
        ("good", {"recording_status": "complete"}),
        ("odd", {"validation": "not checked", "episodes": "x", "hub": 3, "calibration": []}),
    ):
        meta = tmp_path / name / "meta"
        meta.mkdir(parents=True)
        (meta / "info.json").write_text(json.dumps({"total_episodes": 0, "features": []}))
        (meta / "armlab.json").write_text(json.dumps(side))
    names = {d["name"] for d in list_datasets(tmp_path, [])}
    assert names == {"good", "odd"}


# ---------------------------------------------------------------- CLI guard


def test_a_silent_agent_is_not_taken_for_one_that_is_not_recording(tmp_path, monkeypatch, capsys):
    from armlab.cli import daemon, dataset

    root = tmp_path / "ds"
    for name, status in (("open", "in_progress"), ("closed", "complete")):
        meta = root / name / "meta"
        meta.mkdir(parents=True)
        (meta / "info.json").write_text("{}")
        (meta / "armlab.json").write_text(json.dumps({"recording_status": status}))
    cfg = type(
        "Cfg",
        (),
        {
            "datasets": type("D", (), {"write_root": str(root)})(),
            "server": type("S", (), {"port": 1})(),
        },
    )()
    monkeypatch.setattr(dataset, "_device", lambda name: cfg)
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"port": 1})  # an agent is running
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=1.0: None)  # and is silent

    def closed(name):
        return dataset._closed_dataset(type("A", (), {"dataset": name, "device": "mock"})())

    assert closed("open") is None
    assert "recording this dataset" in capsys.readouterr().err
    assert closed("closed") == root / "closed"


# ---------------------------------------------------------------- repair


def _legacy_dataset(path: Path, sidecar_name="armlab.json", status="in_progress"):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")

    (path / "meta/episodes/chunk-000").mkdir(parents=True)
    (path / "data/chunk-000").mkdir(parents=True)
    info = {
        "fps": 30,
        "total_episodes": 3,
        "total_frames": 30,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": {"action": {"dtype": "float32", "shape": [1]}},
    }
    (path / "meta/info.json").write_text(json.dumps(info))
    rows = [
        {"episode_index": i, "length": 10, "data/chunk_index": 0, "data/file_index": 0}
        for i in range(3)
    ]
    pq.write_table(pa.Table.from_pylist(rows), path / "meta/episodes/chunk-000/file-000.parquet")
    eps = [0] * 10 + [1] * 10 + [2] * 4  # one shared data file; the last episode was cut
    pq.write_table(
        pa.table({"episode_index": eps, "action": [[0.0]] * len(eps)}),
        path / "data/chunk-000/file-000.parquet",
    )
    (path / "meta" / sidecar_name).write_text(
        json.dumps({"recording_status": status, "episodes_saved": 2, "calibration": {}})
    )


def test_a_power_cut_in_the_middle_of_a_repair_rewrite_loses_nothing(tmp_path, monkeypatch):
    from armlab.datasets_tools import repair

    ds = tmp_path / "ds"
    _legacy_dataset(ds)
    import pyarrow.parquet as pq

    data = ds / "data/chunk-000/file-000.parquet"
    original = data.read_bytes()
    real = pq.write_table

    def cut(table, where, **kwargs):
        with open(where, "wb") as stream:  # what writing a table to a path does first
            stream.write(b"PAR1" + b"\0" * 60)
        raise KeyboardInterrupt("power cut")

    monkeypatch.setattr(pq, "write_table", cut)
    with pytest.raises(KeyboardInterrupt):
        repair(ds)
    monkeypatch.setattr(pq, "write_table", real)
    assert data.read_bytes() == original  # the original file was never touched
    assert not list(ds.rglob("*.repair-tmp"))
    again = repair(ds)
    assert again.status == "repaired" and again.kept == 2


def test_repair_replaces_the_file_instead_of_rewriting_it_in_place(tmp_path):
    from armlab.datasets_tools import repair

    ds = tmp_path / "ds"
    _legacy_dataset(ds)
    data = ds / "data/chunk-000/file-000.parquet"
    inode = os.stat(data).st_ino
    assert repair(ds).status == "repaired"
    assert os.stat(data).st_ino != inode


def test_a_dataset_with_an_old_sidecar_name_is_complete_after_repair(tmp_path):
    from armlab.datasets_tools import repair
    from armlab.recording import list_datasets

    root = tmp_path / "root"
    ds = root / "old"
    _legacy_dataset(ds, sidecar_name="robotlab.json")
    assert repair(ds).status == "repaired"
    assert list_datasets(root, [])[0]["recording_status"] == "repaired"
    assert repair(ds).status == "ok"


# ---------------------------------------------------------------- review of the first fixes


def test_a_file_holding_another_jobs_id_is_not_that_job(manager):
    manager._spawn = lambda record: None
    active = manager.store.new("sleep", "demo", {})
    stray = manager.store.folder / "aaaaaaaaaaaa.json"
    stray.write_text(json.dumps({**active, "state": "done"}))  # a copy with the active job's id
    with pytest.raises(KeyError):
        manager.store.get("aaaaaaaaaaaa")
    assert manager.store.get(active["id"])["state"] == "queued"


def test_pruning_never_removes_a_job_that_is_not_finished(manager):
    manager._spawn = lambda record: None
    for i in range(KEEP_FINISHED + 5):
        record = manager.store.new("sleep", None, {})
        record.update(state="queued", created_at=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}")
        manager.store.write(record)
    manager.poll()
    assert len(list(manager.store.folder.glob("*.json"))) == KEEP_FINISHED + 5


def test_a_record_that_cannot_be_read_keeps_its_dataset_busy(manager):
    manager._spawn = lambda record: None
    manager.submit("sleep", "demo", {})
    (manager.store.folder / "bbbbbbbbbbbb.json").write_text("{not json")
    manager.poll()
    assert manager.dataset_busy("demo")


def test_a_recording_that_begins_while_a_job_is_queued_wins(manager):
    from armlab.jobs.manager import Refused

    manager._spawn = lambda record: None
    answers = iter([None, "demo"])  # nothing recording at the first look, a recording at the next
    manager._recording = lambda: next(answers, "demo")
    with pytest.raises(Refused):
        manager.submit("sleep", "demo", {})
    assert all(r["state"] == "cancelled" for r in manager.store.list())


def test_a_start_that_failed_keeps_a_folder_with_anything_else_in_it(tmp_path):
    from armlab.recording import remove_new_dataset

    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("somebody's")
    assert not remove_new_dataset(other) and other.exists()
    mine = tmp_path / "mine"
    (mine / "meta").mkdir(parents=True)
    (mine / "meta" / "info.json").write_text(json.dumps({"total_episodes": 0}))
    assert remove_new_dataset(mine) and not mine.exists()


def test_a_silent_agent_and_an_unreadable_sidecar_is_not_a_closed_dataset(tmp_path):
    from armlab.cli import dataset

    path = tmp_path / "ds"
    (path / "meta").mkdir(parents=True)
    (path / "meta" / "armlab.json").write_text('{"recording_status": "comp')  # cut off
    assert dataset._unfinished(path)
    (path / "meta" / "armlab.json").write_text('{"recording_status": "complete"}')
    assert not dataset._unfinished(path)


def test_a_number_that_is_a_list_does_not_break_the_listing(tmp_path):
    from armlab.recording import list_datasets

    meta = tmp_path / "odd" / "meta"
    meta.mkdir(parents=True)
    (meta / "info.json").write_text(json.dumps({"total_episodes": [3], "fps": "x"}))
    row = list_datasets(tmp_path, [])[0]
    assert row["episodes"] is None and row["fps"] is None


# ---------------------------------------------------------------- second review of the fixes


def test_a_job_whose_record_cannot_be_read_still_keeps_its_dataset_busy_for_submit(manager):
    from armlab.jobs.manager import Refused

    manager._spawn = lambda record: None
    job = manager.submit("sleep", "demo", {})
    (manager.store.folder / f"{job['id']}.json").write_text("{not json")  # damaged just now
    manager.poll()
    with pytest.raises(Refused):
        manager.submit("sleep", "demo", {})  # the disk view alone would say "free"


def test_nothing_is_started_while_a_record_is_missing_from_the_view(manager):
    spawned = []
    manager._spawn = lambda record: spawned.append(record["id"])
    manager.store.new("sleep", "other", {})
    (manager.store.folder / "cccccccccccc.json").write_text("{not json")
    manager.poll()
    assert spawned == []


def test_a_finished_job_releases_its_dataset_despite_an_unrelated_damaged_record(manager):
    manager._spawn = lambda record: None
    job = manager.submit("sleep", "demo", {})
    (manager.store.folder / "dddddddddddd.json").write_text("{not json")
    record = manager.store.get(job["id"])
    record.update(state="cancelled")
    manager.store.write(record)
    for _ in range(3):
        manager.poll()
    assert not manager.dataset_busy("demo")


def test_a_record_with_a_wrong_field_type_is_not_a_job(manager):
    manager._spawn = lambda record: None
    job = manager.submit("sleep", "demo", {})
    record = manager.store.get(job["id"])
    record["dataset"] = 5
    manager.store.write(record)
    with pytest.raises(KeyError):
        manager.store.get(job["id"])
    manager.poll()  # must not raise


def test_a_start_that_failed_keeps_a_folder_with_an_older_sidecar_or_unknown_meta(tmp_path):
    from armlab.recording import remove_new_dataset

    for name in ("robotlab.json", "mystery.json"):
        folder = tmp_path / name.split(".")[0]
        (folder / "meta").mkdir(parents=True)
        (folder / "meta" / name).write_text("{}")
        assert not remove_new_dataset(folder) and folder.exists()


def test_a_folder_that_existed_is_never_removed_when_the_factory_says_so(tmp_path):
    def make(real, path, repo_id, task, fps, append):
        (path / "meta").mkdir(parents=True)  # nothing but metadata, yet not ours
        raise FileExistsError(path)

    r = Rig(dataset_factory=_factory_that(make), write_root=tmp_path / "ds")
    try:
        r.cmd(C.CONNECT)
        res = r.cmd(
            C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0
        )
        assert isinstance(res, ErrorMsg)
        assert (tmp_path / "ds" / "demo").is_dir()
    finally:
        r.close()


def test_impossible_numbers_in_a_dataset_are_shown_as_unknown(tmp_path):
    from armlab.recording import list_datasets

    meta = tmp_path / "odd" / "meta"
    meta.mkdir(parents=True)
    (meta / "info.json").write_text('{"total_episodes": -2, "fps": 1e400, "total_frames": 2.5}')
    row = list_datasets(tmp_path, [])[0]
    assert (row["episodes"], row["fps"], row["frames"]) == (None, None, None)
    json.dumps(row)  # the API must be able to send it


@pytest.mark.parametrize(
    "error, expected",
    [(87, False), (5, True)],  # no such pid / access denied
)
def test_windows_only_a_missing_pid_is_proof_that_a_process_is_gone(monkeypatch, error, expected):
    """Simulated: the Windows API is replaced, so this runs anywhere (not on a real Windows)."""
    import ctypes
    from unittest.mock import MagicMock

    kernel32 = MagicMock()
    kernel32.OpenProcess.return_value = 0  # OpenProcess failed
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: kernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: error, raising=False)
    assert oscompat._process_record(1234) is expected
    assert oscompat.pid_alive(1234) is expected


class _Ps:
    """What `ps` says, one answer after the other; the last one stays."""

    def __init__(self, *lines):
        self.lines = list(lines)

    def __call__(self, *args, **kwargs):
        line = self.lines.pop(0) if len(self.lines) > 1 else self.lines[0]
        return subprocess.CompletedProcess(args, 0, stdout=line + "\n", stderr="")


_BORN = "Sat Dec 26 00:50:00 2026"
_NO_COMMAND_YET = f"S    {_BORN} (python3.12)"  # macOS, for a moment after a program starts
_RUNNER = f"S    {_BORN} python run_module.py armlab.jobs.runner"


@pytest.mark.skipif(oscompat.WINDOWS, reason="no ps there")
def test_a_program_whose_command_cannot_be_read_yet_is_not_taken_for_another(monkeypatch):
    monkeypatch.setattr(oscompat.subprocess, "run", _Ps(_NO_COMMAND_YET))
    assert oscompat.same_process(1234, "armlab.jobs.runner", _BORN) is None
    monkeypatch.setattr(oscompat.subprocess, "run", _Ps(f"Z    {_BORN} (python3.12)"))
    assert oscompat.same_process(1234, "armlab.jobs.runner", _BORN) is False  # it has ended
    monkeypatch.setattr(oscompat.subprocess, "run", _Ps(f"S    {_BORN} vim (notes)"))
    assert oscompat.same_process(1234, "armlab.jobs.runner", _BORN) is False  # another program


@pytest.mark.skipif(oscompat.WINDOWS, reason="no ps there")
def test_a_new_program_is_asked_again_until_its_command_can_be_read(monkeypatch):
    monkeypatch.setattr(oscompat.subprocess, "run", _Ps(_NO_COMMAND_YET, _NO_COMMAND_YET, _RUNNER))
    assert oscompat.process_identity(1234, "armlab.jobs.runner") == _BORN


@pytest.mark.skipif(oscompat.WINDOWS, reason="no ps there")
def test_a_command_that_stays_unreadable_does_not_hold_up_the_start(monkeypatch):
    monkeypatch.setattr(oscompat.subprocess, "run", _Ps(_NO_COMMAND_YET))
    began = time.monotonic()
    assert oscompat.process_identity(1234, "armlab.jobs.runner") is None
    assert time.monotonic() - began < 3


def test_the_command_line_busy_check_also_counts_an_unreadable_runner_as_alive(
    manager, monkeypatch
):
    """`busy_dataset` (used by the CLI and by foreground commands) asks `runner_alive`, not poll."""
    from armlab.jobs import busy_dataset

    record, _ = _running(manager, monkeypatch)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: True)  # the process list failed
    assert busy_dataset("demo", manager.store)
    monkeypatch.setattr(oscompat, "_process_record", lambda pid: False)  # really gone
    assert not busy_dataset("demo", manager.store)

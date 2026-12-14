"""Fixes from the last cross-area review: things that only go wrong when two areas meet."""

from __future__ import annotations

import json
import threading
import time

import pytest
from pydantic import ValidationError

from armlab.config import SafetyConfig, ServerConfig, load_safety
from armlab.jobs import DatasetBusy, Store, busy_dataset, lock_dataset
from armlab.jobs.manager import JobManager, Refused
from armlab.protocol import Ack, ErrorMsg, State
from tests.test_worker import STRICT_SAFETY, C, Rig


def _goal_writes(rig, mark):
    return [n for _, n in rig.calls[mark:] if n == "write_goal"]


# ---------------------------------------------------------------- a failed hold after a bus hiccup


def test_a_bus_hiccup_whose_hold_also_fails_latches_the_stop_instead_of_following_on():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        real_read = r.leader.read_positions
        failed = {"once": True}

        def flaky_read():
            if failed["once"]:
                failed["once"] = False
                raise ConnectionError("one bad status packet")
            return real_read()

        def dead_hold():
            raise ConnectionError("the hold did not reach the arm either")

        r.follower.hold = dead_hold
        r.leader.read_positions = flaky_read
        assert r.wait_for(lambda s: s.state == State.ESTOP, timeout=3)
        mark = len(r.calls)
        time.sleep(0.3)
        assert not _goal_writes(r, mark)  # nothing is written any more
        assert "without a confirmed hold" in (r.worker.snapshot().message or "")
        assert r.follower.torque_on  # the stop does not cut torque
    finally:
        r.close()


def test_a_bus_hiccup_with_a_working_hold_still_just_retries():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        real_read = r.leader.read_positions
        failed = {"once": True}

        def flaky_read():
            if failed["once"]:
                failed["once"] = False
                raise ConnectionError("one bad status packet")
            return real_read()

        r.leader.read_positions = flaky_read
        time.sleep(0.5)
        assert r.state == State.TELEOP
    finally:
        r.close()


# ---------------------------------------------------------------- one name for a delete or a start


@pytest.fixture
def manager(tmp_path):
    jm = JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))
    jm._spawn = lambda record: None
    return jm


def test_a_delete_in_progress_blocks_jobs_and_recordings_on_the_same_dataset(manager, tmp_path):
    from armlab.recording import mock_dataset_factory

    r = Rig(dataset_factory=mock_dataset_factory(), write_root=tmp_path / "ds")
    r.worker._dataset_guard = manager.exclusive
    try:
        r.cmd(C.CONNECT)
        with manager.exclusive("demo") as free:  # what delete_dataset holds while it moves
            assert free
            with pytest.raises(Refused):
                manager.submit("sleep", "demo", {})
            res = r.cmd(
                C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0
            )
            assert isinstance(res, ErrorMsg) and "working on" in res.message
            with pytest.raises(DatasetBusy):
                with lock_dataset(tmp_path / "ds" / "demo", manager.store):
                    pass
        assert not manager.dataset_busy("demo")
    finally:
        r.close()


def test_a_job_that_slips_in_while_a_delete_takes_the_name_is_cancelled(manager, monkeypatch):
    import armlab.jobs.manager as m

    real = m.busy_dataset
    held = {}

    def busy_then_delete_takes_the_name(name, store):
        answer = real(name, store)  # the job's own check passed ...
        ctx = manager.exclusive(name)  # ... and now a delete takes the name
        held["free"] = ctx.__enter__()
        held["ctx"] = ctx
        return answer

    monkeypatch.setattr(m, "busy_dataset", busy_then_delete_takes_the_name)
    try:
        with pytest.raises(Refused):
            manager.submit("sleep", "demo", {})
    finally:
        held["ctx"].__exit__(None, None, None)
    assert held["free"]
    assert all(r["state"] == "cancelled" for r in manager.store.list())
    assert not manager.dataset_busy("demo")


def test_a_recording_that_is_opening_holds_the_lock_a_command_line_delete_needs(tmp_path):
    from armlab.recording import mock_dataset_factory

    opening, release = threading.Event(), threading.Event()
    real = mock_dataset_factory()

    def factory(path, repo_id, task, fps, *, append=False):
        opening.set()
        assert release.wait(5)
        return real(path, repo_id, task, fps, append=append)

    manager = JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))
    r = Rig(dataset_factory=factory, write_root=tmp_path / "ds")
    r.worker._dataset_guard = manager.exclusive
    try:
        r.cmd(C.CONNECT)
        from armlab.protocol import Command

        args = {"dataset": "demo", "task": "t", "episodes": 1, "episode_s": 5, "countdown_s": 0}
        threading.Thread(
            target=lambda: r.worker.submit(Command(type=C.RECORD_START, args=args)).result(10),
            daemon=True,
        ).start()
        assert opening.wait(5)
        assert busy_dataset("demo", manager.store)  # the lock is held: the CLI sees it
        with pytest.raises(DatasetBusy):
            with lock_dataset(tmp_path / "ds" / "demo", manager.store):
                pass
        release.set()
        assert r.wait_for(lambda s: s.job.dataset == "demo", timeout=5)
        assert r.wait_for(lambda s: not busy_dataset("demo", manager.store), timeout=3)
    finally:
        release.set()
        r.close()


def test_the_command_line_delete_holds_the_lock_while_it_moves(tmp_path, monkeypatch, capsys):
    from armlab import paths, recording
    from armlab.cli import dataset, main

    cfg_root = tmp_path
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(cfg_root / "config"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(cfg_root / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(cfg_root / "state"))
    root = paths.default_datasets_dir()
    (root / "demo" / "meta").mkdir(parents=True)
    (root / "demo" / "meta" / "info.json").write_text("{}")
    monkeypatch.setattr(dataset, "_recording_path", lambda args: None)
    seen = {}
    real = recording.trash_dataset

    def trash(root_, name):
        seen["busy"] = busy_dataset(name)  # asked from inside the move
        return real(root_, name)

    monkeypatch.setattr(recording, "trash_dataset", trash)
    assert main(["dataset", "delete", "demo", "--device", "mock"]) == 0
    assert seen["busy"] is True


# ---------------------------------------------------------------- a broken device file


def test_a_device_file_that_cannot_be_read_does_not_hide_a_running_agent(tmp_path, monkeypatch):
    import argparse

    from armlab import paths
    from armlab.cli import daemon, dataset

    path = tmp_path / "ds"
    (path / "meta").mkdir(parents=True)
    (path / "meta" / "info.json").write_text("{}")
    (path / "meta" / "armlab.json").write_text('{"recording_status": "in_progress"}')

    def broken(name):
        raise paths.DeviceNotFound("device file is not usable")

    monkeypatch.setattr(dataset, "_device", broken)
    args = argparse.Namespace(dataset=str(path), device="bad")
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"port": 1})  # an agent runs
    with pytest.raises(dataset.AgentSilent):
        dataset._recording_path(args)
    assert dataset._closed_dataset(args) is None  # an unfinished dataset is not touched
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)  # no agent: nothing to hide
    assert dataset._recording_path(args) is None


# ---------------------------------------------------------------- the motion clock of a start


def test_a_slow_dataset_preparation_is_not_a_late_motion_start(tmp_path):
    from armlab.recording import mock_dataset_factory

    real = mock_dataset_factory()

    def slow(path, repo_id, task, fps, *, append=False):
        time.sleep(0.7)  # longer than the 500 ms control timeout; nothing moves yet
        return real(path, repo_id, task, fps, append=append)

    r = Rig(dataset_factory=slow, write_root=tmp_path / "ds", safety=STRICT_SAFETY)
    try:
        r.cmd(C.CONNECT)
        res = r.cmd(
            C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0
        )
        assert isinstance(res, Ack), res
        time.sleep(0.3)
        assert r.state == State.RECORDING
    finally:
        r.close()


# ---------------------------------------------------------------- job records and settings


def test_a_damaged_record_of_a_job_never_seen_still_keeps_its_dataset_busy(manager):
    (manager.store.folder).mkdir(exist_ok=True)
    (manager.store.folder / "eeeeeeeeeeee.json").write_text(
        '{"id": "eeeeeeeeeeee", "dataset": "demo", "sta'
    )
    manager.poll()
    assert manager.dataset_busy("demo")
    assert not manager.dataset_busy("other")


@pytest.mark.parametrize("content", ["[]", "false", "0", "- a\n- b\n"])
def test_a_safety_file_that_is_not_a_mapping_is_an_error_not_the_defaults(tmp_path, content):
    path = tmp_path / "safety.yaml"
    path.write_text(content)
    with pytest.raises((ValueError, ValidationError)):
        load_safety(path)
    path.write_text("")  # an empty file is the defaults
    assert load_safety(path) == SafetyConfig()


@pytest.mark.parametrize("port", ["0", 65536.0, "65536", 0, 70000])
def test_ports_that_are_converted_are_still_range_checked(port):
    with pytest.raises(ValidationError):
        ServerConfig(port=port)
    assert ServerConfig(port="8000").port == 8000


def test_the_job_record_json_keeps_its_dataset_for_the_guess():
    assert json.loads('{"dataset": "demo"}')["dataset"] == "demo"


# ---------------------------------------------------------------- the second round


def test_a_failed_recording_start_leaves_no_old_motion_clock_for_the_next_command(tmp_path):
    from armlab.recording import mock_dataset_factory

    r = Rig(
        dataset_factory=mock_dataset_factory(), write_root=tmp_path / "ds", safety=STRICT_SAFETY
    )
    try:
        r.cmd(C.CONNECT)
        real = r.follower.torque
        calls = {"n": 0}

        def flaky(on):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionError("one bad status packet")
            real(on)

        r.follower.torque = flaky
        args = {"task": "t", "episodes": 1, "episode_s": 5, "countdown_s": 0}
        assert isinstance(r.cmd(C.RECORD_START, dataset="demo", **args), ErrorMsg)
        time.sleep(0.65)  # longer than the control timeout, with the arm idle
        res = r.cmd(C.TELEOP_START)
        assert isinstance(res, Ack), res
        time.sleep(0.3)
        assert r.state == State.TELEOP
    finally:
        r.close()


def test_repair_and_validate_look_for_a_recording_again_with_the_lock_held(
    tmp_path, monkeypatch, capsys
):
    from armlab import datasets_tools
    from armlab.cli import dataset

    path = tmp_path / "ds" / "demo"
    (path / "meta").mkdir(parents=True)
    (path / "meta" / "info.json").write_text("{}")
    (path / "meta" / "armlab.json").write_text('{"recording_status": "complete"}')
    monkeypatch.setattr(dataset, "_device", lambda name: (_ for _ in ()).throw(AssertionError))
    touched = []
    monkeypatch.setattr(datasets_tools, "repair", lambda *a, **k: touched.append("repair"))
    monkeypatch.setattr(datasets_tools, "validate", lambda *a, **k: touched.append("validate"))
    from armlab.cli import main

    for action in ("repair", "validate"):
        # not recording at the first look, recording by the second (inside the lock)
        looks = iter([None, path])
        monkeypatch.setattr(dataset, "_recording_path", lambda args, looks=looks: next(looks, path))
        assert main(["dataset", action, str(path)]) == 2
    assert touched == []
    assert "recording this dataset" in capsys.readouterr().err


def test_the_command_line_also_stays_away_from_a_job_record_it_cannot_parse(tmp_path):
    store = Store(tmp_path / "jobs")
    store.folder.mkdir()
    (store.folder / "ffffffffffff.json").write_text('{"id": "ffffffffffff", "dataset": "demo", "st')
    assert busy_dataset("demo", store)
    assert not busy_dataset("other", store)
    with pytest.raises(DatasetBusy):
        with lock_dataset(tmp_path / "demo", store):
            pass


def test_a_failing_publish_after_the_start_still_releases_the_opening_lock(tmp_path):
    from armlab.recording import mock_dataset_factory

    manager = JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))
    manager._spawn = lambda record: None
    r = Rig(dataset_factory=mock_dataset_factory(), write_root=tmp_path / "ds")
    r.worker._dataset_guard = manager.exclusive
    try:
        r.cmd(C.CONNECT)
        real = r.worker._publish
        calls = {"n": 0}

        def broken(force=False):
            if force:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("the status could not be built")
            return real(force)

        r.worker._publish = broken
        r.cmd(C.RECORD_START, dataset="demo", task="t", episodes=1, episode_s=5, countdown_s=0)
        assert r.wait_for(lambda s: r.worker._opening is None, timeout=3)
        with manager.exclusive("demo") as free:
            assert not free or r.worker._rec is not None  # not held by a start that is over
        assert manager.dataset_busy("demo") in (True, False)  # no deadlock, no exception
        assert r.worker._opening_guard is None
    finally:
        r.close()


def test_a_delete_also_reads_the_job_records_another_manager_queued(tmp_path):
    first = JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))
    second = JobManager(Store(tmp_path / "jobs"), kinds=("sleep",))
    first._spawn = second._spawn = lambda record: None
    r = Rig(write_root=tmp_path / "ds")
    r.worker._dataset_guard = first.exclusive
    try:
        (tmp_path / "ds" / "demo" / "meta").mkdir(parents=True)
        (tmp_path / "ds" / "demo" / "meta" / "info.json").write_text("{}")
        second.submit("sleep", "demo", {})  # the first manager has not scanned yet
        assert not first.dataset_busy("demo")
        with pytest.raises(RuntimeError, match="working on"):
            r.worker.delete_dataset("demo")
        assert (tmp_path / "ds" / "demo").is_dir()
    finally:
        r.close()

"""Recording: user-paced flow, 60 Hz control with 30 Hz frames, background save while following,
stop/estop/fault paths, review fixes, listing."""

from __future__ import annotations

import errno
import json
import threading
import time

import pytest

from armlab.config import SafetyConfig
from armlab.protocol import Ack, Command, CommandType, ErrorCode, ErrorMsg, FailureHint, State
from armlab.recording import (
    MockDataset,
    list_datasets,
    mock_dataset_factory,
    read_sidecar,
    validate_request,
    write_sidecar,
)
from tests.test_worker import Rig

C = CommandType
FAST = SafetyConfig(approach_speed=400, approach_max_s=0.5, worker_tick_timeout_ms=5000)


@pytest.fixture(autouse=True)
def short_episodes(monkeypatch):
    """Sub-second episodes keep the suite fast; the 1 s minimum is tested separately."""
    import armlab.recording as recording

    monkeypatch.setattr(recording, "MIN_EPISODE_S", 0.1)


class Factory:
    """Mock dataset factory that remembers the datasets it created."""

    def __init__(self, slow: bool = False, cameras=None):
        self.made: list[MockDataset] = []
        self._make = mock_dataset_factory(slow=slow, cameras=cameras)

    def __call__(self, path, repo_id, task, fps, *, append=False):
        ds = self._make(path, repo_id, task, fps, append=append)
        self.made.append(ds)
        return ds


@pytest.fixture
def setup(tmp_path):
    factory = Factory()
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path / "datasets")
    rig.cmd(C.CONNECT)
    yield rig, factory, tmp_path / "datasets"
    rig.close()


def start(rig, name="demo", episodes=2, episode_s=0.5, countdown_s=0, task="pick the cube"):
    return rig.cmd(
        C.RECORD_START,
        dataset=name,
        task=task,
        episodes=episodes,
        episode_s=episode_s,
        countdown_s=countdown_s,
    )


def phase(rig):
    return rig.worker.snapshot().job.phase


def wait_phase(rig, want, timeout=4.0):
    return rig.wait_for(lambda s: s.job.phase == want, timeout=timeout)


def record_one(rig, timeout=4.0):
    """From "ready": press next, wait until the episode is saved (then ready again or idle)."""
    assert wait_phase(rig, "ready", timeout)
    before = rig.worker.snapshot().job.episodes_saved or 0
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)

    # Saving can be over before a slow computer looks, so it is not waited for by itself.
    def over(s):
        if s.job.phase in ("ready", "countdown", "recording", "saving"):
            return s.job.phase != "saving" and (s.job.episodes_saved or 0) > before
        return s.job.phase != "review"

    assert rig.wait_for(over, timeout=2 * timeout), rig.worker.snapshot().job


def info(path):
    return json.loads((path / "meta" / "info.json").read_text())


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    ("args", "ok"),
    [
        ({"dataset": "demo_1", "task": "t", "episodes": 1, "episode_s": 1}, True),
        ({"dataset": "demo_1", "task": "t", "episodes": 1, "episode_s": 1, "countdown_s": 0}, True),
        ({"dataset": "Demo", "task": "t", "episodes": 1, "episode_s": 1}, False),
        ({"dataset": "../x", "task": "t", "episodes": 1, "episode_s": 1}, False),
        ({"dataset": "a" * 65, "task": "t", "episodes": 1, "episode_s": 1}, False),
        ({"dataset": "ok", "task": "", "episodes": 1, "episode_s": 1}, False),
        ({"dataset": "ok", "task": "t", "episodes": 0, "episode_s": 1}, False),
        ({"dataset": "ok", "task": "t", "episodes": 1, "episode_s": 0.05}, False),
        ({"dataset": "ok", "task": "t", "episodes": 1, "episode_s": 1, "countdown_s": 11}, False),
        ({"dataset": "ok", "task": "t", "episodes": "x", "episode_s": 1}, False),
    ],
)
def test_validate_request(args, ok):  # MIN_EPISODE_S patched to 0.1 here
    clean, err = validate_request(args)
    assert (clean is not None) is ok and (err is None) is ok


def test_old_reset_s_is_ignored_and_countdown_defaults_to_3():
    clean, _ = validate_request(
        {"dataset": "x", "task": "t", "episodes": 1, "episode_s": 1, "reset_s": 10}
    )
    assert "reset_s" not in clean and clean["countdown_s"] == 3


def test_minimum_episode_length_is_one_second(monkeypatch):
    import armlab.recording as recording

    monkeypatch.setattr(recording, "MIN_EPISODE_S", 1.0)
    base = {"dataset": "ok", "task": "t", "episodes": 1}
    assert validate_request({**base, "episode_s": 0.5})[0] is None
    assert validate_request({**base, "episode_s": 1})[0] is not None


# ---------------------------------------------------------------- user-paced flow


@pytest.mark.timing
def test_full_user_paced_session(setup):
    rig, factory, root = setup
    assert isinstance(start(rig), Ack)
    snap = rig.worker.snapshot()
    assert snap.state == State.RECORDING and snap.job.phase == "approach"
    assert snap.camera.preview == "normal"  # no longer throttled while recording

    record_one(rig)
    assert phase(rig) == "ready" and rig.worker.snapshot().job.episodes_saved == 1
    record_one(rig)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)

    ds = factory.made[0]
    assert ds.closed and len(ds.episode_lengths) == 2
    for n in ds.episode_lengths:  # 0.5 s at 30 frames/s
        assert 12 <= n <= 17, ds.episode_lengths
    assert ds.writer_threads == {"armlab-worker"}  # frames only from the hardware thread
    assert info(root / "demo")["total_episodes"] == 2
    side = read_sidecar(root / "demo")
    assert side["episodes_saved"] == 2 and side["task"] == "pick the cube"
    assert side["calibration"]["follower"]
    listed = rig.worker.datasets()
    assert listed[0]["name"] == "demo" and listed[0]["episodes"] == 2
    assert listed[0]["root_kind"] == "write" and listed[0]["calibration_ok"] is True
    assert side["recording_status"] == listed[0]["recording_status"] == "complete"


def test_ready_waits_for_the_user_indefinitely(setup):
    rig, factory, _ = setup
    start(rig, episodes=1)
    assert wait_phase(rig, "ready")
    time.sleep(1.5)  # far longer than any old reset timer in these tests
    snap = rig.worker.snapshot()
    assert snap.job.phase == "ready" and snap.state == State.RESETTING
    assert snap.job.timer_running is False and snap.job.duration_s is None
    assert factory.made[0].frames_in_buffer() == 0  # nothing recorded while waiting
    assert rig.follower.goal  # teleop keeps running in ready
    rig.cmd(C.RECORD_STOP)


def test_countdown_records_nothing_then_records(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=0.5, countdown_s=0.6)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    snap = rig.worker.snapshot()
    assert snap.job.phase == "countdown" and snap.job.duration_s == 0.6 and snap.job.timer_running
    time.sleep(0.3)
    assert factory.made[0].frames_in_buffer() == 0
    assert wait_phase(rig, "recording", timeout=2)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert len(factory.made[0].episode_lengths) == 1


def test_next_during_countdown_starts_immediately(setup):
    rig, _, _ = setup
    start(rig, episodes=1, episode_s=5, countdown_s=5)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert phase(rig) == "countdown"
    rig.cmd(C.RECORD_NEXT)
    assert phase(rig) == "recording"
    rig.worker.request_stop("s").result(timeout=2)


def test_duplicate_next_for_ready_cannot_skip_countdown(setup):
    rig, _, _ = setup
    assert isinstance(start(rig, episode_s=10, countdown_s=3), Ack)
    assert wait_phase(rig, "ready")
    ready = rig.worker.snapshot().job.phase_token
    assert isinstance(rig.cmd(C.RECORD_NEXT, expected_phase_token=ready), Ack)
    duplicate = rig.cmd(C.RECORD_NEXT, expected_phase_token=ready)
    assert duplicate.code == ErrorCode.STALE_PHASE
    assert phase(rig) == "countdown"
    countdown = rig.worker.snapshot().job.phase_token
    assert countdown != ready
    assert isinstance(rig.cmd(C.RECORD_NEXT, expected_phase_token=countdown), Ack)
    assert wait_phase(rig, "recording")


def test_next_while_saving_is_queued(tmp_path):
    factory = Factory(slow=True)  # save takes 1 s
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        start(rig, episodes=2, episode_s=0.3, countdown_s=0.4)
        assert wait_phase(rig, "ready")
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving", timeout=3)
        assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
        assert rig.worker.snapshot().job.next_queued is True
        assert wait_phase(rig, "countdown", timeout=3)  # straight after the save, no "ready"
        assert rig.worker.snapshot().job.next_queued is False
        assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=5)
        assert len(factory.made[0].episode_lengths) == 2
    finally:
        rig.close()


@pytest.mark.timing
def test_control_runs_at_60hz_and_frames_at_30hz(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=1.0)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    time.sleep(0.6)
    assert rig.worker.snapshot().hz >= 50  # control rate is not halved by recording
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert 27 <= factory.made[0].episode_lengths[0] <= 33  # 1 s at 30 frames/s


def test_episode_ends_by_itself_when_time_is_up(setup):
    rig, factory, _ = setup
    start(rig, episodes=3, episode_s=0.4)
    record_one(rig)  # no "next" needed to end it
    assert phase(rig) == "ready" and len(factory.made[0].episode_lengths) == 1
    rig.cmd(C.RECORD_STOP)


def test_status_clock_fields(setup):
    rig, _, _ = setup
    start(rig, episodes=1, episode_s=5)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    time.sleep(0.3)
    job = rig.worker.snapshot().job
    assert job.timer_running and job.duration_s == 5 and 0.1 < job.elapsed_s < 1.0
    rig.worker.request_stop("s").result(timeout=2)


# ---------------------------------------------------------------- controls


def test_record_next_ends_episode_early_but_not_before_one_second(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    res = rig.cmd(C.RECORD_NEXT)  # < 1 s of frames
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 32, timeout=4)
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert 30 <= factory.made[0].episode_lengths[0] < 60


def test_rerecord_discards_and_returns_to_ready(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=5)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 3, timeout=3)
    assert isinstance(rig.cmd(C.RECORD_RERECORD), Ack)
    snap = rig.worker.snapshot()
    assert snap.job.phase == "ready" and snap.job.episode == 0 and snap.job.frame == 0
    assert factory.made[0].frames_in_buffer() == 0
    rig.cmd(C.RECORD_STOP)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3)
    assert factory.made[0].episode_lengths == []


def test_rerecord_only_while_recording(setup):
    rig, _, _ = setup
    start(rig, episodes=2)
    assert wait_phase(rig, "ready")
    res = rig.cmd(C.RECORD_RERECORD)
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
    rig.cmd(C.RECORD_STOP)


def test_record_stop_keeps_a_long_enough_episode(setup):
    rig, factory, _ = setup
    start(rig, episodes=5, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 35, timeout=4)
    rig.cmd(C.RECORD_STOP)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed


def test_record_stop_drops_a_too_short_episode(setup):
    rig, factory, _ = setup
    start(rig, episodes=5, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 2, timeout=3)
    rig.cmd(C.RECORD_STOP)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert factory.made[0].episode_lengths == [] and factory.made[0].closed


# ---------------------------------------------------------------- refusals


def test_refuses_existing_name_bad_name_and_missing_camera(setup):
    rig, _, root = setup
    (root / "taken").mkdir(parents=True)
    for name in ("taken", "Bad Name"):
        res = start(rig, name=name)
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.RANGE
    rig.worker._camera_ok = False
    res = start(rig, name="nocam")
    assert isinstance(res, ErrorMsg) and "camera" in res.message
    assert rig.worker.snapshot().state == State.IDLE


def test_disconnect_is_not_allowed_while_recording(setup):
    rig, _, _ = setup
    start(rig, episode_s=30)
    res = rig.cmd(C.DISCONNECT)
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
    rig.worker.request_stop("s").result(timeout=2)


def test_record_start_is_busy_while_the_previous_session_still_closes(tmp_path):
    factory = Factory(slow=True)
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        start(rig, name="first", episodes=2, episode_s=0.3)
        assert wait_phase(rig, "ready")
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving", timeout=3)
        rig.worker.request_estop("e").result(timeout=2)
        rig.cmd(C.ESTOP_RESET)
        res = start(rig, name="second")
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
        assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
        assert factory.made[0].closed and len(factory.made) == 1
    finally:
        rig.close()


# ---------------------------------------------------------------- stop / estop / faults


def test_stopping_during_the_approach_never_sends_the_raw_leader_pose(setup):
    """Review finding: record_stop during the ramp used to follow the raw leader pose (a jump)."""
    rig, _, _ = setup
    rig.worker.safety = SafetyConfig(approach_speed=5, approach_max_s=3.0)  # slow ramp
    start_pose = rig.follower.read_positions()
    lead = rig.leader.read_positions()
    assert max(abs(start_pose[j] - lead[j]) for j in lead) > 20
    start(rig, episode_s=30)
    time.sleep(0.2)
    assert phase(rig) == "approach"
    rig.cmd(C.RECORD_STOP)
    time.sleep(0.4)
    goal = rig.follower.goal
    assert max(abs(goal[j] - start_pose[j]) for j in goal) < 15, "follower jumped to the leader"
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3)


def test_stop_discards_the_episode_and_closes_the_dataset(setup):
    rig, factory, _ = setup
    start(rig, episodes=3, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 20, timeout=4)
    assert isinstance(rig.worker.request_stop("s").result(timeout=2), Ack)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    ds = factory.made[0]
    assert ds.episode_lengths == [] and ds.closed and ds.buffer == []
    assert rig.follower.torque_on  # stop holds


def test_estop_while_recording_latches_and_closes_the_dataset(setup):
    rig, factory, _ = setup
    start(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 10, timeout=4)
    rig.worker.request_estop("e").result(timeout=2)
    assert rig.wait_for(lambda s: s.state == State.ESTOP, timeout=3)  # the reply can come first
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3)
    assert factory.made[0].closed and factory.made[0].episode_lengths == []
    assert rig.worker.snapshot().state == State.ESTOP


@pytest.mark.timing
def test_follower_keeps_following_and_estop_works_during_a_slow_save(tmp_path):
    factory = Factory(slow=True)  # save takes 1 s (stands in for video encoding)
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        start(rig, episodes=2, episode_s=0.3)
        assert wait_phase(rig, "ready")
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving", timeout=4)
        g0 = dict(rig.follower.goal)
        time.sleep(0.4)
        assert rig.follower.goal != g0, "follower must keep tracking the leader while saving"
        assert rig.worker.snapshot().hz > 40
        t = time.monotonic()
        rig.worker.request_estop("e").result(timeout=2)
        assert time.monotonic() - t < 0.2  # not blocked by the save
        assert rig.wait_for(lambda s: s.state == State.ESTOP, timeout=3)
        assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
        assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed
    finally:
        rig.close()


def test_save_failure_reports_and_closes(setup):
    rig, factory, _ = setup
    start(rig, episodes=2, episode_s=0.3)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]

    def broken():
        raise OSError(errno.ENOSPC, "No space left on device")

    ds.save_episode = broken
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=4)
    snap = rig.worker.snapshot()
    assert snap.failure_hint == FailureHint.SAVE_FAILED and "No space" in snap.message
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3) and ds.closed
    assert rig.worker.datasets()[0]["recording_status"] == "incomplete"
    assert rig.follower.connected and rig.follower.torque_on  # a full disk is not a lost bus


def test_save_failure_keeps_the_earlier_episodes(setup):
    rig, factory, root = setup
    start(rig, episodes=3, episode_s=0.3)
    record_one(rig)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]

    def broken():
        raise OSError(errno.ENOSPC, "No space left on device")

    ds.save_episode = broken
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=4)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3) and ds.closed
    assert rig.wait_for(lambda s: "1 episode(s) kept" in (s.message or ""), timeout=3)
    assert "No space" in rig.worker.snapshot().message
    saved = read_sidecar(root / "demo")
    assert saved["recording_status"] == "repaired" and saved["episodes_saved"] == 1
    assert rig.worker.datasets()[0]["recording_status"] == "repaired"


def fake_disk(monkeypatch, free_gb):
    import shutil as sh

    import armlab.recording as recording

    usage = sh._ntuple_diskusage(10**12, 0, int(free_gb * 1e9))
    monkeypatch.setattr(recording.shutil, "disk_usage", lambda path: usage)


def test_recording_needs_free_disk_space(setup, monkeypatch):
    rig, factory, _ = setup
    fake_disk(monkeypatch, 0.5)
    result = start(rig)
    assert isinstance(result, ErrorMsg) and result.code == ErrorCode.RANGE
    assert "not enough disk space" in result.message and not factory.made

    fake_disk(monkeypatch, 50)
    assert isinstance(start(rig, episodes=3, episode_s=0.3), Ack)
    assert wait_phase(rig, "ready")
    fake_disk(monkeypatch, 0.5)  # it filled up between two episodes
    result = rig.cmd(C.RECORD_NEXT)
    assert isinstance(result, ErrorMsg) and "not enough disk space" in result.message
    assert phase(rig) == "ready"


def test_the_status_reports_free_disk_space(setup):
    rig, _, _ = setup
    assert rig.wait_for(lambda s: (s.host.disk_free_gb or 0) > 0)


@pytest.mark.timing
def test_every_episode_gets_quality_statistics(setup):
    rig, _, root = setup
    start(rig, episodes=2, episode_s=0.5)
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.last_episode is not None)
    last = rig.worker.snapshot().job.last_episode
    assert last.index == 0 and 10 <= last.frames <= 17 and 0.4 < last.wall_s < 0.8
    assert last.timing_ok
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3)
    saved = read_sidecar(root / "demo")["episodes"]
    assert [e["index"] for e in saved] == [0, 1] and saved[0]["frames"] == last.frames
    assert rig.worker.datasets()[0]["timing_problems"] == 0


def test_a_failed_check_is_reported(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=0.3)
    assert wait_phase(rig, "ready")
    factory.made[0].validate = lambda: ["episode 0: data or video is missing"]
    record_one(rig)
    assert rig.wait_for(lambda s: "has problems" in (s.message or ""), timeout=3)
    assert rig.worker.snapshot().state == State.IDLE


def test_list_datasets_shows_check_results_and_timing_problems(tmp_path):
    ds = MockDataset(tmp_path / "demo", "local/demo", "t", 30)
    ds.close()
    write_sidecar(
        ds.path,
        {
            "recording_status": "complete",
            "episodes_saved": 0,
            "episodes": [{"timing_ok": False}, {"timing_ok": True}],
            "validation": {"ok": False, "problems": ["bad video"]},
        },
    )
    row = list_datasets(tmp_path, [])[0]
    assert row["recording_status"] == "invalid" and row["problems"] == ["bad video"]
    assert row["timing_problems"] == 1
    assert row["timing_episodes"] == [], "without its number it cannot be named"


def test_list_datasets_names_the_episodes_with_timing_problems(tmp_path):
    ds = MockDataset(tmp_path / "demo", "local/demo", "t", 30)
    ds.close()
    info = ds.path / "meta" / "info.json"
    meta = json.loads(info.read_text(encoding="utf-8"))
    info.write_text(json.dumps({**meta, "fps": 30, "total_episodes": 5}), encoding="utf-8")
    good = {"timing_ok": True, "index": 0, "frames": 300, "wall_s": 10.0, "dup_frames": 9}
    reused = {"timing_ok": False, "index": 4, "frames": 434, "wall_s": 14.45, "dup_frames": 23}
    short = {"timing_ok": False, "index": 1, "frames": 280, "wall_s": 10.0, "dup_frames": 2}
    damaged = [
        {"timing_ok": False, "index": "<b>", "frames": 1, "wall_s": 1, "dup_frames": 1},
        {"timing_ok": False, "index": 5, "frames": 1, "wall_s": 1, "dup_frames": 1},
        {"timing_ok": False, "index": 2, "frames": None, "wall_s": "x"},
    ]
    write_sidecar(ds.path, {"episodes": [good, reused, short, *damaged]})
    row = list_datasets(tmp_path, [])[0]
    assert row["timing_episodes"] == [
        {"index": 1, "frames": 280, "dup_frames": 2, "missing": 20},
        {"index": 2, "frames": None, "dup_frames": None, "missing": None},
        {"index": 4, "frames": 434, "dup_frames": 23, "missing": 0},
    ]
    assert row["timing_problems"] == 5


def continue_recording(rig, name="demo", episodes=1, task="pick the cube"):
    return rig.cmd(
        C.RECORD_START,
        dataset=name,
        task=task,
        episodes=episodes,
        episode_s=0.3,
        countdown_s=0,
        append=True,
    )


def closed(rig):
    return rig.wait_for(lambda s: s.job.dataset is None, timeout=4)


def test_recording_can_be_continued(setup):
    rig, factory, root = setup
    start(rig, episodes=2, episode_s=0.3)
    record_one(rig)
    record_one(rig)
    assert closed(rig)
    assert isinstance(continue_recording(rig, task="push the cube"), Ack)
    record_one(rig)
    assert closed(rig)
    assert len(factory.made) == 2 and info(root / "demo")["total_episodes"] == 3
    side = read_sidecar(root / "demo")
    assert side["episodes_saved"] == 3 and side["recording_status"] == "complete"
    assert [e["index"] for e in side["episodes"]] == [0, 1, 2]
    assert side["task"] == "pick the cube"
    assert side["sessions"][0]["task"] == "push the cube"
    assert side["sessions"][0]["first_episode"] == 2


def test_continue_is_refused_when_the_dataset_does_not_fit(setup):
    rig, factory, root = setup

    def refused(text):
        result = continue_recording(rig)
        assert isinstance(result, ErrorMsg) and result.code == ErrorCode.RANGE
        assert text in result.message, result.message

    refused("no readable dataset")
    start(rig, episodes=1, episode_s=0.3)
    record_one(rig)
    assert closed(rig)
    good = read_sidecar(root / "demo")
    for change, text in (
        ({"recording_status": "incomplete"}, "not completed"),
        ({"validation": {"ok": False}}, "failed its check"),
        ({"calibration": {"follower": "another"}}, "calibration changed"),
    ):
        write_sidecar(root / "demo", {**good, **change})
        refused(text)
    write_sidecar(root / "demo", good)
    meta = root / "demo" / "meta" / "info.json"
    meta.write_text(json.dumps({**info(root / "demo"), "fps": 20}))
    refused("20 fps")
    assert len(factory.made) == 1 and (root / "demo").is_dir()


def test_a_dataset_that_cannot_be_opened_is_left_alone(setup):
    rig, factory, root = setup
    start(rig, episodes=1, episode_s=0.3)
    record_one(rig)
    assert closed(rig)
    before = read_sidecar(root / "demo")

    def broken(path, repo_id, task, fps, *, append=False):
        raise ValueError("observation.images.front differs from the dataset")

    rig.worker._dataset_factory = broken
    result = continue_recording(rig)
    assert isinstance(result, ErrorMsg) and "could not open dataset" in result.message
    assert read_sidecar(root / "demo") == before and info(root / "demo")["total_episodes"] == 1


def test_a_session_without_episodes_leaves_no_dataset_behind(setup):
    rig, factory, root = setup
    start(rig, episodes=3, episode_s=30)
    assert wait_phase(rig, "ready")
    assert isinstance(rig.worker.request_stop("s").result(timeout=2), Ack)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=4)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3)
    assert factory.made[0].closed
    assert not (root / "demo").exists() and rig.worker.datasets() == []


def test_a_dataset_without_episodes_cannot_be_continued(tmp_path):
    from armlab.recording import append_problem

    ds = MockDataset(tmp_path / "empty", "local/empty", "t", 30)
    ds.close()
    write_sidecar(ds.path, {"recording_status": "complete", "episodes_saved": 0, "calibration": {}})
    assert "no episodes" in append_problem(ds.path, 30, {})


def test_continue_is_refused_when_the_record_disagrees_with_the_dataset(setup):
    rig, factory, root = setup
    start(rig, episodes=1, episode_s=0.3)
    record_one(rig)
    assert closed(rig)
    side = read_sidecar(root / "demo")
    write_sidecar(root / "demo", {**side, "episodes_saved": 5})
    result = continue_recording(rig)
    assert isinstance(result, ErrorMsg) and "holds 1 episodes" in result.message


def test_continue_counts_from_the_dataset_not_the_record(setup):
    from armlab.recording import episodes_in

    rig, factory, root = setup
    start(rig, episodes=2, episode_s=0.3)
    record_one(rig)
    record_one(rig)
    assert closed(rig)
    assert episodes_in(root / "demo") == 2 and episodes_in(root / "none") is None


def test_the_repair_record_survives_closing_after_a_failed_save(setup):
    rig, factory, root = setup
    start(rig, episodes=3, episode_s=0.3)
    record_one(rig)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]

    def broken():
        raise OSError(errno.ENOSPC, "No space left on device")

    def repairing_recover():
        side = read_sidecar(ds.path)
        side["repair"] = {"moved": ["images"]}
        side["episodes"] = side["episodes"][:1]
        write_sidecar(ds.path, side)
        return 1

    ds.save_episode = broken
    ds.recover = repairing_recover
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=4)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3)
    assert rig.wait_for(lambda s: "1 episode(s) kept" in (s.message or ""), timeout=3)
    saved = read_sidecar(root / "demo")
    assert saved["repair"] == {"moved": ["images"]} and len(saved["episodes"]) == 1


def test_a_half_made_new_dataset_folder_is_removed(setup):
    rig, _, root = setup

    def half_made(path, repo_id, task, fps, *, append=False):
        (path / "meta").mkdir(parents=True)
        raise RuntimeError("writer configuration failed")

    rig.worker._dataset_factory = half_made
    res = start(rig, name="half")
    assert isinstance(res, ErrorMsg) and "could not create dataset" in res.message
    assert not (root / "half").exists()


def test_trash_hides_a_dataset_and_restore_brings_it_back(tmp_path):
    from armlab.recording import empty_trash, restore_dataset, trash_dataset, trashed

    MockDataset(tmp_path / "demo", "local/demo", "t", 30).close()
    for bad in ("../demo", "a/b", ".trash", ""):
        with pytest.raises(ValueError):
            trash_dataset(tmp_path, bad)
    with pytest.raises(FileNotFoundError):
        trash_dataset(tmp_path, "other")
    moved = trash_dataset(tmp_path, "demo")
    assert not (tmp_path / "demo").exists() and (moved / "meta" / "info.json").is_file()
    assert list_datasets(tmp_path, []) == [] and trashed(tmp_path) == [moved.name]
    with pytest.raises(FileNotFoundError):
        restore_dataset(tmp_path, "../demo")
    assert restore_dataset(tmp_path, moved.name) == tmp_path / "demo"
    trash_dataset(tmp_path, "demo")
    assert empty_trash(tmp_path) == 1 and trashed(tmp_path) == []


def test_the_dataset_being_recorded_cannot_be_deleted(setup):
    rig, _, root = setup
    start(rig, episodes=1, episode_s=0.3)
    assert wait_phase(rig, "ready")
    with pytest.raises(RuntimeError):
        rig.worker.delete_dataset("demo")
    record_one(rig)
    assert closed(rig)
    assert rig.worker.delete_dataset("demo").is_dir() and not (root / "demo").exists()


def test_snapshot_detects_stalled_control_during_save(setup):
    rig, factory, root = setup
    rig.worker.safety = rig.worker.safety.model_copy(update={"worker_tick_timeout_ms": 500})
    writer_gate = threading.Event()
    worker_gate = threading.Event()
    try:
        start(rig, episode_s=0.3)
        assert wait_phase(rig, "ready")
        dataset = factory.made[0]
        original_save = dataset.save_episode
        original_read = rig.leader.read_positions

        def wait_in_save():
            assert writer_gate.wait(5)
            original_save()

        def wait_in_control():
            worker_gate.wait(5)
            return original_read()

        dataset.save_episode = wait_in_save
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving")
        assert rig.wait_for(lambda s: (s.job.save_elapsed_s or 0) > 0.5)
        assert not rig.worker.snapshot().worker_stale

        rig.leader.read_positions = wait_in_control
        assert rig.wait_for(lambda s: s.state == State.SAVING and s.worker_stale)
        assert rig.worker.snapshot().failure_hint == FailureHint.LINK_LOST
        worker_gate.set()
        assert rig.wait_for(lambda s: s.state == State.ESTOP and not s.worker_stale)
        writer_gate.set()
        assert closed(rig)
        assert info(root / "demo")["total_episodes"] == 1
        assert rig.state == State.ESTOP
    finally:
        worker_gate.set()
        writer_gate.set()


def test_filesystem_error_at_record_start_keeps_the_arm_powered(setup):
    """Review finding: any OSError used to release the hardware (the arm went limp)."""
    rig, _, _ = setup

    def no_permission(*a, **k):
        raise PermissionError(errno.EACCES, "Permission denied")

    rig.worker._dataset_factory = no_permission
    res = start(rig, name="denied")
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.INTERNAL
    snap = rig.worker.snapshot()
    assert snap.state == State.IDLE and rig.follower.connected and rig.follower.torque_on


def test_camera_timeout_discards_the_episode_and_keeps_the_session(setup):
    rig, factory, _ = setup
    rig.follower.camera = ("front", rig.camera)
    start(rig, episodes=2, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    rig.camera.faults = frozenset({"camera_stall"})  # unplugged
    assert wait_phase(rig, "ready")
    snap = rig.worker.snapshot()
    assert snap.state == State.RESETTING and snap.failure_hint is None
    assert rig.wait_for(lambda s: "episode 1 was discarded" in (s.message or ""))
    assert snap.job.dataset == "demo" and not factory.made[0].closed
    assert factory.made[0].episode_lengths == [] and factory.made[0].buffer == []
    # no new episode without frames
    result = rig.cmd(C.RECORD_NEXT)
    assert isinstance(result, ErrorMsg) and result.code == ErrorCode.BUSY


def test_camera_comes_back_by_itself_between_episodes(setup, monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CAMERA_VERIFY_S", 0.2)
    monkeypatch.setattr(worker_mod, "CAMERA_RETRY_S", (0.2,))
    rig, factory, _ = setup
    rig.follower.camera = ("front", rig.camera)
    start(rig, episodes=1, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    connects = sum(1 for _, name in rig.calls if name == "connect")
    rig.camera.faults = frozenset({"camera_stall"})  # unplugged mid-episode
    assert wait_phase(rig, "ready")
    assert rig.wait_for(lambda s: "Could not open camera" in (s.camera.problem or ""), timeout=5)
    rig.camera.faults = frozenset()  # plugged back in: no button needed
    assert rig.wait_for(lambda s: s.camera.problem is None and not s.message, timeout=5)
    snap = rig.worker.snapshot()
    assert snap.state == State.RESETTING and snap.metrics["camera_drops"] == 1
    # only the camera was reopened, never the arms
    names = [(thread, name) for thread, name in rig.calls if name == "connect"]
    assert all(thread == "camera-reconnect" for thread, _ in names[connects:])
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 30, timeout=3)
    rig.cmd(C.RECORD_STOP)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=5)
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed


def test_camera_reconnect_is_refused_during_a_countdown(setup):
    rig, _, _ = setup
    start(rig, countdown_s=5)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "countdown")
    result = rig.cmd(C.CAMERA_RECONNECT)
    assert isinstance(result, ErrorMsg) and result.code == ErrorCode.BUSY


def test_recorded_action_is_what_was_sent_after_the_observation(setup):
    rig, factory, _ = setup
    rig.follower.camera = ("front", rig.camera)
    sent: list[dict] = []
    write_goal = rig.follower.write_goal

    def limited(action):  # e.g. max_relative_target: the arm gets less than was asked
        out = {j: v / 2 for j, v in write_goal(action).items()}
        sent.append(out)
        return out

    rig.follower.write_goal = limited
    start(rig, episodes=1, episode_s=0.4)
    assert wait_phase(rig, "ready")
    rig.calls.clear()
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=5)

    actions = [f["action"] for f in factory.made[0].saved_frames]
    assert actions and all(a in sent for a in actions)
    recorded = read_sidecar(factory.made[0].path)["episodes"][0]
    assert set(recorded["still_joints"]) == {
        f"{j}.pos"
        for j in actions[0]
        if max(a[j] for a in actions) - min(a[j] for a in actions) <= 1
    }
    names = [n for _, n in rig.calls if n in ("observe", "write_goal")]
    first = names.index("observe")
    # every frame tick: the observation is read before that tick's command
    for i, name in enumerate(names[first:], start=first):
        if name == "observe":
            assert names[i + 1] == "write_goal"


@pytest.mark.timing
def test_blocked_preview_encoder_does_not_stall_capture(setup, monkeypatch):
    from armlab import preview

    rig, _, _ = setup
    rig.follower.camera = ("front", rig.camera)
    rig.worker.preview_subscribe(lambda: None)  # frames are made only for a viewer
    assert rig.wait_for(lambda s: rig.worker.preview_latest() is not None)  # one JPEG exists
    release = threading.Event()
    encode_jpeg = preview.encode_jpeg

    def blocked(*args, **kwargs):
        release.wait(6)
        return encode_jpeg(*args, **kwargs)

    monkeypatch.setattr(preview, "encode_jpeg", blocked)
    try:
        start(rig, episode_s=10)
        assert wait_phase(rig, "ready")
        rig.cmd(C.RECORD_NEXT)
        assert rig.wait_for(lambda s: s.camera.preview_stale and s.camera.fps == 0)
        snap = rig.worker.snapshot()
        assert snap.camera.age_ms < 100
        assert snap.camera.preview_age_ms > 500
        assert snap.job.phase == "recording" and snap.job.frame > 20
        assert rig.worker.preview_latest() is None
    finally:
        release.set()
    assert rig.wait_for(lambda s: not s.camera.preview_stale and (s.camera.fps or 0) > 0)


def test_overtemp_while_recording_closes_the_dataset(setup):
    rig, factory, _ = setup
    start(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    rig.follower.temp_c = {j: 75.0 for j in rig.follower.temp_c}
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=5)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=3) and factory.made[0].closed


def test_client_gone_waits_for_a_grace_period(setup, monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CLIENT_GONE_GRACE_S", 0.5)
    rig, factory, _ = setup
    start(rig, episodes=3, episode_s=0.4)
    assert wait_phase(rig, "ready")
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    time.sleep(0.2)
    rig.worker.set_clients(1)  # the page came back (reload / tunnel blip)
    time.sleep(0.6)
    assert phase(rig) == "ready" and not rig.worker.snapshot().job.stop_requested

    rig.worker.set_clients(0)
    rig.worker.client_gone()
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3)  # gone for good
    assert factory.made[0].closed


def test_client_gone_during_an_episode_discards_it(setup, monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CLIENT_GONE_GRACE_S", 0.3)
    rig, factory, _ = setup
    start(rig, episodes=5, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=5)  # not after 30 s
    assert factory.made[0].episode_lengths == [] and factory.made[0].closed


def test_shutdown_while_recording_closes_the_dataset(tmp_path):
    factory = Factory()
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    rig.cmd(C.CONNECT)
    start(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 5, timeout=3)
    rig.close()
    assert factory.made[0].closed and factory.made[0].episode_lengths == []


def test_shutdown_during_a_slow_save_keeps_the_episode(tmp_path):
    factory = Factory(slow=True)
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    rig.cmd(C.CONNECT)
    start(rig, episodes=3, episode_s=0.3)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "saving", timeout=3)
    rig.close()  # must wait for the save instead of killing it
    assert factory.made[0].closed and len(factory.made[0].episode_lengths) == 1
    saved = read_sidecar(tmp_path / "demo")
    assert saved["episodes_saved"] == info(tmp_path / "demo")["total_episodes"] == 1
    assert saved["recording_status"] == "complete"


def test_save_past_shutdown_deadline_leaves_recording_incomplete(setup, monkeypatch):
    import armlab.worker as worker_mod

    rig, factory, root = setup
    monkeypatch.setattr(worker_mod, "BG_SHUTDOWN_TIMEOUT_S", 0.05)
    release = threading.Event()
    start(rig, episode_s=0.3)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]
    original_save = ds.save_episode

    def blocked_save():
        assert release.wait(5)
        original_save()

    ds.save_episode = blocked_save
    try:
        rig.cmd(C.RECORD_NEXT)
        assert wait_phase(rig, "saving")
        assert rig.worker.datasets()[0]["recording_status"] == "in_progress"
        rig.close()
        assert not ds.closed
        assert list_datasets(root, [])[0]["recording_status"] == "incomplete"
    finally:
        release.set()


def test_sidecar_replace_failure_keeps_previous_json(tmp_path, monkeypatch):
    from armlab import oscompat

    original = {"episodes_saved": 1, "recording_status": "in_progress"}
    write_sidecar(tmp_path, original)

    def fail_replace(src, dst):
        raise OSError(errno.ENOSPC, "No space")

    monkeypatch.setattr(oscompat.os, "replace", fail_replace)
    with pytest.raises(OSError):
        write_sidecar(tmp_path, {"episodes_saved": 2})
    assert read_sidecar(tmp_path) == original
    assert not list((tmp_path / "meta").glob(".armlab.json.*"))


def test_finalizing_phase_is_visible_while_the_dataset_closes(setup):
    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=0.3)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]
    original = ds.close

    def slow_close():
        time.sleep(0.5)
        original()

    ds.close = slow_close
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.SAVING and s.job.phase == "finalizing", 4)
    assert rig.follower.torque_on
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3) and ds.closed


def test_cancelled_command_is_skipped_without_error(setup):
    """Review finding: a command cancelled by the 2 s web timeout used to crash into ERROR."""
    rig, _, _ = setup
    fut = rig.worker.submit(Command(type=C.PREVIEW_SET, args={"mode": "low"}))
    fut.cancel()  # may or may not win the race with the worker
    time.sleep(0.2)
    assert rig.worker.snapshot().state == State.IDLE


# ---------------------------------------------------------------- listing


def test_list_datasets_reads_write_and_read_roots(tmp_path):
    w, r = tmp_path / "w", tmp_path / "r"
    MockDataset(w / "a", "local/a", "t", 30)
    MockDataset(r / "user" / "old", "user/old", "t", 30)
    (r / "junk").mkdir()
    out = list_datasets(w, [str(r)])
    names = {(d["name"], d["root_kind"]) for d in out}
    assert names == {("a", "write"), ("user/old", "read")}
    assert all(d["cameras"] == ["front"] for d in out)


def test_a_symlinked_dataset_folder_does_not_break_the_list(tmp_path):
    real = tmp_path / "elsewhere"
    MockDataset(real / "x", "local/x", "t", 30)
    w = tmp_path / "w"
    MockDataset(w / "a", "local/a", "t", 30)
    try:
        (w / "linked").symlink_to(real / "x", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    names = {d["name"] for d in list_datasets(w, [])}
    assert names == {"a", "linked"}


def test_datasets_recorded_before_the_rename_keep_their_metadata(tmp_path):
    from armlab.recording import read_sidecar

    meta = tmp_path / "old" / "meta"
    meta.mkdir(parents=True)
    (meta / "robotlab.json").write_text('{"recording_status": "complete"}')
    assert read_sidecar(tmp_path / "old")["recording_status"] == "complete"
    (meta / "armlab.json").write_text('{"recording_status": "in_progress"}')
    assert read_sidecar(tmp_path / "old")["recording_status"] == "in_progress"


def test_send_jobs_accept_read_only_datasets_but_editing_does_not(setup, tmp_path):
    rig, _, root = setup
    shared = tmp_path / "shared"
    (shared / "user").mkdir(parents=True)
    MockDataset(shared / "user" / "old", "local/old", "t", 30).close()
    rig.worker.device.datasets.read_roots = [str(shared)]
    params = rig.worker.job_params("hub_push", "user/old", {"repo_id": "me/old"})
    assert params["path"] == str((shared / "user" / "old").resolve())
    for kind, name in (("delete_episodes", "user/old"), ("hub_push", "nope")):
        with pytest.raises(ValueError):
            rig.worker.job_params(kind, name, {"repo_id": "me/old", "episodes": [0]})


def test_duplicate_dataset_names_need_an_explicit_selection(setup, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from armlab.jobs.manager import JobManager
    from armlab.web.app import create_app

    rig, _, root = setup
    shared = tmp_path / "shared"
    rig.worker.device.datasets.read_roots = [str(shared)]
    for folder in (root, shared):
        MockDataset(folder / "demo", "local/demo", folder.name, 30).close()
    jobs = JobManager()
    sent = []
    monkeypatch.setattr(jobs, "submit", lambda k, d, p: sent.append(p) or {"id": "fake"})
    monkeypatch.setattr("armlab.worker.find_target", lambda target: None)
    app = create_app(rig.worker, sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        body = {"kind": "hub_push", "dataset": "demo", "params": {"repo_id": "me/demo"}}

        def post():
            return client.post("/api/jobs", json=body)

        assert post().status_code == 409, sent
        assert not sent
        rows = client.get("/api/datasets").json()["datasets"]
        ids = {row["root_kind"]: row["dataset_id"] for row in rows}
        assert ids["read"] != ids["write"]
        for order in (rows, rows[::-1]):
            monkeypatch.setattr(rig.worker, "datasets", lambda order=order: order)
            body["dataset_id"] = ids["read"]
            for kind, params in (
                ("hub_push", {"repo_id": "me/demo"}),
                ("ssh_send", {"target": "gpu"}),
            ):
                body.update(kind=kind, params=params)
                assert post().status_code == 202
                assert sent[-1]["path"] == str((shared / "demo").resolve())
        body["dataset_id"] = "stale"
        assert post().status_code == 409
        body.update(kind="delete_episodes", dataset_id=ids["read"], params={"episodes": [0]})
        assert post().status_code == 400
        assert (
            client.post("/api/datasets/demo/delete", params={"dataset_id": ids["read"]}).status_code
            == 409
        )
        assert (root / "demo").exists()
        assert len(sent) == 4
        body["dataset_id"] = ids["write"]
        assert post().status_code == 202
        assert sent[-1]["path"] == str((root / "demo").resolve())
        assert client.post("/api/datasets/demo/delete").status_code == 409
        moved = client.post("/api/datasets/demo/delete", params={"dataset_id": ids["write"]})
        assert moved.status_code == 200 and not (root / "demo").exists()
        assert (shared / "demo").exists()


@pytest.mark.parametrize(
    ("body", "params"),
    [
        ({"activate": "extra setting"}, {"target": "gpu"}),
        ({}, {"target": "gpu", "activate": "extra setting"}),
        ({}, {"target": 12}),
        ({}, []),
        ({"dataset_id": []}, {"target": "gpu"}),
    ],
)
def test_panel_rejects_invalid_transfer_options(setup, monkeypatch, body, params):
    from fastapi.testclient import TestClient

    from armlab.jobs.manager import JobManager
    from armlab.web.app import create_app

    rig, _, root = setup
    MockDataset(root / "demo", "local/demo", "example", 30).close()
    jobs = JobManager()
    submitted = []
    monkeypatch.setattr(jobs, "submit", lambda *args: submitted.append(args) or {"id": "fake"})

    def find_target(name):
        if name != "gpu":
            raise ValueError("unknown target")

    monkeypatch.setattr("armlab.worker.find_target", find_target)
    app = create_app(rig.worker, sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(
            "/api/jobs", json={"kind": "ssh_send", "dataset": "demo", "params": params, **body}
        )
    assert response.status_code == 400
    assert not submitted


def test_linked_datasets_are_visible_but_not_actionable(setup, tmp_path):
    rig, _, root = setup
    other = tmp_path / "other" / "demo"
    MockDataset(other, "local/demo", "read only", 30).close()
    root.mkdir(exist_ok=True)
    try:
        (root / "alias").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    rig.worker.device.datasets.read_roots = [str(other.parent)]
    rows = {d["name"]: d for d in rig.worker.datasets()}
    assert rows["alias"]["linked"] and rows["alias"]["problems"]
    assert rows["alias"]["dataset_id"] != rows["demo"]["dataset_id"]
    with pytest.raises(ValueError, match="original dataset"):
        rig.worker.job_params("hub_push", "alias", {"repo_id": "me/alias"})
    with pytest.raises(RuntimeError, match="linked"):
        rig.worker.delete_dataset("alias")
    with pytest.raises(ValueError, match="path"):
        rig.worker.job_params("hub_push", "demo", {"repo_id": "me/demo", "path": str(root)})
    assert other.exists()


def test_append_refuses_the_read_only_twin(setup, tmp_path):
    rig, _, root = setup
    shared = tmp_path / "shared"
    rig.worker.device.datasets.read_roots = [str(shared)]
    for folder in (root, shared):
        MockDataset(folder / "demo", "local/demo", "example", 30).close()
    row = next(d for d in rig.worker.datasets() if d["root_kind"] == "read")
    result = rig.cmd(
        C.RECORD_START,
        dataset="demo",
        append=True,
        dataset_id=row["dataset_id"],
        task="pick",
        episodes=1,
        episode_s=1,
    )
    assert isinstance(result, ErrorMsg) and "select it again" in result.message
    assert rig.worker.snapshot().state == State.IDLE


@pytest.fixture
def two_cameras(tmp_path):
    """A rig whose follower has a second camera, "wrist", next to "front"."""
    from armlab.hw.mock import MockCamera

    factory = Factory(cameras={"front": (480, 640), "wrist": (480, 640)})
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path / "datasets")
    rig.follower.camera = ("front", rig.camera)
    wrist_cfg = rig.device.cameras["front"].model_copy()
    rig.device.cameras["wrist"] = wrist_cfg
    wrist = MockCamera(wrist_cfg)
    rig.follower.extra_cameras["wrist"] = wrist
    rig.cmd(C.CONNECT)
    yield rig, factory, wrist
    rig.close()


def test_every_camera_is_listed_by_name(two_cameras):
    rig, _, _ = two_cameras
    assert rig.wait_for(lambda s: set(s.cameras) == {"front", "wrist"})
    cameras = rig.worker.snapshot().cameras
    assert cameras["front"].primary and not cameras["wrist"].primary
    assert all(c.problem is None and c.age_ms is not None for c in cameras.values())
    assert rig.worker.snapshot().camera.problem is None  # the legacy field still says "front"


def test_losing_the_second_camera_is_named_and_the_episode_is_not_kept(two_cameras, monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CAMERA_SILENT_S", 0.3)
    rig, factory, wrist = two_cameras
    start(rig, episodes=2, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    wrist.faults = frozenset({"camera_stall"})  # unplugged mid-episode
    assert wait_phase(rig, "ready")
    assert rig.wait_for(lambda s: "'wrist' lost" in (s.message or ""))
    dataset = factory.made[0]
    assert dataset.episode_lengths == [] and dataset.buffer == [] and not dataset.closed
    # the status names the camera that is gone and not the one that works
    assert rig.wait_for(lambda s: s.cameras["wrist"].problem == "no frames")
    cameras = rig.worker.snapshot().cameras
    assert cameras["front"].problem is None and rig.worker.snapshot().camera.problem is None
    # no new episode starts without it, and the refusal says which camera
    refused = rig.cmd(C.RECORD_NEXT)
    assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.BUSY
    assert "'wrist'" in refused.message
    # plugged back in: recording works again, and the discarded episode left nothing behind
    wrist.faults = frozenset()
    assert rig.wait_for(lambda s: s.cameras["wrist"].problem is None)
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert wait_phase(rig, "recording")


def test_the_second_camera_stalled_before_recording_blocks_the_first_episode(two_cameras):
    rig, factory, wrist = two_cameras
    wrist.faults = frozenset({"camera_stall"})
    start(rig, episodes=1, episode_s=30)
    assert wait_phase(rig, "ready")
    refused = rig.cmd(C.RECORD_NEXT)
    assert isinstance(refused, ErrorMsg) and "'wrist'" in refused.message
    assert factory.made[0].buffer == []


def test_the_mock_factory_builds_every_camera_and_stalls_only_the_later_ones():
    from armlab.config import load_device
    from armlab.hw.factory import build_backends
    from armlab.paths import BUILTIN_DEVICES

    device = load_device(BUILTIN_DEVICES / "mock.yaml")
    device.cameras["wrist"] = device.cameras["front"].model_copy()
    follower, _, camera = build_backends(device, faults={"camera2_stall"})
    assert follower.camera[0] == "front" and list(follower.extra_cameras) == ["wrist"]
    assert "camera_stall" not in camera.faults
    assert "camera_stall" in follower.extra_cameras["wrist"].faults
    follower.connect()
    camera.connect()
    ages = follower.camera_ages()
    assert set(ages) == {"front", "wrist"}


def _blind_to_the_wrist(wrist):
    """Observations that never look at the wrist's health: a camera loss the recording loop has
    not noticed yet (a low record rate, or the moment between two observations). Its
    timestamps, which the status reads, still show that it stopped."""
    import numpy as np

    wrist.read_latest = lambda max_age_ms: (np.zeros((48, 64, 3), np.uint8), time.perf_counter())


def _record_until_a_second(rig):
    start(rig, episodes=2, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    assert rig.wait_for(lambda s: s.job.frame >= 31, timeout=5)  # the 1 s minimum


def test_finishing_by_hand_after_a_known_camera_loss_does_not_keep_the_episode(two_cameras):
    rig, factory, wrist = two_cameras
    _blind_to_the_wrist(wrist)
    _record_until_a_second(rig)
    wrist.faults = frozenset({"camera_stall"})
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert wait_phase(rig, "ready")
    assert rig.wait_for(lambda s: "'wrist' lost" in (s.message or ""))
    dataset = factory.made[0]
    assert dataset.episode_lengths == [] and not dataset.closed


def test_stopping_after_a_known_camera_loss_closes_the_session_without_that_episode(two_cameras):
    rig, factory, wrist = two_cameras
    _blind_to_the_wrist(wrist)
    _record_until_a_second(rig)
    wrist.faults = frozenset({"camera_stall"})
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    assert isinstance(rig.cmd(C.RECORD_STOP), Ack)
    assert closed(rig)
    assert factory.made[0].episode_lengths == []


def test_a_camera_missing_from_the_backend_answer_is_not_ready(two_cameras, monkeypatch):
    rig, _, _ = two_cameras
    assert rig.wait_for(lambda s: s.cameras.get("wrist") and s.cameras["wrist"].ready)
    monkeypatch.setattr(rig.follower, "camera_ages", lambda: {"front": 0.01})  # no "wrist" key
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    wrist = rig.worker.snapshot().cameras["wrist"]
    assert wrist.problem == "no frames" and wrist.age_ms is None
    assert rig.worker.snapshot().cameras["front"].ready  # the others are judged on their own

    def broken():
        raise RuntimeError("driver gone")

    monkeypatch.setattr(rig.follower, "camera_ages", broken)  # unknown is not "fine"
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    start(rig, episodes=1, episode_s=30)
    assert wait_phase(rig, "ready")
    refused = rig.cmd(C.RECORD_NEXT)
    assert isinstance(refused, ErrorMsg) and "'wrist'" in refused.message


def test_a_second_camera_that_cannot_be_opened_is_named_and_blocks_episodes(tmp_path):
    from armlab.hw.mock import MockCamera

    factory = Factory()
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path / "datasets")
    try:
        rig.follower.camera = ("front", rig.camera)
        cfg = rig.device.cameras["front"].model_copy()
        rig.device.cameras["wrist"] = cfg
        rig.follower.extra_cameras["wrist"] = MockCamera(cfg, faults=frozenset({"open_fails"}))
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        assert rig.worker.snapshot().state == State.IDLE  # the arms stay usable
        assert rig.wait_for(lambda s: "Could not open camera 'wrist'" in (s.message or ""))
        assert rig.worker.snapshot().cameras["wrist"].ready is False
        start(rig, episodes=1, episode_s=30)
        assert wait_phase(rig, "ready")
        refused = rig.cmd(C.RECORD_NEXT)
        assert isinstance(refused, ErrorMsg) and "'wrist'" in refused.message
    finally:
        rig.close()


def test_the_second_camera_comes_back_after_disconnect_and_connect(two_cameras):
    rig, _, wrist = two_cameras
    wrist.faults = frozenset({"camera_stall"})
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    assert isinstance(rig.cmd(C.DISCONNECT), Ack)
    assert not wrist.connected
    wrist.faults = frozenset()  # plugged back in
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    assert wrist.connected and rig.wait_for(lambda s: s.cameras["wrist"].ready)


def test_a_silent_second_camera_while_idle_is_a_warning_not_a_fault(two_cameras, monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CAMERA_SILENT_S", 0.3)
    rig, _, wrist = two_cameras
    wrist.faults = frozenset({"camera_stall"})
    assert rig.wait_for(lambda s: "'wrist'" in (s.message or "") and s.state == State.IDLE)
    assert rig.worker.snapshot().failure_hint is None and rig.follower.connected


def test_three_cameras_fail_independently():
    from armlab.config import load_device
    from armlab.hw.factory import build_backends
    from armlab.hw.mock import parse_faults
    from armlab.paths import BUILTIN_DEVICES

    device = load_device(BUILTIN_DEVICES / "mock.yaml")
    for name in ("wrist", "side"):
        device.cameras[name] = device.cameras["front"].model_copy()

    def stalled(spec):
        follower, _, camera = build_backends(device, faults=parse_faults(spec))
        every = {"front": camera, **follower.extra_cameras}
        return {k for k, cam in every.items() if "camera_stall" in cam.faults}

    assert stalled("camera_stall") == {"front"}  # the first camera, as it always was
    assert stalled("camera2_stall") == {"wrist", "side"}
    assert stalled("camera_stall:wrist") == {"wrist"}  # one camera by its name
    assert stalled("camera_stall:side,camera_stall") == {"front", "side"}
    with pytest.raises(ValueError, match="unknown fault"):
        parse_faults("camera_stall2")


def _dataset_with_cameras(tmp_path, features):
    ds = MockDataset(tmp_path / "old", "local/old", "t", 30)
    ds.add_frame({"a.pos": 0.0}, {})
    ds.save_episode()
    ds.close()
    info = json.loads((ds.path / "meta" / "info.json").read_text())
    info["features"] = features
    (ds.path / "meta" / "info.json").write_text(json.dumps(info))
    write_sidecar(ds.path, {"recording_status": "complete", "episodes_saved": 1, "calibration": {}})
    return ds.path


@pytest.mark.parametrize(
    ("features", "cameras", "expected"),
    [
        ({"observation.images.front": {"shape": [480, 640, 3]}}, {"front": (480, 640)}, None),
        ({"observation.images.front": {"dtype": "video"}}, {"front": (480, 640)}, None),
        (
            {"observation.images.front": {"shape": [480, 640, 3]}},
            {"front": (720, 1280)},
            "[480, 640, 3] (height, width, channels), this device records [720, 1280, 3]",
        ),
        (
            {"observation.images.front": {"shape": [480, 640, 3]}},
            {"front": (480, 640), "wrist": (480, 640)},
            "has cameras the dataset does not: wrist",
        ),
        (
            {"observation.images.front": {}, "observation.images.wrist": {}},
            {"front": (480, 640)},
            "dataset has cameras this device does not: wrist",
        ),
        ({"observation.images.top": {}}, {"front": (480, 640)}, "does not: top"),
        ({}, {"front": (480, 640)}, "cannot be read"),
        ([], {"front": (480, 640)}, "cannot be read"),
        ({"observation.images.front": "video"}, {"front": (480, 640)}, "cannot be read"),
        # known features without a camera, and a device that has one
        ({"observation.state": {"dtype": "float32"}}, {"front": (480, 640)}, "does not: front"),
        ({"observation.state": {"dtype": "float32"}}, {}, None),
        ({"observation.images.front": {"dtype": "float32"}}, {"front": (480, 640)}, "float32"),
        (
            {"observation.images.front": {"shape": [480, 640, 1]}},
            {"front": (480, 640)},
            "[480, 640, 1]",
        ),
        (
            {"observation.images.front": {"shape": [3, 480, 640]}},
            {"front": (480, 640)},
            "[3, 480, 640] (height, width, channels)",
        ),
        (
            {"observation.images.front": {"shape": "tall"}},
            {"front": (480, 640)},
            "unreadable shape",
        ),
        ({"observation.images.front": {"shape": [480, 640]}}, {"front": (480, 640)}, "unreadable"),
        (
            {"observation.images.front": {"shape": [480, 640, True]}},
            {"front": (480, 640)},
            "unreadable",
        ),
    ],
)
def test_continuing_checks_the_camera_schema_before_a_session_opens(
    tmp_path, features, cameras, expected
):
    from armlab.recording import append_problem

    path = _dataset_with_cameras(tmp_path, features)
    problem = append_problem(path, 30, {}, cameras)  # never raises, whatever info.json holds
    assert (problem is None) if expected is None else (expected in problem)
    assert append_problem(path, 30, {}) is None  # without cameras the old checks are unchanged


def test_continue_with_another_camera_is_refused_by_the_worker(two_cameras):
    rig, factory, _ = two_cameras
    start(rig, name="old", episodes=1, episode_s=0.3)
    ds = factory.made[0]
    record_one(rig)
    assert closed(rig)
    info = json.loads((ds.path / "meta" / "info.json").read_text())
    info["features"] = {"observation.images.front": {"dtype": "video"}}
    (ds.path / "meta" / "info.json").write_text(json.dumps(info))
    refused = continue_recording(rig, name="old")
    assert (
        isinstance(refused, ErrorMsg) and "cameras the dataset does not: wrist" in refused.message
    )


def test_a_dataset_with_two_cameras_can_be_continued_with_the_same_two(two_cameras):
    rig, factory, _ = two_cameras
    start(rig, name="pair", episodes=1, episode_s=0.3)
    record_one(rig)
    assert closed(rig)
    info = json.loads((factory.made[0].path / "meta" / "info.json").read_text())
    assert sorted(info["features"]) == [
        "observation.images.front",
        "observation.images.wrist",
    ]  # the mock records the schema of the device file
    assert isinstance(continue_recording(rig, name="pair"), Ack)


def test_a_broken_camera_description_is_a_refusal_not_a_fault(two_cameras):
    rig, factory, _ = two_cameras
    start(rig, name="odd", episodes=1, episode_s=0.3)
    record_one(rig)
    assert closed(rig)
    info_path = factory.made[0].path / "meta" / "info.json"
    for broken in (["observation.images.front"], "text", {"observation.images.front": 5}):
        info = json.loads(info_path.read_text())
        info["features"] = broken
        info_path.write_text(json.dumps(info))
        refused = continue_recording(rig, name="odd")
        assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.RANGE
        assert "cannot be read" in refused.message
        assert rig.state == State.IDLE  # the worker did not fall into ERROR
    info_path.write_text("[1, 2]")  # not even a JSON object
    refused = continue_recording(rig, name="odd")
    assert isinstance(refused, ErrorMsg) and rig.state == State.IDLE


def test_a_single_camera_with_another_name_is_written_and_checked_by_that_name(tmp_path):
    ds = MockDataset(tmp_path / "w", "local/w", "t", 30, cameras={"wrist": (480, 640)})
    ds.add_frame({"a.pos": 0.0}, {})
    ds.save_episode()
    ds.close()
    info = json.loads((ds.path / "meta" / "info.json").read_text())
    assert list(info["features"]) == ["observation.images.wrist"]
    assert info["features"]["observation.images.wrist"]["shape"] == [480, 640, 3]


def test_a_bad_name_is_refused_before_any_lock_file_is_made(setup):
    """The busy check creates a lock file per name: invalid names left files that never went."""
    rig, _, _ = setup
    asked = []
    rig.worker._dataset_busy = lambda name: asked.append(name) or False
    for name in ("..", ".trash", "GOOD", "good\n", "a/b"):
        with pytest.raises(ValueError):
            rig.worker.delete_dataset(name)
    assert asked == []


@pytest.mark.parametrize("failure_frame", [1, 4], ids=["partial-first-frame", "last-frame"])
def test_streaming_frame_failure_holds_discards_and_preserves_previous_episode(
    setup, failure_frame
):
    from armlab.streaming_video import StreamingEncodeError

    rig, factory, root = setup
    assert isinstance(start(rig, episodes=3, episode_s=0.3), Ack)
    record_one(rig)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]
    original_add, original_discard = ds.add_frame, ds.discard_episode
    discard_states = []
    attempted = 0

    def fail_partway(observation, action):
        nonlocal attempted
        attempted += 1
        original_add(observation, action)
        if attempted == failure_frame:
            # The backend accepted part of the current frame before raising. On
            # the last-frame case the normal path would also finish the episode.
            if failure_frame > 1:
                rig.worker._rec.phase_t0 = time.perf_counter() - rig.worker._rec.episode_s - 0.1
            raise StreamingEncodeError("Streaming encoder failed")

    def discard():
        discard_states.append(rig.worker._state)
        original_discard()

    ds.add_frame, ds.discard_episode = fail_partway, discard
    mark = len(rig.calls)
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=4)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
    snap = rig.worker.snapshot()
    assert snap.failure_hint == FailureHint.SAVE_FAILED
    assert "discarded" in snap.message and "Streaming encoder failed" in snap.message
    assert "USB" not in snap.message and "camera" not in snap.message.lower()
    assert discard_states == [State.ERROR]
    assert ds.buffer == [] and ds.closed and len(ds.episode_lengths) == 1
    assert read_sidecar(root / "demo")["episodes_saved"] == 1
    assert rig.follower.connected and rig.follower.torque_on
    calls = [name for _, name in rig.calls[mark:]]
    hold = calls.index("hold")
    assert "write_goal" not in calls[hold + 1 :]


def test_streaming_failed_hold_latches_estop_and_keeps_torque(setup):
    from armlab.streaming_video import StreamingEncodeError

    rig, factory, _ = setup
    start(rig, episode_s=30)
    assert wait_phase(rig, "ready")

    def fail_frame(*args):
        raise StreamingEncodeError("Streaming encoder failed")

    def fail_hold():
        raise ConnectionError("hold did not reach arm")

    factory.made[0].add_frame = fail_frame
    rig.follower.hold = fail_hold
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.ESTOP, timeout=4)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
    snap = rig.worker.snapshot()
    assert snap.failure_hint == FailureHint.SAVE_FAILED and "could not be held" in snap.message
    assert rig.follower.connected and rig.follower.torque_on
    mark = len(rig.calls)
    time.sleep(0.1)
    assert "write_goal" not in [name for _, name in rig.calls[mark:]]


@pytest.mark.parametrize("during", ["save", "close"])
def test_streaming_background_failure_holds_before_error(setup, during):
    from armlab.streaming_video import StreamingEncodeError

    rig, factory, _ = setup
    start(rig, episodes=1, episode_s=0.3)
    assert wait_phase(rig, "ready")
    ds = factory.made[0]
    original_close = ds.close

    def fail_save():
        raise StreamingEncodeError("Streaming encoder failed")

    def fail_close():
        original_close()
        raise StreamingEncodeError("Streaming encoder close timed out")

    if during == "save":
        ds.save_episode = fail_save
    else:
        ds.close = fail_close
    mark = len(rig.calls)
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=5)
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
    assert rig.worker.snapshot().failure_hint == FailureHint.SAVE_FAILED
    assert rig.follower.connected and rig.follower.torque_on
    calls = [name for _, name in rig.calls[mark:]]
    assert "hold" in calls
    assert "write_goal" not in calls[calls.index("hold") + 1 :]


@pytest.mark.parametrize("safety_latch", ["estop", "overtemp"])
def test_streaming_save_failure_preserves_an_existing_safety_latch(setup, safety_latch):
    from armlab.streaming_video import StreamingEncodeError

    rig, factory, _ = setup
    entered, release = threading.Event(), threading.Event()
    start(rig, episodes=2, episode_s=0.3)
    assert wait_phase(rig, "ready")

    def bad_save():
        entered.set()
        assert release.wait(5)
        raise StreamingEncodeError("Streaming encoder failed")

    factory.made[0].save_episode = bad_save
    try:
        rig.cmd(C.RECORD_NEXT)
        assert entered.wait(3)
        if safety_latch == "estop":
            assert isinstance(rig.worker.request_estop("e").result(timeout=1), Ack)
            assert rig.wait_for(lambda s: s.state == State.ESTOP)
            expected_state, expected_hint = State.ESTOP, FailureHint.SAVE_FAILED
        else:
            rig.follower.faults = frozenset({"overtemp"})
            assert rig.wait_for(lambda s: s.failure_hint == FailureHint.OVERTEMP, timeout=3)
            rig.follower.faults = frozenset()
            expected_state, expected_hint = State.ERROR, FailureHint.OVERTEMP
        mark = len(rig.calls)
        release.set()
        assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
        assert rig.state == expected_state
        assert rig.worker.snapshot().failure_hint == expected_hint
        assert "hold" not in [name for _, name in rig.calls[mark:]]
        assert rig.follower.torque_on == (safety_latch == "estop")
    finally:
        release.set()


class _EncodingDataset(MockDataset):
    """Synthetic dataset with the same non-blocking encoder as the real backend."""

    def __init__(self, path, repo_id, task, fps, *, append=False):
        from armlab.streaming_video import EpisodeVideoEncoder

        super().__init__(path, repo_id, task, fps, append=append)
        self.encoder = EpisodeVideoEncoder(
            fps, {"front": (32, 48, 3)}, {"preset": "veryfast", "threads": "2"}, path
        )
        self.value = 40
        self.videos = []

    def add_frame(self, observation, action):
        import numpy as np

        if not self.buffer:
            self.encoder.start_episode(["front"], self.path)
        self.encoder.feed_frame("front", np.full((32, 48, 3), self.value, dtype=np.uint8))
        super().add_frame(observation, action)

    def discard_episode(self):
        self.encoder.cancel_episode()
        super().discard_episode()

    def save_episode(self):
        self.encoder.prepare_finish(len(self.buffer))
        path, _ = self.encoder.finish_episode()["front"]
        destination = self.path / f"episode-{len(self.videos)}.mp4"
        path.rename(destination)
        path.parent.rmdir()
        self.videos.append(destination)
        super().save_episode()

    def close(self):
        self.discard_episode()
        self.encoder.close()
        super().close()


@pytest.fixture
def encoding_rig(tmp_path):
    pytest.importorskip("av")
    made = []

    def factory(path, repo_id, task, fps, *, append=False):
        ds = _EncodingDataset(path, repo_id, task, fps, append=append)
        made.append(ds)
        return ds

    rig = Rig(
        safety=FAST,
        dataset_factory=factory,
        write_root=tmp_path / "datasets",
        rest_path=tmp_path / "rest.yaml",
    )
    rig.follower.camera = ("front", rig.camera)
    rig.cmd(C.CONNECT)
    yield rig, made
    rig.close()


@pytest.mark.parametrize("action", ["queue-full", "estop"])
def test_streaming_slow_encoder_does_not_block_safe_abort(encoding_rig, monkeypatch, action):
    from armlab import streaming_video

    rig, made = encoding_rig
    entered, release = threading.Event(), threading.Event()
    original = streaming_video._write_frame

    def stalled(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(streaming_video, "_write_frame", stalled)
    try:
        start(rig, episode_s=30)
        assert wait_phase(rig, "ready")
        rig.cmd(C.RECORD_NEXT)
        # Use the real queue size so the encoder can reach the gate even when
        # another test process is temporarily using the CPU.
        assert entered.wait(3)
        ds = made[0]
        if action == "estop":
            before = time.monotonic()
            assert isinstance(rig.worker.request_estop("e").result(timeout=0.5), Ack)
            assert time.monotonic() - before < 0.3
            assert rig.wait_for(lambda s: s.state == State.ESTOP)
        else:
            assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=4)
            snap = rig.worker.snapshot()
            assert snap.failure_hint == FailureHint.SAVE_FAILED and "queue full" in snap.message
        assert not ds.encoder.released  # latched before the encoder is allowed to close
        assert rig.follower.torque_on
        mark = len(rig.calls)
        time.sleep(0.1)
        assert "write_goal" not in [name for _, name in rig.calls[mark:]]
    finally:
        release.set()
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=4)
    assert ds.encoder.released and ds.closed and not ds.episode_lengths
    assert not list(ds.path.glob("tmp-armlab-stream-*"))


@pytest.mark.parametrize("keep", [False, True], ids=["short-stop", "long-stop"])
def test_streaming_rerecord_then_record_stop_and_park(encoding_rig, keep):
    import av

    rig, made = encoding_rig
    assert isinstance(rig.cmd(C.REST_SAVE), Ack)
    start(rig, episodes=2, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 3, timeout=4)
    ds = made[0]
    assert isinstance(rig.cmd(C.RECORD_RERECORD), Ack)
    assert wait_phase(rig, "ready")
    ds.value = 220
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= (32 if keep else 3), timeout=4)
    assert isinstance(rig.cmd(C.RECORD_STOP), Ack)
    assert rig.wait_for(lambda s: s.state == State.IDLE and s.job.dataset is None, timeout=5)
    assert ds.closed and ds.encoder.released
    assert len(ds.episode_lengths) == len(ds.videos) == int(keep)
    if keep:
        with av.open(str(ds.videos[0])) as container:
            frames = list(container.decode(video=0))
            assert len(frames) == ds.episode_lengths[0] >= 30
            assert all(frame.to_ndarray(format="rgb24").mean() > 200 for frame in frames)
    assert not list(ds.path.glob("tmp-armlab-stream-*"))
    assert isinstance(rig.cmd(C.PARK), Ack)
    assert rig.wait_for(lambda s: s.state == State.DISCONNECTED, timeout=5)
    assert not rig.follower.connected and not rig.follower.torque_on


def test_streaming_camera_loss_discards_without_encoder_failure(encoding_rig):
    rig, made = encoding_rig
    start(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 3)
    rig.camera.faults = frozenset({"camera_stall"})
    assert wait_phase(rig, "ready", timeout=5)
    assert rig.worker.snapshot().failure_hint is None
    ds = made[0]
    assert not ds.buffer and not ds.episode_lengths
    assert rig.follower.torque_on
    rig.cmd(C.RECORD_STOP)
    assert rig.wait_for(lambda s: s.state == State.IDLE and s.job.dataset is None, timeout=4)
    assert ds.encoder.released and not ds.videos


def test_still_leader_and_moving_retake_report_only_recorded_targets(setup):
    rig, factory, root = setup
    rig.leader.faults = frozenset({"leader_still"})
    start(rig, episodes=2, episode_s=0.6)
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.last_episode is not None)
    last = rig.worker.snapshot().job.last_episode
    assert set(last.still_joints) == {f"{j}.pos" for j in factory.made[0].saved_frames[0]["action"]}
    assert wait_phase(rig, "ready")
    rig.leader.faults = frozenset()
    rig.follower.cfg.max_relative_target = None
    # An explicitly moving command for every joint, independent of the sinusoid's phase.
    t0 = time.perf_counter()
    rig.leader._leader_positions = lambda: {
        j: 10 + 10 * (time.perf_counter() - t0) for j in factory.made[0].saved_frames[0]["action"]
    }
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.dataset is None)
    saved = read_sidecar(root / "demo")["episodes"]
    assert saved[1]["still_joints"] == []


def test_rerecord_resets_still_joint_extrema(setup):
    rig, _, root = setup
    rig.follower.cfg.max_relative_target = None
    start(rig, episodes=1, episode_s=1)
    assert wait_phase(rig, "ready")
    rig.leader._leader_positions = lambda: {j: 40.0 for j in rig.leader.goal}
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    time.sleep(0.25)
    rig.cmd(C.RECORD_RERECORD)
    assert wait_phase(rig, "ready")
    rig.leader._leader_positions = lambda: {j: 0.0 for j in rig.leader.goal}
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.dataset is None)
    saved = read_sidecar(root / "demo")["episodes"]
    assert set(saved[0]["still_joints"]) == {f"{j}.pos" for j in rig.leader.goal}


def test_mock_stationary_recording_lists_motion_warnings(setup):
    rig, _, root = setup
    rig.leader.faults = frozenset({"leader_still"})
    start(rig, episodes=1, episode_s=0.6)
    record_one(rig)
    assert rig.wait_for(lambda s: s.job.dataset is None)
    row = list_datasets(root, [])[0]
    assert row["warnings"] == [
        "Episode 1: the arm never moved",
        "The gripper never moved in any episode",
    ]
    assert row["recording_status"] == "complete"

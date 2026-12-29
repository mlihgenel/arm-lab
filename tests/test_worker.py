"""Worker tests against the mock hardware: state machine, safety trips, thread discipline."""

from __future__ import annotations

import builtins
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import pytest

from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import MockArm, MockCamera
from armlab.paths import BUILTIN_DEVICES
from armlab.protocol import (
    Ack,
    Command,
    CommandType,
    ErrorCode,
    ErrorMsg,
    FailureHint,
    State,
)
from armlab.worker import Worker

ROOT = Path(__file__).resolve().parent.parent
C = CommandType
# A shared CI runner can stop a process for seconds. Tests of other behaviour must not meet the
# product's 500 ms control timeout (it latches an emergency stop); tests of that timeout ask for
# STRICT_SAFETY.
CI_TICK_TIMEOUT_MS = 5000
STRICT_SAFETY = SafetyConfig(worker_tick_timeout_ms=500)


class Rig:
    """A worker wired to mock hardware, with helpers to drive it like the web layer does."""

    def __init__(
        self,
        faults=(),
        safety: SafetyConfig | None = None,
        rest_path=None,
        dataset_factory=None,
        write_root=None,
    ):
        self.device = load_device(BUILTIN_DEVICES / "mock.yaml")
        if write_root is not None:
            self.device.datasets.write_root = str(write_root)
        self.calls: list[tuple[str, str]] = []
        fs = frozenset(faults)
        self.leader = MockArm("leader", self.device.teleop, faults=fs, call_log=self.calls)
        self.follower = MockArm(
            "follower", self.device.robot, faults=fs, leader=self.leader, call_log=self.calls
        )
        self.camera = MockCamera(
            next(iter(self.device.cameras.values())), faults=fs, call_log=self.calls
        )
        self.worker = Worker(
            self.device,
            safety or SafetyConfig(worker_tick_timeout_ms=CI_TICK_TIMEOUT_MS),
            self.follower,
            self.leader,
            self.camera,
            rest_path=rest_path,
            dataset_factory=dataset_factory,
        )
        self.worker.start()

    def cmd(self, type_: CommandType, **args):
        return self.worker.submit(Command(type=type_, args=args)).result(timeout=10)  # CI is slow

    @property
    def state(self) -> State:
        return self.worker.snapshot().state

    def wait_for(self, predicate, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate(self.worker.snapshot()):
                return True
            time.sleep(0.01)
        return False

    def close(self):
        self.worker.shutdown()


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.close()


@pytest.fixture
def strict_rig():
    r = Rig(safety=STRICT_SAFETY)
    yield r
    r.close()


def make(faults=(), **kw) -> Rig:
    return Rig(faults=faults, **kw)


# ---------------------------------------------------------------- connect / disconnect


def test_connect_reaches_idle_with_status(rig):
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    assert rig.state == State.IDLE
    assert rig.wait_for(lambda s: "follower" in s.joints and "leader" in s.joints)
    snap = rig.worker.snapshot()
    assert snap.calibration["follower"].match is True
    assert snap.calibration["follower"].sha256
    assert 11.0 <= snap.voltage_v["follower"] <= 13.5
    assert 4.5 <= snap.voltage_v["leader"] <= 6.0
    assert snap.failure_hint is None
    assert snap.versions["agent"]


def test_disconnect_releases_hardware(rig):
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.DISCONNECT), Ack)
    assert rig.state == State.DISCONNECTED
    assert not rig.follower.connected and not rig.leader.connected
    assert not rig.follower.torque_on  # config: disable_torque_on_disconnect


def test_a_stalled_teleop_tick_latches_estop_before_resuming(strict_rig, monkeypatch):
    rig = strict_rig
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    entered = threading.Event()
    release = threading.Event()
    read = rig.leader.read_positions

    def stalled_read():
        entered.set()
        release.wait(3)
        return read()

    monkeypatch.setattr(rig.leader, "read_positions", stalled_read)
    try:
        assert entered.wait(2)
        assert rig.wait_for(lambda s: s.worker_stale, timeout=2)
        stale = rig.worker.snapshot()
        assert stale.hz is None and stale.torque is None
    finally:
        release.set()
    assert rig.wait_for(lambda s: s.state == State.ESTOP and not s.worker_stale)


def test_a_teleop_start_blocked_past_the_timeout_never_moves_the_arm(strict_rig, monkeypatch):
    rig = strict_rig
    rig.cmd(C.CONNECT)
    read = rig.follower.read_positions
    entered = threading.Event()

    def blocked_read():
        entered.set()
        time.sleep(0.9)  # longer than the 500 ms control timeout
        return read()

    monkeypatch.setattr(rig.follower, "read_positions", blocked_read)
    pending = rig.worker.submit(Command(type=C.TELEOP_START, args={}))
    assert entered.wait(2)
    refused = pending.result(timeout=5)
    assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.BUSY
    monkeypatch.setattr(rig.follower, "read_positions", read)
    assert rig.wait_for(lambda s: s.state == State.ESTOP and not s.worker_stale)
    time.sleep(0.3)
    assert rig.state == State.ESTOP  # it does not resume by itself


def test_a_slow_connect_is_busy_not_stale(strict_rig, monkeypatch):
    rig = strict_rig
    # A real connect takes ~1.3 s (camera warm-up, retries): longer than the tick timeout.
    connect = rig.worker._do_connect
    entered = threading.Event()

    def slow_connect():
        entered.set()
        time.sleep(0.8)
        connect()

    monkeypatch.setattr(rig.worker, "_do_connect", slow_connect)
    pending = rig.worker.submit(Command(type=C.CONNECT, args={}))
    assert entered.wait(2)
    time.sleep(0.6)
    snap = rig.worker.snapshot()
    assert not snap.worker_stale and snap.failure_hint is None
    queued = rig.worker.submit(Command(type=C.TELEOP_START, args={}))
    assert isinstance(pending.result(timeout=3), Ack)
    assert isinstance(queued.result(timeout=3), Ack)
    assert rig.state == State.TELEOP


def test_a_hung_command_is_reported_stale(strict_rig, monkeypatch):
    rig = strict_rig
    monkeypatch.setattr("armlab.worker.COMMAND_STALE_S", 0.3)
    release = threading.Event()
    connect = rig.worker._do_connect

    def hung_connect():
        release.wait(3)
        connect()

    monkeypatch.setattr(rig.worker, "_do_connect", hung_connect)
    pending = rig.worker.submit(Command(type=C.CONNECT, args={}))
    try:
        assert rig.wait_for(lambda s: s.worker_stale, timeout=2)
        refused = rig.worker.submit(Command(type=C.TELEOP_START, args={})).result(timeout=1)
        assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.BUSY
    finally:
        release.set()
    assert isinstance(pending.result(timeout=3), Ack)
    assert rig.wait_for(lambda s: not s.worker_stale and s.state == State.IDLE)


def test_motion_command_rejected_while_disconnected(rig):
    res = rig.cmd(C.TELEOP_START)
    assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
    assert rig.state == State.DISCONNECTED


def test_replay_needs_a_loaded_episode(rig):
    rig.cmd(C.CONNECT)
    for command in (C.REPLAY_HOME, C.REPLAY_START):
        res = rig.cmd(command)
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.BUSY
        assert "no episode is loaded" in res.message
    assert rig.state == State.IDLE


def test_preview_mode_validation(rig):
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.PREVIEW_SET, mode="low"), Ack)
    assert rig.worker.snapshot().camera.preview == "low"
    bad = rig.cmd(C.PREVIEW_SET, mode="ultra")
    assert isinstance(bad, ErrorMsg) and bad.code == ErrorCode.RANGE


@pytest.mark.timing
def test_preview_rate_and_width_change_while_running(rig):
    rig.cmd(C.CONNECT)
    rig.worker.preview_subscribe(lambda: None)  # frames are made only for a viewer
    cam = rig.worker.snapshot().camera
    assert (cam.preview_fps, cam.preview_width) == (30, 320)
    assert isinstance(rig.cmd(C.PREVIEW_SET, mode="normal", fps=10, width=640), Ack)
    time.sleep(2.2)  # one full FPS window at the new rate
    cam = rig.worker.snapshot().camera
    assert (cam.preview, cam.preview_fps, cam.preview_width) == ("normal", 10, 640)
    assert 8 <= cam.fps <= 11
    _, jpg = rig.worker.preview_latest()
    import cv2
    import numpy as np

    assert cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape[1] == 640
    assert isinstance(rig.cmd(C.PREVIEW_SET, width=320), Ack)  # mode and fps are kept
    assert rig.worker.snapshot().camera.preview_fps == 10
    for bad in ({"fps": 0}, {"fps": 120}, {"fps": True}, {"fps": "30"}, {"width": 1000}):
        res = rig.cmd(C.PREVIEW_SET, **bad)
        assert isinstance(res, ErrorMsg) and res.code == ErrorCode.RANGE, bad


def test_status_reports_host_cpu(rig):
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: s.host.cpu_agent_pct is not None, timeout=3)
    host = rig.worker.snapshot().host
    assert host.cpu_agent_pct >= 0 and host.cpu_cores >= 1


# ---------------------------------------------------------------- teleop / stop / estop


@pytest.mark.timing
def test_teleop_follows_leader_and_stop_holds(rig):
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)
    assert rig.state == State.TELEOP
    assert rig.wait_for(lambda s: (s.hz or 0) > 30), "teleop should run well above idle rate"
    time.sleep(1.0)
    hz = rig.worker.snapshot().hz
    assert 45 <= hz <= 65, f"teleop_hz is 60, measured {hz}"  # window must not blend idle ticks
    res = rig.worker.request_stop("s1").result(timeout=2)
    assert isinstance(res, Ack)
    assert rig.wait_for(lambda s: s.state == State.IDLE, timeout=3)  # the reply can come first
    assert rig.follower.torque_on  # stop holds, it does not let go


def test_estop_latches_until_reset(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    res = rig.worker.request_estop("e1").result(timeout=2)
    assert isinstance(res, Ack)
    assert rig.wait_for(lambda s: s.state == State.ESTOP, timeout=3)  # the reply can come first
    assert rig.follower.torque_on  # estop_mode=hold by default
    blocked = rig.cmd(C.TELEOP_START)
    assert isinstance(blocked, ErrorMsg) and blocked.code == ErrorCode.BUSY
    assert isinstance(rig.cmd(C.ESTOP_RESET), Ack)
    assert rig.state == State.IDLE
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)


@pytest.mark.parametrize("person", [True, False])
def test_the_emergency_stop_goes_before_a_stop_that_waits(rig, monkeypatch, person):
    """A stop may take a while: it closes a recording."""
    done = []
    monkeypatch.setattr(rig.worker, "_do_stop", lambda: done.append("stop"))
    monkeypatch.setattr(rig.worker, "_do_estop", lambda _: done.append("estop"))
    with rig.worker._lock:  # both wait when the control thread looks
        for kind in ("stop" if person else "assistant_stop", "estop"):
            future = Future()
            rig.worker._fast.append((kind, kind, future, time.perf_counter()))
    rig.worker._wake.set()
    future.result(timeout=2)
    assert done == ["estop", "stop"]


def test_estop_latency_is_recorded_and_fast(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.worker.request_estop("e1").result(timeout=2)
    assert rig.wait_for(lambda s: s.metrics.get("estop_latency_ms") is not None)
    assert rig.worker.snapshot().metrics["estop_latency_ms"] < 100


def test_estop_torque_off_mode():
    r = make(safety=SafetyConfig(estop_mode="torque_off"))
    try:
        r.cmd(C.CONNECT)
        r.worker.request_estop("e1").result(timeout=2)
        assert r.wait_for(lambda s: s.state == State.ESTOP, timeout=3)  # the reply can come first
        assert not r.follower.torque_on
        r.cmd(C.ESTOP_RESET)
        assert r.follower.torque_on  # reset re-enables torque after holding position
    finally:
        r.close()


def _count_holds(rig) -> list[int]:
    held: list[int] = []
    original = rig.follower.hold

    def counting_hold():
        held.append(1)
        original()

    rig.follower.hold = counting_hold
    return held


def test_repeated_estop_does_not_creep_the_arm_down(rig):
    """Each hold makes the sagged present position the new goal: on a Jetson Orin, pressing the
    emergency stop ~28 times lowered the follower step by step. Only the first press holds."""
    rig.cmd(C.CONNECT)
    held = _count_holds(rig)
    for i in range(6):
        rig.worker.request_estop(f"e{i}").result(timeout=2)
    assert rig.wait_for(lambda s: s.state == State.ESTOP, timeout=3) and len(held) == 1
    rig.cmd(C.ESTOP_RESET)  # leaving the latch holds once more, then a new estop holds again
    rig.worker.request_estop("again").result(timeout=2)
    assert len(held) == 3


def test_estop_after_a_safety_trip_leaves_the_goal_alone():
    r = make(faults={"overtemp"})
    try:
        r.cmd(C.CONNECT)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=5)  # the trip already held
        held = _count_holds(r)
        for i in range(4):
            r.worker.request_estop(f"e{i}").result(timeout=2)
        assert held == []
    finally:
        r.close()


def test_estop_while_disconnected_is_harmless(rig):
    res = rig.worker.request_estop("e1").result(timeout=2)
    assert isinstance(res, Ack)
    assert rig.wait_for(
        lambda s: s.state == State.DISCONNECTED, timeout=3
    )  # the reply can come first


# ---------------------------------------------------------------- connect-time checks


def test_port_swap_detected_and_hardware_released():
    r = make(faults={"port_swap"})
    try:
        r.cmd(C.CONNECT)
        snap = r.worker.snapshot()
        assert snap.state == State.ERROR
        assert snap.failure_hint == FailureHint.PORT_SWAP
        assert "swapped" in snap.message
        assert not r.follower.connected  # never leave a suspicious bus open
    finally:
        r.close()


def test_undervolt_at_connect():
    r = make(faults={"undervolt"})
    try:
        r.cmd(C.CONNECT)
        snap = r.worker.snapshot()
        assert snap.state == State.ERROR and snap.failure_hint == FailureHint.UNDERVOLT
    finally:
        r.close()


def test_calibration_mismatch_reports_diff_and_can_be_fixed():
    r = make(faults={"calib_mismatch"})
    try:
        r.cmd(C.CONNECT)
        snap = r.worker.snapshot()
        assert snap.state == State.ERROR
        assert snap.failure_hint == FailureHint.CALIB_MISMATCH
        assert snap.calibration["follower"].match is False
        assert snap.calibration["follower"].diff["shoulder_pan"]["homing_offset"] == [100, 120]
        blocked = r.cmd(C.TELEOP_START)
        assert isinstance(blocked, ErrorMsg) and blocked.code == ErrorCode.BUSY

        assert isinstance(r.cmd(C.CALIB_WRITE, arm="both"), Ack)
        snap = r.worker.snapshot()
        assert snap.state == State.IDLE and snap.failure_hint is None
        assert snap.calibration["follower"].match is True
    finally:
        r.close()


def test_calib_write_rejects_bad_arm_and_disconnected(rig):
    assert rig.cmd(C.CALIB_WRITE).code == ErrorCode.BUSY  # DISCONNECTED: not even allowed
    rig.cmd(C.CONNECT)
    bad = rig.cmd(C.CALIB_WRITE, arm="elbow")
    assert isinstance(bad, ErrorMsg) and bad.code == ErrorCode.RANGE


def test_error_state_can_reconnect():
    r = make(faults={"port_swap"})
    try:
        r.cmd(C.CONNECT)
        assert r.state == State.ERROR
        assert isinstance(r.cmd(C.DISCONNECT), Ack)
        assert r.state == State.DISCONNECTED
    finally:
        r.close()


# ---------------------------------------------------------------- safety trips while running


def test_overtemp_trips_hold_and_torque_off():
    r = make(faults={"overtemp"})
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=4)
        snap = r.worker.snapshot()
        assert snap.failure_hint == FailureHint.OVERTEMP
        assert not r.follower.torque_on  # overtemp is the one trip that drops torque
    finally:
        r.close()


def test_warning_level_does_not_stop():
    r = make()
    try:
        r.follower.temp_c = {j: 66.0 for j in r.follower.temp_c}  # warn (65) but below stop (70)
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.message and "66" in s.message, timeout=4)
        assert r.state == State.TELEOP
    finally:
        r.close()


def test_status_marks_temperature_jump_and_keeps_last_sample_after_disconnect(rig):
    rig.follower.temp_c = dict.fromkeys(rig.follower.temp_c, 31.0)
    rig.cmd(C.CONNECT)
    assert rig.wait_for(
        lambda s: rig.calls.count(("armlab-worker", "read_health")) >= 4, timeout=10
    )
    rig.follower.temp_c["wrist_flex"] = 83.0
    assert rig.wait_for(
        lambda s: "wrist_flex" in s.health_samples["follower"].suspect_joints, timeout=10
    )
    snap = rig.worker.snapshot()
    assert snap.temp_c["follower"]["wrist_flex"] == 83
    assert snap.state == State.IDLE
    rig.follower.temp_c["wrist_flex"] = 31.0

    rig.cmd(C.DISCONNECT)
    # the reply can arrive just before the new status is published
    assert rig.wait_for(lambda s: not s.health_samples["follower"].live)
    last = rig.worker.snapshot().health_samples["follower"]
    # the age of the last sample keeps growing (a coarse timer needs more than a few ms)
    assert rig.wait_for(lambda s: s.health_samples["follower"].age_ms > last.age_ms, timeout=3)


# ---------------------------------------------------------------- watchdog


def test_snapshot_flags_link_lost_when_worker_stalls():
    r = make(safety=SafetyConfig(worker_tick_timeout_ms=200))
    gate = threading.Event()
    try:
        r.cmd(C.CONNECT)
        original = r.leader.read_positions

        def stall():
            gate.wait(3)
            return original()

        r.leader.read_positions = stall
        assert r.wait_for(
            lambda s: s.failure_hint == FailureHint.LINK_LOST and s.state == State.IDLE, timeout=3
        )
        assert "not responding" in r.worker.snapshot().message
    finally:
        gate.set()
        r.close()


# ---------------------------------------------------------------- architecture rules


def test_all_hardware_calls_happen_on_the_worker_thread(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.wait_for(lambda s: (s.hz or 0) > 20)
    rig.worker.snapshot()  # reads from the caller's thread must not touch hardware
    rig.worker.request_stop("s").result(timeout=2)
    rig.worker.request_estop("e").result(timeout=2)
    rig.cmd(C.ESTOP_RESET)
    rig.cmd(C.DISCONNECT)
    assert rig.calls, "mock should have recorded calls"
    # The documented exceptions, both only for the camera: the preview thread may *peek* at it, and
    # it is closed on a thread of its own, for which the worker waits a limited time.
    other = {(n, m) for n, m in rig.calls if n != "armlab-worker"}
    assert other <= {("armlab-preview", "read_latest"), ("camera-close", "disconnect")}, other
    assert any(n == "armlab-worker" for n, _ in rig.calls)


def test_agent_never_prompts_for_input(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("input() called: the agent must never prompt")

    monkeypatch.setattr(builtins, "input", boom)
    for faults in ((), ("calib_mismatch",)):
        r = make(faults=faults)
        try:
            r.cmd(C.CONNECT)
            assert r.state in (State.IDLE, State.ERROR)
        finally:
            r.close()


def test_worker_shutdown_holds_and_releases(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.close()
    assert not rig.follower.connected and not rig.leader.connected


def test_lerobot_is_not_imported_by_the_core_package():
    code = (
        "import sys\n"
        "import armlab.worker, armlab.hw.factory, armlab.hw.mock, armlab.web.app\n"
        "bad = [m for m in sys.modules if m == 'lerobot' or m.startswith('lerobot.')]\n"
        "assert not bad, bad\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr


# ---------------------------------------------------------------- M1 additions


def test_camera_jpeg(rig):
    assert rig.worker.camera_jpeg() is None  # not connected yet
    rig.cmd(C.CONNECT)
    jpg = rig.worker.camera_jpeg()
    assert jpg[:2] == b"\xff\xd8" and jpg[-2:] == b"\xff\xd9"


def test_camera_jpeg_none_when_frames_stall():
    r = make(faults={"camera_stall"})
    try:
        r.cmd(C.CONNECT)
        time.sleep(1.1)  # older than the 1000 ms limit
        assert r.worker.camera_jpeg() is None
    finally:
        r.close()


def test_versions_are_reported():
    device = load_device(BUILTIN_DEVICES / "mock.yaml")
    leader = MockArm("leader", device.teleop)
    follower = MockArm("follower", device.robot, leader=leader)
    w = Worker(device, SafetyConfig(), follower, leader, versions={"lerobot": "0.7.1"})
    assert w.snapshot().versions["lerobot"] == "0.7.1"


def test_missing_calibration_file_is_reported_as_missing():
    from armlab.hw.base import CalibrationInfo

    r = make()
    try:
        r.follower.calibration = lambda: CalibrationInfo("follower01", match=False, sha256=None)
        r.cmd(C.CONNECT)
        snap = r.worker.snapshot()
        assert snap.failure_hint == FailureHint.CALIB_MISMATCH
        assert "not found" in snap.message and "follower01" in snap.message
        assert "does not match" not in snap.message
    finally:
        r.close()


# ---------------------------------------------------------------- M2 preview


def test_preview_runs_after_connect_and_follows_mode(rig):
    assert rig.worker.preview_latest() is None and not rig.worker.preview_active()
    rig.cmd(C.CONNECT)
    assert rig.worker.preview_active()
    rig.worker.preview_subscribe(lambda: None)  # frames are made only for a viewer
    assert rig.wait_for(lambda s: (s.camera.fps or 0) > 5, timeout=3), "normal mode ~10 fps"
    seq, jpg = rig.worker.preview_latest()
    assert jpg[:2] == b"\xff\xd8"
    snap = rig.worker.snapshot()
    assert snap.camera.preview == "normal" and snap.camera.age_ms is not None

    rig.cmd(C.PREVIEW_SET, mode="off")
    assert not rig.worker.preview_active() and rig.worker.preview_latest() is None
    rig.cmd(C.PREVIEW_SET, mode="low")
    time.sleep(1.6)
    assert 1 <= rig.worker.snapshot().camera.fps <= 3.5

    rig.cmd(C.DISCONNECT)
    assert rig.worker.preview_latest() is None


@pytest.mark.timing
def test_preview_does_not_slow_teleop(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.worker.preview_subscribe(lambda: None)  # JPEGs are made only for a viewer: give it one
    assert rig.wait_for(lambda s: (s.camera.fps or 0) > 20, timeout=5)  # and it is encoding
    # A real slowdown shows in every window; a noisy neighbour on a shared runner only in some.
    # So the best of several one-second windows has to be good.
    windows = []
    for _ in range(6):
        time.sleep(1.1)  # the p99 values are refreshed once a second
        snap = rig.worker.snapshot()
        windows.append((snap.hz, snap.metrics["tick_jitter_p99_ms"]))
    assert max(hz for hz, _ in windows) >= 55, windows
    # 10 ms on a quiet machine; shared Windows runners add scheduler noise of their own.
    limit = 60 if sys.platform == "win32" else 25  # the Windows runner's timer is coarse
    assert min(jitter for _, jitter in windows) < limit, windows


def test_preview_drops_stale_frames():
    r = make(faults={"camera_stall"})
    try:
        r.cmd(C.CONNECT)
        time.sleep(1.0)  # older than the 500 ms preview limit
        assert r.worker.preview_latest() is None  # no frozen picture pretending to be live
        snap = r.worker.snapshot()
        assert snap.state == State.IDLE  # a stalled camera is not a motion fault
        assert snap.camera.preview_stale and snap.camera.age_ms > 500
        assert r.wait_for(lambda s: s.camera.fps == 0)
    finally:
        r.close()


def test_worker_stall_is_logged_and_measured(caplog):
    r = make()
    try:
        r.cmd(C.CONNECT)
        original = r.leader.read_positions

        def slow():
            time.sleep(0.4)
            return original()

        r.leader.read_positions = slow
        assert r.wait_for(lambda s: (s.metrics.get("max_tick_late_ms") or 0) > 150, timeout=3)
        r.leader.read_positions = original
        assert any("worker stall" in rec.getMessage() for rec in caplog.records)
    finally:
        r.close()


def test_lerobot_clamp_warning_is_rate_limited():
    import logging

    from armlab.agent.__main__ import _RateLimitFilter

    f = _RateLimitFilter(interval_s=60)

    def rec():
        msg = _RateLimitFilter.PREFIX + " to be safe."
        return logging.LogRecord("root", logging.WARNING, "", 0, msg, (), None)

    assert f.filter(rec()) is True  # first one passes (as a summary)
    assert [f.filter(rec()) for _ in range(100)] == [False] * 100
    other = logging.LogRecord("x", logging.WARNING, "", 0, "something else", (), None)
    assert f.filter(other) is True


def test_one_bad_temperature_read_does_not_stop_teleop(caplog):
    r = make()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        normal = dict(r.follower.temp_c)
        r.follower.temp_c = {**normal, "wrist_flex": 83.0}
        # Just one reading, however long this computer takes to come to it.
        assert r.wait_for(lambda s: s.metrics.get("suspicious_readings"), timeout=10)
        r.follower.temp_c = normal
        time.sleep(1.5)
        assert r.state == State.TELEOP
        assert any("suspicious health reading" in x.getMessage() for x in caplog.records)
        assert r.worker.snapshot().metrics["suspicious_readings"] >= 1
    finally:
        r.close()


def test_slow_command_is_not_reported_as_a_stall():
    r = make()
    try:
        original = r.follower.connect

        def slow_connect():
            time.sleep(0.5)  # like the camera warm-up on a Jetson Orin
            original()

        r.follower.connect = slow_connect
        r.cmd(C.CONNECT)
        time.sleep(0.3)
        assert r.worker.snapshot().metrics.get("max_tick_late_ms") is None
    finally:
        r.close()


def test_repeat_filter_collapses_identical_error_floods():
    import logging

    from armlab.agent.__main__ import _RepeatFilter

    f = _RepeatFilter(window_s=60)

    def rec(msg, level=logging.ERROR):
        return logging.LogRecord("armlab.worker", level, "", 0, msg, (), None)

    assert f.filter(rec("Port is in use!")) is True
    assert [f.filter(rec("Port is in use!")) for _ in range(500)] == [False] * 500
    assert f.filter(rec("something else")) is True
    assert f.filter(rec("info lines pass", logging.INFO)) is True


def test_preview_survives_encoder_errors(rig, monkeypatch):
    import armlab.preview as preview

    calls = {"n": 0}
    real = preview.encode_jpeg

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise RuntimeError("encoder hiccup")
        return real(*a, **k)

    monkeypatch.setattr(preview, "encode_jpeg", flaky)
    rig.cmd(C.CONNECT)
    rig.worker.preview_subscribe(lambda: None)  # frames are made only for a viewer
    assert rig.wait_for(lambda s: (s.camera.fps or 0) > 3, timeout=3)  # thread still alive


def test_estop_reset_after_losing_the_bus_goes_to_disconnected(rig):
    rig.cmd(C.CONNECT)
    rig.worker.request_estop("e").result(timeout=2)
    original = rig.leader.read_positions

    def dead():
        raise OSError(5, "Input/output error")

    rig.leader.read_positions = dead
    assert rig.wait_for(lambda s: not rig.leader.connected, timeout=2)
    rig.leader.read_positions = original
    rig.cmd(C.ESTOP_RESET)
    snap = rig.worker.snapshot()
    assert snap.state == State.DISCONNECTED and snap.failure_hint is None


def _ports_now(r) -> dict[str, bool]:
    """Force a port check, waiting for the helper thread that lists the OS ports."""
    w = r.worker
    w._port_list_at = w._ports_at = -100.0
    w._port_status()
    if w._port_list_job is not None:
        w._port_list_job.join(2)
    w._ports_at = -100.0
    return w._port_status()


def test_status_reports_usb_adapter_presence(monkeypatch):
    from armlab import serialports

    listed: list[serialports.SerialPort] = []
    monkeypatch.setattr(serialports, "list_ports", lambda: listed)
    r = make()
    try:
        r.device.robot.port = "COM4"  # not a /dev path: checked against the port list
        assert _ports_now(r) == {"follower": False, "leader": True}  # mock:// leader
        listed.append(serialports.SerialPort("COM4", "A1", ""))  # plugged in
        assert _ports_now(r)["follower"] is True
        assert r.wait_for(lambda s: s.ports.get("follower") is True)
    finally:
        r.close()


def test_port_listing_never_runs_on_the_worker_thread_and_never_raises(monkeypatch):
    from armlab import serialports

    seen: list[str] = []

    def listing():
        seen.append(threading.current_thread().name)
        raise OSError("SetupAPI failed")

    monkeypatch.setattr(serialports, "list_ports", listing)
    r = make()
    try:
        r.device.robot.port = "COM4"
        r.cmd(C.CONNECT)
        _ports_now(r)
        time.sleep(0.3)
        assert seen and "armlab-worker" not in seen
        assert r.state == State.IDLE and r.worker._thread.is_alive()  # no _fail from the listing
    finally:
        r.close()


def test_client_back_while_idle_does_not_mention_a_recording(rig, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="armlab.worker")
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    rig.worker.set_clients(1)
    assert rig.wait_for(lambda s: "web client back" in caplog.text, timeout=2)
    assert "recording continues" not in caplog.text


def test_camera_reconnect_refuses_other_errors():
    r = make(faults={"overtemp"})
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=4)
        result = r.cmd(C.CAMERA_RECONNECT)
        assert isinstance(result, ErrorMsg) and result.code == ErrorCode.BUSY
        assert r.state == State.ERROR and not r.follower.torque_on
    finally:
        r.close()


@pytest.mark.timing
def test_silent_camera_is_reopened_while_teleop_keeps_running(monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CAMERA_SILENT_S", 0.3)
    monkeypatch.setattr(worker_mod, "CAMERA_VERIFY_S", 0.2)
    r = make()
    try:
        connect = r.camera.connect

        def slow_connect():  # opening a camera takes a while; the device itself is fine again
            time.sleep(0.6)
            r.camera.faults = frozenset()
            connect()

        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=5)
        r.camera.connect = slow_connect
        r.camera.faults = frozenset({"camera_stall"})
        connect()  # freeze the capture timestamp now
        r.calls.clear()
        assert r.wait_for(lambda s: s.camera.problem == worker_mod.CAMERA_RECONNECTING_MSG)
        sent = sum(1 for _, name in r.calls if name == "write_goal")
        assert r.wait_for(lambda s: s.camera.problem is None, timeout=5)
        # the control loop never stopped while the camera was being opened (about 0.6 s)
        assert sum(1 for _, name in r.calls if name == "write_goal") - sent > 20
        assert r.state == State.TELEOP
    finally:
        r.close()


def test_the_button_reopens_the_camera_and_disconnect_waits_for_it(rig):
    rig.cmd(C.CONNECT)
    connect = rig.camera.connect

    def slow_connect():
        time.sleep(0.4)
        connect()

    rig.camera.connect = slow_connect
    assert isinstance(rig.cmd(C.CAMERA_RECONNECT), Ack)
    assert isinstance(rig.cmd(C.CAMERA_RECONNECT), Ack)  # already running
    assert isinstance(rig.cmd(C.DISCONNECT), Ack)
    assert not rig.camera.connected  # closed after the reconnect had finished, not before


def test_camera_reconnect_needs_connected_arms(rig):
    result = rig.cmd(C.CAMERA_RECONNECT)
    assert isinstance(result, ErrorMsg) and result.code == ErrorCode.BUSY  # DISCONNECTED


# ---------------------------------------------------------------- safety paths: latch first


def _recording_rig(tmp_path, **kw) -> tuple[Rig, list]:
    from armlab.recording import mock_dataset_factory

    made: list = []
    make_ds = mock_dataset_factory()

    def factory(path, repo_id, task, fps, *, append=False):
        ds = make_ds(path, repo_id, task, fps, append=append)
        made.append(ds)
        return ds

    r = Rig(dataset_factory=factory, write_root=tmp_path / "datasets", **kw)
    r.cmd(C.CONNECT)
    r.cmd(C.RECORD_START, dataset="demo", task="t", episodes=2, episode_s=30, countdown_s=0)
    assert r.wait_for(lambda s: s.job.phase == "ready", timeout=4)
    assert isinstance(r.cmd(C.RECORD_NEXT), Ack)
    assert r.wait_for(lambda s: s.state == State.RECORDING and s.job.frame > 3, timeout=4)
    return r, made


def _raise(*_a, **_k):
    raise RuntimeError("dataset exploded")


def _goal_writes(rig) -> int:
    return sum(1 for _, name in rig.calls if name == "write_goal")


def test_estop_latches_even_if_discarding_the_episode_raises(tmp_path):
    r, made = _recording_rig(tmp_path)
    try:
        made[0].discard_episode = _raise
        r.worker.request_estop("e").result(timeout=2)
        assert r.wait_for(lambda s: s.state == State.ESTOP, timeout=3)  # the reply can come first
        writes = _goal_writes(r)
        time.sleep(0.3)
        assert r.state == State.ESTOP and _goal_writes(r) == writes  # no goals after the latch
        assert r.wait_for(lambda s: s.job.phase is None, timeout=3)  # the dataset still closes
        assert made[0].closed
    finally:
        r.close()


def test_safety_trip_latches_even_if_discarding_the_episode_raises(tmp_path):
    r, made = _recording_rig(tmp_path)
    try:
        made[0].discard_episode = _raise
        r.follower.faults = frozenset({"overtemp"})
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=4)
        writes = _goal_writes(r)
        time.sleep(0.3)
        assert r.state == State.ERROR and _goal_writes(r) == writes
        assert not r.follower.torque_on
    finally:
        r.close()


def test_fail_never_raises_and_the_worker_survives(tmp_path):
    r, made = _recording_rig(tmp_path)
    try:
        made[0].discard_episode = _raise
        r.follower.hold = _raise  # even the hold in the failure path fails
        r.leader.read_positions = _raise
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=10)
        assert r.worker._thread.is_alive()
        assert isinstance(r.cmd(C.DISCONNECT), Ack)  # still answers commands
    finally:
        r.close()


def test_a_raising_fail_handler_cannot_kill_the_worker_thread(rig):
    rig.cmd(C.CONNECT)
    rig.worker._fail = _raise
    original = rig.leader.read_positions
    rig.leader.read_positions = _raise
    time.sleep(0.4)
    rig.leader.read_positions = original
    assert rig.worker._thread.is_alive()
    assert isinstance(rig.cmd(C.DISCONNECT), Ack)


def test_persistent_undervolt_holds_only_once():
    r = make()
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.TELEOP_START)
        held = _count_holds(r)
        r.follower.faults = frozenset({"undervolt"})
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=4)
        time.sleep(1.6)  # several health checks while the fault persists
        assert r.state == State.ERROR and len(held) == 1
    finally:
        r.close()


def test_failure_in_error_state_does_not_hold_again():
    r = make(faults={"overtemp"})
    try:
        r.cmd(C.CONNECT)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=5)
        held = _count_holds(r)
        r.worker._fail(RuntimeError("late error"))
        assert held == []
    finally:
        r.close()


def test_estop_torque_off_still_cuts_torque_when_hold_fails():
    r = make(safety=SafetyConfig(estop_mode="torque_off"))
    try:
        r.cmd(C.CONNECT)

        def broken_hold():
            raise ConnectionError("bus error")

        r.follower.hold = broken_hold
        r.worker.request_estop("e").result(timeout=2)
        assert r.state == State.ESTOP and not r.follower.torque_on
    finally:
        r.close()


# ---------------------------------------------------------------- transient bus errors


def test_a_single_bus_error_does_not_release_the_arm(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=10)
    held = _count_holds(rig)
    original = rig.leader.read_positions
    failed: list[int] = []

    def flaky():
        if not failed:
            failed.append(1)
            raise ConnectionError("one bad read")
        return original()

    rig.leader.read_positions = flaky
    assert rig.wait_for(lambda s: bool(failed), timeout=2)
    time.sleep(0.8)  # long past the confirm window
    assert rig.state == State.TELEOP and rig.follower.connected and rig.follower.torque_on
    assert held == [1]  # held once on the glitch, then carried on


def test_repeated_bus_errors_release_the_arm(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)

    def dead():
        raise ConnectionError("gone")

    rig.leader.read_positions = dead
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=3)
    assert not rig.follower.connected


def test_one_bus_error_with_the_adapter_gone_releases_at_once(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    rig.device.robot.port = "/dev/armlab-no-such-adapter"
    original = rig.leader.read_positions
    failed: list[int] = []

    def once():
        if not failed:
            failed.append(1)
            raise ConnectionError("unplugged")
        return original()

    rig.leader.read_positions = once
    assert rig.wait_for(lambda s: s.state == State.ERROR, timeout=2)
    assert not rig.follower.connected


# ---------------------------------------------------------------- shutdown, queue, calibration


def test_calib_write_releases_follower_torque_before_writing(rig):
    rig.cmd(C.CONNECT)
    rig.calls.clear()
    assert isinstance(rig.cmd(C.CALIB_WRITE, arm="follower"), Ack)
    names = [name for _, name in rig.calls]
    assert "torque" in names and "write_calibration" in names
    assert names.index("torque") < names.index("write_calibration")
    assert rig.state == State.IDLE


def test_estop_is_handled_between_queued_commands(rig):
    rig.cmd(C.CONNECT)
    handle = rig.worker._handle
    seen: list[State] = []

    def spying_handle(cmd):
        seen.append(rig.worker._state)
        if len(seen) == 1:
            rig.worker.request_estop("e")  # pressed while the first command runs
        return handle(cmd)

    rig.worker._handle = spying_handle
    futs = [rig.worker.submit(Command(type=C.PREVIEW_SET, args={"mode": "low"})) for _ in range(3)]
    for f in futs:
        f.result(timeout=3)
    assert seen[0] == State.IDLE and seen[1:] == [State.ESTOP, State.ESTOP]


def test_estop_during_the_exit_park_stops_it_and_holds(tmp_path):
    r = make(rest_path=tmp_path / "rest.json")
    try:
        r.cmd(C.CONNECT)
        r.cmd(C.REST_SAVE)
        r.cmd(C.TELEOP_START)
        assert r.wait_for(lambda s: s.job.phase == "follow", timeout=10)
        r.worker.request_stop("s").result(timeout=2)
        held = _count_holds(r)
        writes: list[int] = []
        write = r.follower.write_goal

        def spying_write(goal):
            writes.append(1)
            if len(writes) == 3:  # the estop arrives while the park runs
                r.worker.request_estop("e")
            return write(goal)

        r.follower.write_goal = spying_write
        r.worker._quit.set()
        r.worker._wake.set()
        r.worker._thread.join(10)
        assert not r.worker._thread.is_alive()
        assert len(writes) < 10  # the park was abandoned right after the estop
        assert held  # and the arm was held
    finally:
        r.close()


def test_pending_requests_are_answered_at_shutdown():
    r = make()
    r.cmd(C.CONNECT)
    r.worker._quit.set()
    r.worker._thread.join(5)
    f1 = r.worker.request_estop("late")
    f2 = r.worker.submit(Command(type=C.PREVIEW_SET, args={"mode": "low"}))
    r.worker._answer_pending()
    for f in (f1, f2):
        res = f.result(timeout=1)
        assert isinstance(res, ErrorMsg) and "shutting down" in res.message


def test_a_stuck_camera_reconnect_is_not_closed_underneath(monkeypatch):
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CAMERA_JOIN_TIMEOUT_S", 0.1)
    r = make()
    release = threading.Event()
    try:
        r.cmd(C.CONNECT)
        connect = r.camera.connect
        closed: list[str] = []
        disconnect = r.camera.disconnect

        def stuck():
            release.wait(5)
            connect()

        def spying_disconnect():
            closed.append(threading.current_thread().name)
            disconnect()

        r.camera.connect = stuck
        r.camera.disconnect = spying_disconnect
        assert isinstance(r.cmd(C.CAMERA_RECONNECT), Ack)
        assert r.wait_for(lambda s: len(closed) == 1)  # the reconnect thread's own close
        assert isinstance(r.cmd(C.DISCONNECT), Ack)
        assert r.worker._camera_is_leaked()
        assert closed == ["camera-reconnect"]  # the worker did not close it concurrently
    finally:
        release.set()
        r.close()


def test_an_unwatched_preview_is_not_stale_while_the_camera_delivers(rig):
    """The panel opens the stream only when `preview_stale` is False; with nobody watching no
    JPEG is made, so the camera's own frame age has to decide, or the stream never opens."""
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: s.camera.age_ms is not None and not s.camera.preview_stale)
    assert not rig.worker._preview_enc.watched()
    assert rig.worker.snapshot().camera.preview_watched is False
    unsubscribe = rig.worker.preview_subscribe(lambda: None)
    assert rig.wait_for(lambda s: s.camera.preview_watched and (s.camera.fps or 0) > 3, timeout=3)
    unsubscribe()
    assert rig.wait_for(lambda s: s.camera.preview_watched is False)


def test_the_tick_percentiles_do_not_outlive_a_change_of_state(rig):
    rig.cmd(C.CONNECT)
    rig.worker._tick_stamps.extend(range(30))  # a spacing history of the old state
    rig.worker._percentiles = {"tick_jitter_p99_ms": 99.0}
    rig.worker._percentiles_at = time.perf_counter()
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.state == State.TELEOP, timeout=3)
    assert rig.worker._percentiles.get("tick_jitter_p99_ms") != 99.0


# ---------------------------------------------------------------- connect preload


class _PreloadingFactory:
    """A dataset factory whose libraries are slow to load, like LeRobot's on a real device."""

    def __init__(self, preload):
        self.preload = preload

    def __call__(self, *args, **kwargs):
        raise AssertionError("not recording in these tests")


def test_the_recorder_loads_in_the_background_from_the_start():
    entered, release = threading.Event(), threading.Event()

    def load():
        entered.set()
        release.wait(5)

    rig = Rig(safety=STRICT_SAFETY, dataset_factory=_PreloadingFactory(load))
    try:
        assert entered.wait(2)  # without anyone pressing Connect
        time.sleep(0.2)
        assert rig.state == State.DISCONNECTED and not rig.worker.snapshot().worker_stale
    finally:
        release.set()
        rig.close()


def test_connect_waits_for_the_loading_recorder_before_touching_the_arms():
    release = threading.Event()
    rig = Rig(dataset_factory=_PreloadingFactory(lambda: release.wait(5)))
    try:
        pending = rig.worker.submit(Command(type=C.CONNECT, args={}))
        assert rig.wait_for(lambda s: s.state == State.CONNECTING)
        time.sleep(0.1)
        assert not pending.done() and not [c for c in rig.calls if c[1] == "connect"]
        release.set()
        assert isinstance(pending.result(timeout=3), Ack)
        assert rig.state == State.IDLE
    finally:
        release.set()
        rig.close()


def test_a_loop_held_up_by_the_loading_is_not_reported_dead(monkeypatch):
    release = threading.Event()
    rig = Rig(safety=STRICT_SAFETY, dataset_factory=_PreloadingFactory(lambda: release.wait(5)))
    try:
        time.sleep(0.1)
        # What importing PyTorch does to the other threads: the loop does not get to run.
        tick = rig.worker._tick
        monkeypatch.setattr(rig.worker, "_tick", lambda now: None)
        time.sleep(0.8)
        snap = rig.worker.snapshot()
        assert not snap.worker_stale and snap.failure_hint is None
        release.set()
        time.sleep(0.8)
        assert rig.worker.snapshot().worker_stale  # loaded: the 500 ms limit is back
        monkeypatch.setattr(rig.worker, "_tick", tick)
    finally:
        release.set()
        rig.close()


def test_shutdown_waits_for_the_loading():
    release, loaded = threading.Event(), threading.Event()

    def load():
        release.wait(5)
        loaded.set()

    rig = Rig(dataset_factory=_PreloadingFactory(load))
    threading.Timer(0.3, release.set).start()
    rig.close()
    assert loaded.is_set()


def test_a_slow_preload_is_busy_not_stale():
    entered, release = threading.Event(), threading.Event()

    def preload():
        entered.set()
        release.wait(5)

    rig = Rig(safety=STRICT_SAFETY, dataset_factory=_PreloadingFactory(preload))
    try:
        pending = rig.worker.submit(Command(type=C.CONNECT, args={}))
        assert entered.wait(2)
        time.sleep(0.7)  # longer than the 500 ms control timeout
        snap = rig.worker.snapshot()
        assert snap.state == State.CONNECTING  # the panel says what is going on
        assert not snap.worker_stale and snap.failure_hint is None
        release.set()
        assert isinstance(pending.result(timeout=3), Ack)
        assert rig.state == State.IDLE
    finally:
        release.set()
        rig.close()


@pytest.mark.parametrize("request_name", ["request_estop", "request_stop"])
def test_stop_during_the_preload_leaves_the_arms_untouched(request_name):
    entered, release = threading.Event(), threading.Event()

    def preload():
        entered.set()
        release.wait(5)

    rig = Rig(dataset_factory=_PreloadingFactory(preload))
    try:
        pending = rig.worker.submit(Command(type=C.CONNECT, args={}))
        assert entered.wait(2)
        assert rig.wait_for(lambda s: s.state == State.CONNECTING)  # waiting for the load
        stop = getattr(rig.worker, request_name)("x")
        assert isinstance(stop.result(timeout=1), Ack)  # while the load is still running
        result = pending.result(timeout=1)
        assert isinstance(result, ErrorMsg) and result.code == ErrorCode.CANCELLED
        release.set()
        assert rig.wait_for(lambda s: s.state == State.DISCONNECTED)
        assert not [c for c in rig.calls if c[1] in ("connect", "torque")]
    finally:
        release.set()
        rig.close()


def test_a_failing_preload_does_not_stop_connect():
    def preload():
        raise ImportError("no video library")

    rig = Rig(dataset_factory=_PreloadingFactory(preload))
    try:
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        assert rig.state == State.IDLE
    finally:
        rig.close()


def test_apply_settings_updates_live_fields_and_refuses_estop(tmp_path):
    rig = Rig(write_root=tmp_path / "old")
    try:
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        assert isinstance(rig.cmd(C.TELEOP_START), Ack)
        new_root = tmp_path / "new"
        new_root.mkdir()
        updated = rig.device.model_copy(
            update={
                "preview": rig.device.preview.model_copy(
                    update={"fps": 10.0, "width": 640, "quality": 55, "during_recording": "off"}
                ),
                "datasets": rig.device.datasets.model_copy(update={"write_root": str(new_root)}),
                "loop": rig.device.loop.model_copy(update={"record_hz": 15}),
            }
        )
        rig.worker.apply_settings(updated)
        assert rig.state is State.TELEOP
        assert rig.worker.device.datasets.write_root == str(new_root)
        assert rig.worker.device.loop.record_hz == 15
        assert rig.worker._preview_enc.normal_fps == 10.0
        assert rig.worker._preview_enc.width == 640
        assert rig.worker._preview_enc.quality == 55

        assert isinstance(rig.worker.request_estop("e1").result(3), Ack)
        assert rig.state is State.ESTOP
        with pytest.raises(RuntimeError, match="[Uu]nlock"):
            rig.worker.apply_settings(rig.device)
    finally:
        rig.close()


def test_apply_settings_timeout_cancels_queued_request(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    rig = Rig()
    try:
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        real_handle = rig.worker._handle

        def slow_handle(cmd):
            if cmd.type is C.PREVIEW_SET:
                entered.set()
                release.wait(5)
            return real_handle(cmd)

        monkeypatch.setattr(rig.worker, "_handle", slow_handle)
        blocker = rig.worker.submit(Command(type=C.PREVIEW_SET, args={"mode": "normal"}))
        assert entered.wait(2)

        old_fps = rig.worker.device.preview.fps
        updated = rig.device.model_copy(
            update={"preview": rig.device.preview.model_copy(update={"fps": 11.0})}
        )
        with pytest.raises(RuntimeError, match="[Tt]imed out"):
            rig.worker.apply_settings(updated, timeout=0.05)

        release.set()
        assert isinstance(blocker.result(3), Ack)
        # Send another command to ensure the queue has drained past the cancelled item.
        assert isinstance(rig.cmd(C.PREVIEW_SET, mode="normal"), Ack)
        assert rig.worker.device.preview.fps == old_fps
    finally:
        release.set()
        rig.close()


def test_apply_settings_catches_distinct_py310_future_timeout(monkeypatch):
    import concurrent.futures

    import armlab.worker as worker_mod

    assert worker_mod.FutureTimeout is concurrent.futures.TimeoutError

    class Py310TimeoutError(Exception):
        """Python 3.10 concurrent.futures.TimeoutError is not a builtin TimeoutError."""

    cancelled = False

    class FakeFuture:
        def result(self, timeout=None):
            raise Py310TimeoutError("timeout")

        def cancel(self):
            nonlocal cancelled
            cancelled = True
            return True

        def set_running_or_notify_cancel(self):
            return False

        def done(self):
            return True

    monkeypatch.setattr(worker_mod, "FutureTimeout", Py310TimeoutError)
    monkeypatch.setattr(worker_mod, "Future", FakeFuture)
    rig = Rig()
    try:
        updated = rig.device.model_copy(
            update={"preview": rig.device.preview.model_copy(update={"fps": 11.0})}
        )
        with pytest.raises(RuntimeError, match="[Tt]imed out"):
            rig.worker.apply_settings(updated, timeout=0.01)
        assert cancelled is True
    finally:
        rig.close()


def test_apply_settings_timeout_returns_real_result_if_already_running(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    rig = Rig()
    try:
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        real_apply = rig.worker._apply_settings_now
        fail_next = False

        def slow_apply(device, keys=None):
            entered.set()
            release.wait(5)
            if fail_next:
                raise RuntimeError("real apply failure")
            return real_apply(device, keys)

        monkeypatch.setattr(rig.worker, "_apply_settings_now", slow_apply)
        updated = rig.device.model_copy(
            update={"preview": rig.device.preview.model_copy(update={"fps": 13.0})}
        )

        def unblock_after_timeout():
            assert entered.wait(2)
            time.sleep(0.12)
            release.set()

        t = threading.Thread(target=unblock_after_timeout, daemon=True)
        t.start()
        # Timeout expires while _apply_settings_now is already running -> real success returns.
        rig.worker.apply_settings(updated, timeout=0.05)
        t.join(2)
        assert rig.worker.device.preview.fps == 13.0

        # Same when the already-running call raises an error -> real error surfaces.
        entered.clear()
        release.clear()
        fail_next = True
        t2 = threading.Thread(target=unblock_after_timeout, daemon=True)
        t2.start()
        with pytest.raises(RuntimeError, match="real apply failure"):
            rig.worker.apply_settings(updated, timeout=0.05)
        t2.join(2)
    finally:
        release.set()
        rig.close()


def test_disk_probe_switches_to_new_folder_and_ignores_stale_reply(tmp_path, monkeypatch):
    old_dir = tmp_path / "hung_nfs"
    new_dir = tmp_path / "fast_local"
    old_dir.mkdir()
    new_dir.mkdir()
    old_entered = threading.Event()
    old_release = threading.Event()
    old_done = threading.Event()

    def fake_free(folder):
        if Path(folder) == old_dir:
            old_entered.set()
            old_release.wait(5)
            try:
                return 10_000_000_000
            finally:
                old_done.set()
        return 99_000_000_000

    monkeypatch.setattr("armlab.worker.free_bytes", fake_free)
    rig = Rig(write_root=old_dir)
    try:
        assert old_entered.wait(2)
        updated = rig.device.model_copy(
            update={"datasets": rig.device.datasets.model_copy(update={"write_root": str(new_dir)})}
        )
        rig.worker.apply_settings(updated)
        assert rig.wait_for(lambda s: s.host.disk_free_gb == 99.0, timeout=2.0)

        old_release.set()
        assert old_done.wait(2)
        for thread in list(rig.worker._disk_threads):
            thread.join(2)
        # Force a fresh snapshot publish so any overwritten _disk_gb is visible in snapshot().
        rig.worker._publish(force=True)
        assert rig.worker._disk_gb == 99.0
        assert rig.worker.snapshot().host.disk_free_gb == 99.0
    finally:
        old_release.set()
        rig.close()


def test_a_probe_of_a_folder_that_was_given_up_never_counts_for_another(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    entered, release = threading.Event(), threading.Event()

    def fake_free(folder):
        if Path(folder) == first:
            entered.set()
            release.wait(5)
            return 100_000_000_000
        return 1_000_000_000 if Path(folder) == second else 50_000_000_000

    monkeypatch.setattr("armlab.worker.free_bytes", fake_free)
    rig = Rig(write_root=tmp_path / "start")
    try:
        worker = rig.worker
        publish = worker._publish

        def fails(force=False):
            publish(force=force)  # the probe of the new folder has begun
            if force and Path(worker.device.datasets.write_root) == first:
                raise RuntimeError("publish failed")

        def to(folder):
            datasets = rig.device.datasets.model_copy(update={"write_root": str(folder)})
            return rig.device.model_copy(update={"datasets": datasets})

        monkeypatch.setattr(worker, "_publish", fails)
        with pytest.raises(RuntimeError, match="publish failed"):
            worker.apply_settings(to(first))
        assert entered.wait(2)
        assert rig.wait_for(lambda s: s.host.disk_free_gb == 50.0, timeout=2.0)
        worker.apply_settings(to(second))
        assert rig.wait_for(lambda s: s.host.disk_free_gb == 1.0, timeout=2.0)
        stuck = list(worker._disk_threads)
        release.set()
        for thread in stuck:
            thread.join(2)
        assert worker._disk_gb == 1.0
    finally:
        release.set()
        rig.close()


def test_disk_probe_bounds_stuck_threads(tmp_path, monkeypatch):
    from armlab.worker import DISK_MAX_THREADS

    release = threading.Event()
    started = []

    def stuck_free(folder):
        started.append(Path(folder))
        release.wait(5)
        return 1_000_000_000

    monkeypatch.setattr("armlab.worker.free_bytes", stuck_free)
    first = tmp_path / "m0"
    first.mkdir()
    rig = Rig(write_root=first)
    try:
        for i in range(1, 10):
            nxt = tmp_path / f"m{i}"
            nxt.mkdir()
            updated = rig.device.model_copy(
                update={"datasets": rig.device.datasets.model_copy(update={"write_root": str(nxt)})}
            )
            rig.worker.apply_settings(updated)
        time.sleep(0.05)
        assert len(started) <= DISK_MAX_THREADS
        assert rig.worker.snapshot().host.disk_free_gb is None
    finally:
        release.set()
        rig.close()

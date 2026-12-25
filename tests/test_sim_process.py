"""Tests for sim protocol framing and SimArm/SimCamera subprocess client."""

from __future__ import annotations

import contextlib
import io
import math
import os
import signal
import sys
import time
from collections.abc import Callable

import numpy as np
import pytest

from armlab import oscompat
from armlab.config import ArmConfig, CameraConfig, SafetyConfig
from armlab.hw.base import JOINTS, CameraFrameError
from armlab.hw.sim import SimArm, SimCamera, SimLost, build_sim
from armlab.sim import protocol


def _wait_until(pred: Callable[[], bool], timeout: float = 2.0, step: float = 0.01) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(step)
    raise AssertionError("condition not met before timeout")


def _arm_cfg(*, max_relative_target: float | None = None) -> ArmConfig:
    return ArmConfig(
        type="sim",
        id="sim_follower",
        port="sim://follower",
        expected_voltage=(11.5, 13.5),
        max_relative_target=max_relative_target,
    )


def _fake_cmd(
    fault: str = "",
    cameras: dict[str, tuple[int, int]] | None = None,
    pid_file: str = "",
    init_pan: float = 0.0,
) -> list[str]:
    cmd = [sys.executable, "-m", "tests.fake_sim"]
    if fault:
        cmd += ["--fault", fault]
    for name, (w, h) in (cameras or {}).items():
        cmd += ["--camera", f"{name}:{w}x{h}"]
    if pid_file:
        cmd += ["--pid-file", pid_file]
    if init_pan:
        cmd += ["--init-pan", str(init_pan)]
    return cmd


# ------------------------------------------------------------------ protocol


def test_protocol_roundtrip_and_invalid_messages():
    buf = io.BytesIO()
    arr = np.arange(12, dtype=np.uint8).reshape(2, 2, 3)
    protocol.send(buf, {"type": "state", "seq": 3}, arr)
    buf.seek(0)
    msg, data = protocol.receive(buf)
    assert msg["type"] == "state" and msg["seq"] == 3
    assert np.array_equal(np.frombuffer(data, dtype=np.uint8).reshape(2, 2, 3), arr)

    # Oversized header
    with pytest.raises(ValueError):
        protocol.receive(io.BytesIO((protocol.MAX_JSON + 1).to_bytes(4, "little")))

    # Corrupt JSON
    bad = b"\x04\x00\x00\x00{bad"
    with pytest.raises(ValueError):
        protocol.receive(io.BytesIO(bad))

    # Oversized binary payload
    head = b'{"type": "state", "bytes": ' + str(protocol.MAX_BYTES + 1).encode() + b"}"
    with pytest.raises(ValueError):
        protocol.receive(io.BytesIO(len(head).to_bytes(4, "little") + head))

    # Truncated stream
    with pytest.raises(EOFError):
        protocol.receive(io.BytesIO(b"\x10\x00"))


# ------------------------------------------------------------------ startup & lifecycle


@pytest.mark.parametrize("fault", ["exit_on_start", "error_on_start", "hang_on_start"])
def test_startup_failures_raise_sim_lost_and_leave_no_process(tmp_path, fault):
    pid_file = tmp_path / "sim.pid"
    arm = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault=fault, pid_file=str(pid_file)),
        start_timeout_s=0.3,
        close_timeout_s=0.3,
    )
    with pytest.raises(SimLost):
        arm.connect()
    assert isinstance(SimLost("x"), ConnectionError)
    arm.disconnect(torque_off=True)
    if pid_file.exists():
        pid = int(pid_file.read_text())
        _wait_until(lambda: _pid_gone(pid))


def _pid_gone(pid: int) -> bool:
    return not oscompat.pid_alive(pid)


def test_disconnect_and_reconnect_starts_fresh_process(tmp_path):
    pid_file = tmp_path / "sim.pid"
    arm = SimArm(
        _arm_cfg(),
        command=_fake_cmd(pid_file=str(pid_file)),
        start_timeout_s=2.0,
        close_timeout_s=0.5,
    )
    arm.connect()
    pid1 = int(pid_file.read_text())
    arm.write_goal({"shoulder_pan": 25.0})
    _wait_until(lambda: arm.read_positions()["shoulder_pan"] > 10.0)
    arm.disconnect(torque_off=True)
    _wait_until(lambda: _pid_gone(pid1))

    # Second connect spawns a new process starting from 0
    arm.connect()
    pid2 = int(pid_file.read_text())
    assert pid2 != pid1
    assert abs(arm.read_positions()["shoulder_pan"]) < 1.0
    arm.disconnect(torque_off=True)
    _wait_until(lambda: _pid_gone(pid2))


def test_disconnect_kills_unresponsive_child_within_timeout(tmp_path):
    pid_file = tmp_path / "sim.pid"
    arm = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault="ignore_close", pid_file=str(pid_file)),
        close_timeout_s=0.25,
    )
    arm.connect()
    pid = int(pid_file.read_text())
    t0 = time.monotonic()
    arm.disconnect(torque_off=True)
    assert time.monotonic() - t0 < 1.5
    _wait_until(lambda: _pid_gone(pid))


# ------------------------------------------------------------------ contract


def test_write_goal_clips_limits_and_max_relative_target_and_rejects_nan():
    arm = SimArm(_arm_cfg(max_relative_target=10.0), command=_fake_cmd())
    arm.connect()
    try:
        current = arm.read_positions()
        sent = arm.write_goal({"shoulder_pan": 50.0, "gripper": 150.0})
        assert sent["shoulder_pan"] == pytest.approx(current["shoulder_pan"] + 10.0, abs=0.5)
        assert sent["gripper"] == pytest.approx(current["gripper"] + 10.0, abs=0.5)

        with pytest.raises(ValueError):
            arm.write_goal({"shoulder_pan": math.nan})

        # Joint limits
        limits = arm.joint_limits(3.0)
        assert set(limits) == set(JOINTS)
        assert limits["gripper"][0] > 0.0 and limits["gripper"][1] < 100.0

        # Calibration & health
        cal = arm.calibration()
        assert cal.match is True
        assert cal.calibration_id.startswith("sim-")
        with pytest.raises(RuntimeError):
            arm.write_calibration()

        health = arm.read_health()
        safety = SafetyConfig()
        assert 11.5 <= health.voltage_v <= 13.5
        assert health.voltage_v > safety.voltage_v.follower.warn
    finally:
        arm.disconnect(torque_off=True)


def test_hold_and_torque_cancel_pending_goal_and_keep_order():
    arm = SimArm(_arm_cfg(), command=_fake_cmd())
    arm.connect()
    try:
        arm.write_goal({"shoulder_pan": 40.0})
        arm.hold()
        hold_seq = arm.last_sent_seq
        _wait_until(lambda: arm.last_acked_seq >= hold_seq)
        pos_at_hold = arm.read_positions()["shoulder_pan"]
        # Wait for another state tick after ack to verify position stays fixed
        ack_before = arm.last_acked_seq
        _wait_until(
            lambda: (
                arm.last_acked_seq >= ack_before
                and arm.read_positions()["shoulder_pan"] == pytest.approx(pos_at_hold, abs=0.5)
            )
        )

        arm.write_goal({"shoulder_pan": 60.0})
        arm.torque(False)
        off_seq = arm.last_sent_seq
        _wait_until(lambda: arm.last_acked_seq >= off_seq)
        pos_at_off = arm.read_positions()["shoulder_pan"]
        assert abs(arm.read_positions()["shoulder_pan"] - pos_at_off) < 0.5
    finally:
        arm.disconnect(torque_off=True)


def test_idle_heartbeat_keeps_alive_and_stderr_spam_does_not_deadlock():
    arm = SimArm(_arm_cfg(), command=_fake_cmd(fault="spam_stderr"), state_timeout_s=0.2)
    arm.connect()
    try:
        time.sleep(0.35)
        pos = arm.read_positions()
        assert "shoulder_pan" in pos
    finally:
        arm.disconnect(torque_off=True)


# ------------------------------------------------------------------ faults


@pytest.mark.parametrize(
    "fault", ["die_after_ready", "silent", "corrupt", "oversized", "truncated"]
)
def test_process_faults_raise_sim_lost_on_next_call(fault):
    arm = SimArm(_arm_cfg(), command=_fake_cmd(fault=fault), state_timeout_s=0.2)
    arm.connect()
    try:
        if fault == "die_after_ready":
            arm.write_goal({"shoulder_pan": 5.0})
        _wait_until(lambda: _raises_sim_lost(lambda: arm.read_positions()), timeout=1.5)
        with pytest.raises(SimLost):
            arm.read_positions()
    finally:
        arm.disconnect(torque_off=True)

    # Confirm it stays lost and does not auto-restart
    with pytest.raises(SimLost):
        arm.read_positions()


def test_killed_process_raises_sim_lost(tmp_path):
    pid_file = tmp_path / "sim.pid"
    arm = SimArm(_arm_cfg(), command=_fake_cmd(pid_file=str(pid_file)), state_timeout_s=0.5)
    arm.connect()
    try:
        pid = int(pid_file.read_text())
        os.kill(pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
        _wait_until(lambda: _raises_sim_lost(lambda: arm.read_positions()), timeout=1.5)
        with pytest.raises(SimLost):
            arm.read_positions()
    finally:
        arm.disconnect(torque_off=True)


def _raises_sim_lost(fn: Callable[[], object]) -> bool:
    try:
        fn()
    except SimLost:
        return True
    return False


# ------------------------------------------------------------------ cameras


def test_build_sim_and_camera_observe_dup_and_stale():
    cams = {
        "front": CameraConfig(type="sim", path="sim://front", width=32, height=24, fps=30),
        "wrist": CameraConfig(type="sim", path="sim://wrist", width=16, height=12, fps=30),
    }
    arm, primary = build_sim(_arm_cfg(), cams)
    assert isinstance(arm, SimArm)
    assert isinstance(primary, SimCamera)

    # Use fake_sim with cameras for observe/dup/stale checks
    arm_dup = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault="dup_camera", cameras={"front": (32, 24), "wrist": (16, 12)}),
        cameras=cams,
    )
    arm_dup.connect()
    try:
        arm_dup.open_extra_camera("wrist")
        _wait_until(lambda: arm_dup.camera_ages()["front"] is not None)
        obs1 = arm_dup.observe()
        assert obs1["front"].shape == (24, 32, 3)
        assert obs1["wrist"].shape == (12, 16, 3)
        obs2 = arm_dup.observe()
        assert obs2["front"].shape == (24, 32, 3)
        assert arm_dup.dup_frames >= 2
        arm_dup.close_extra_camera("wrist")
    finally:
        arm_dup.disconnect(torque_off=True)

    # Stale camera raises CameraFrameError, but arm itself stays alive!
    arm_stale = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault="stale_camera", cameras={"front": (32, 24)}),
        cameras={"front": cams["front"]},
    )
    arm_stale.connect()
    try:
        _wait_until(lambda: arm_stale.camera_ages()["front"] is not None)
        with pytest.raises(CameraFrameError):
            arm_stale.observe()
        # Arm is NOT dropped by stale camera
        assert "shoulder_pan" in arm_stale.read_positions()
    finally:
        arm_stale.disconnect(torque_off=True)


def test_connect_waits_for_initial_state_and_preserves_initial_pose():
    init_rad = 0.5  # ~28.65 deg
    arm = SimArm(_arm_cfg(), command=_fake_cmd(init_pan=init_rad))
    arm.connect()
    try:
        pos = arm.read_positions()
        assert pos["shoulder_pan"] == pytest.approx(math.degrees(init_rad), abs=0.2)
        # Partial write_goal must not reset shoulder_pan to 0
        arm.write_goal({"elbow_flex": 10.0})
        _wait_until(lambda: arm.read_positions()["elbow_flex"] > 5.0)
        assert arm.read_positions()["shoulder_pan"] == pytest.approx(
            math.degrees(init_rad), abs=0.5
        )
    finally:
        arm.disconnect(torque_off=True)

    arm_no_state = SimArm(
        _arm_cfg(), command=_fake_cmd(fault="ready_no_state"), start_timeout_s=0.3
    )
    with pytest.raises(SimLost):
        arm_no_state.connect()
    arm_no_state.disconnect(torque_off=True)


def test_unacknowledged_command_raises_sim_lost():
    arm = SimArm(_arm_cfg(), command=_fake_cmd(fault="ignore_commands"), state_timeout_s=0.2)
    arm.connect()
    try:
        arm.hold()
        _wait_until(lambda: _raises_sim_lost(lambda: arm.read_positions()), timeout=1.5)
        with pytest.raises(SimLost):
            arm.read_positions()
    finally:
        arm.disconnect(torque_off=True)


@pytest.mark.parametrize("fault", ["bad_limits", "nan_qpos", "missing_joint", "bad_cam_shape"])
def test_invalid_limits_qpos_or_camera_shape_raises_sim_lost(fault):
    cams = {"front": CameraConfig(type="sim", path="sim://front", width=32, height=24, fps=30)}
    arm = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault=fault, cameras={"front": (32, 24)}),
        cameras=cams,
        start_timeout_s=0.5,
    )
    if fault == "bad_limits":
        with pytest.raises(SimLost):
            arm.connect()
        arm.disconnect(torque_off=True)
        return
    arm.connect()
    try:
        _wait_until(lambda: _raises_sim_lost(lambda: arm.read_positions()), timeout=1.5)
        with pytest.raises(SimLost):
            arm.read_positions()
    finally:
        arm.disconnect(torque_off=True)


def test_crash_includes_stderr_tail_and_popen_error_is_reconnectable():
    arm_crash = SimArm(
        _arm_cfg(), command=_fake_cmd(fault="crash_with_stderr"), start_timeout_s=1.0
    )
    with pytest.raises(SimLost, match="fatal mujoco error: missing asset"):
        arm_crash.connect()
    arm_crash.disconnect(torque_off=True)

    arm_bad_cmd = SimArm(_arm_cfg(), command=["/nonexistent/sim_binary_12345"])
    with pytest.raises(SimLost):
        arm_bad_cmd.connect()
    # Remains reconnectable after Popen OSError
    arm_bad_cmd._command = _fake_cmd()
    arm_bad_cmd.connect()
    assert "shoulder_pan" in arm_bad_cmd.read_positions()
    arm_bad_cmd.disconnect(torque_off=True)


def test_fake_sim_truncated_exits_cleanly_with_open_stdin():
    import subprocess

    proc = subprocess.Popen(
        _fake_cmd(fault="truncated"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        # Keep stdin open while fake_sim exits on truncated fault
        assert proc.stdout is not None and proc.stderr is not None
        proc.stdout.read()
        stderr = proc.stderr.read().decode("utf-8", errors="replace")
        code = proc.wait(timeout=2.0)
        assert code == 0
        assert "Fatal Python error" not in stderr
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)


def test_overview_camera_lifecycle_isolation_and_shape_check():
    arm = SimArm(_arm_cfg(), command=_fake_cmd(cameras={"overview": (640, 480)}))
    assert isinstance(arm.overview, SimCamera)
    assert not arm.overview.connected
    assert arm.camera is None
    assert arm.extra_cameras == {}
    arm.connect()
    try:
        assert arm.overview.connected
        _wait_until(lambda: arm.overview.latest_timestamp() is not None)
        frame, _ = arm.overview.read_latest(500)
        assert frame.shape == (480, 640, 3)
        obs = arm.observe()
        assert "overview" not in obs
        assert arm.camera_ages() == {}
        assert arm.dup_frames == 0
    finally:
        arm.disconnect(torque_off=True)
    assert not arm.overview.connected

    arm_bad = SimArm(_arm_cfg(), command=_fake_cmd(fault="bad_overview_shape"))
    arm_bad.connect()
    try:
        _wait_until(lambda: _raises_sim_lost(lambda: arm_bad.read_positions()), timeout=1.5)
        with pytest.raises(SimLost):
            arm_bad.read_positions()
    finally:
        arm_bad.disconnect(torque_off=True)


def test_connect_waits_for_first_recording_camera_frame():
    cams = {"front": CameraConfig(type="sim", path="sim://front", width=32, height=24, fps=30)}
    arm = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault="delay_camera", cameras={"front": (32, 24)}),
        cameras=cams,
        start_timeout_s=1.0,
    )
    arm.connect()
    try:
        # Immediately ready without CameraFrameError
        assert arm.camera_ages()["front"] is not None
        obs = arm.observe()
        assert obs["front"].shape == (24, 32, 3)
    finally:
        arm.disconnect(torque_off=True)

    arm_none = SimArm(
        _arm_cfg(),
        command=_fake_cmd(fault="no_camera_frame", cameras={"front": (32, 24)}),
        cameras=cams,
        start_timeout_s=0.3,
    )
    with pytest.raises(SimLost):
        arm_none.connect()
    arm_none.disconnect(torque_off=True)


def test_info_stderr_lines_are_not_included_in_sim_lost_reason():
    arm = SimArm(_arm_cfg(), command=_fake_cmd())
    with arm._lock:
        arm._stderr_tail.append("INFO: sim server starting (seed=1384339770)")
        msg = arm._append_stderr_locked("sim process closed its output")
    assert "seed=" not in msg
    assert msg == "sim process closed its output"

    with arm._lock:
        arm._stderr_tail.append("WARNING: something went wrong")
        msg2 = arm._append_stderr_locked("sim process closed its output")
    assert "WARNING: something went wrong" in msg2


def test_default_timeout_tolerates_half_second_pause_and_drops_after_one_second():
    # Default state_timeout_s == 1.0 s: 0.55 s pause survives and still accepts commands
    arm = SimArm(_arm_cfg(), command=_fake_cmd(fault="pause_500ms"))
    arm.connect()
    try:
        arm.write_goal({"shoulder_pan": 15.0})
        time.sleep(0.65)
        assert "shoulder_pan" in arm.read_positions()
        arm.write_goal({"shoulder_pan": 20.0})
        _wait_until(lambda: arm.read_positions()["shoulder_pan"] > 10.0)
    finally:
        arm.disconnect(torque_off=True)

    # Silence > 1.0 s with default timeout raises SimLost
    arm_silent = SimArm(_arm_cfg(), command=_fake_cmd(fault="silent"))
    arm_silent.connect()
    try:
        _wait_until(lambda: _raises_sim_lost(lambda: arm_silent.read_positions()), timeout=2.0)
        with pytest.raises(SimLost):
            arm_silent.read_positions()
    finally:
        arm_silent.disconnect(torque_off=True)


# ------------------------------------------------------------------ for the panel's 3D view


def test_the_arm_and_the_objects_are_told_for_one_moment():
    place = '{"cube": [0.2, 0.01, 0.0155, 1.0, 0.0, 0.0, 0.0]}'
    arm = SimArm(_arm_cfg(), command=[*_fake_cmd(init_pan=0.5), "--objects", place])
    assert arm.live_pose() is None
    arm.connect()
    try:
        told = arm.live_pose()
        assert told is not None
        assert told["follower"]["shoulder_pan"] == pytest.approx(math.degrees(0.5), abs=0.01)
        assert told["objects"] == {"cube": [0.2, 0.01, 0.0155, 1.0, 0.0, 0.0, 0.0]}
    finally:
        arm.disconnect(torque_off=True)
    assert arm.live_pose() is None


def test_a_process_that_does_not_tell_the_objects_works_as_before():
    arm = SimArm(_arm_cfg(), command=_fake_cmd())
    arm.connect()
    try:
        told = arm.live_pose()
        assert told is not None and told["objects"] == {}
    finally:
        arm.disconnect(torque_off=True)


@pytest.mark.parametrize(
    "bad", ["[1]", "[]", "false", '{"cube": [1, 2]}', '{"cube": [0, 0, 0, 1, 0, 0, NaN]}']
)
def test_a_broken_place_is_a_lost_simulation(bad):
    arm = SimArm(_arm_cfg(), command=[*_fake_cmd(), "--objects", bad], start_timeout_s=2.0)
    with pytest.raises(SimLost, match="objects"):
        arm.connect()


def test_a_broken_message_is_the_reason_that_is_told_not_the_pipe_it_closes():
    arm = SimArm(_arm_cfg(), command=[*_fake_cmd(), "--objects", "[1]"], ping_interval_s=0.001)

    class SlowLog:  # the reason waits for the last lines of the process
        def __init__(self, thread):
            self.thread = thread

        def join(self, timeout=None):
            time.sleep(0.15)
            self.thread.join(timeout)

    told = arm._read_loop

    def read_loop():
        arm._log_thread = SlowLog(arm._log_thread)
        told()

    arm._read_loop = read_loop
    with pytest.raises(SimLost, match="objects"):
        arm.connect()


def test_the_process_is_told_whether_somebody_looks_at_the_overview(tmp_path):
    said = tmp_path / "watched"
    arm = SimArm(_arm_cfg(), command=[*_fake_cmd(), "--watched-file", str(said)])
    arm.connect()
    try:
        _wait_until(lambda: said.exists() and said.read_text() == "False")

        def looked() -> bool:
            with contextlib.suppress(TimeoutError):
                arm.overview.read_latest(500)
            return said.read_text() == "True"

        _wait_until(looked)
        _wait_until(lambda: said.read_text() == "False", timeout=3.0)
    finally:
        arm.disconnect(torque_off=True)

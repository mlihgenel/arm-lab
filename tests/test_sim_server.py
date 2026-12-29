"""Tests for the MuJoCo simulation server (both without and with MuJoCo)."""

from __future__ import annotations

import builtins
import io
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from armlab.config import ArmConfig, CameraConfig
from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.hw.sim import SimArm, build_sim
from armlab.installation import how_to_add
from armlab.sim import protocol, scene, server, units


def _wait_until(pred, timeout: float = 4.0, step: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(step)
    raise AssertionError("condition not met before timeout")


def test_parse_cameras_rejects_overview_and_unknown_sources():
    parsed = server.parse_camera_specs(["front:sim://gripper:640x480@30"])
    assert parsed == [("front", "sim://gripper", 640, 480, 30)]

    with pytest.raises(ValueError, match="overview"):
        server.parse_camera_specs(["overview:sim://gripper:640x480@30"])

    with pytest.raises(ValueError, match="sim://"):
        server.parse_camera_specs(["front:sim://unknown:640x480@30"])

    with pytest.raises(ValueError, match="sim://gripper"):
        server.parse_camera_specs(["front:/dev/video0:640x480@30"])


def test_two_cameras_send_the_wrist_and_the_whole_table():
    mujoco = pytest.importorskip("mujoco")
    cfg = ArmConfig(
        type="sim", id="sim_follower", port="sim://follower", expected_voltage=(11.5, 13.5)
    )
    sizes = {"wrist": ("sim://gripper", 320, 240), "front": ("sim://scene", 640, 480)}
    cams = {
        name: CameraConfig(type="sim", path=path, width=w, height=h, fps=30)
        for name, (path, w, h) in sizes.items()
    }
    arm, _ = build_sim(cfg, cams)
    arm.connect()
    try:
        arm.open_extra_camera("front")
        seen = arm.observe()
        assert seen["wrist"].shape == (240, 320, 3) and seen["front"].shape == (480, 640, 3)
        seed = arm.scene_seed
        qpos = dict(arm._last_qpos)
    finally:
        arm.disconnect(torque_off=True)
    # The recorded picture is the plain scene: no ring, no line and no inset of the table view.
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed, offwidth=640, offheight=480))
    data = mujoco.MjData(model)
    for joint, value in qpos.items():
        data.joint(joint).qpos[0] = value
    mujoco.mj_forward(model, data)
    with mujoco.Renderer(model, height=480, width=640) as drawn:
        drawn.update_scene(data, camera=scene.RECORDED_CAMERAS["sim://scene"])
        same = drawn.render()
    different = (np.abs(seen["front"].astype(int) - same.astype(int)).max(axis=2) > 12).mean()
    assert different < 0.01


def test_the_small_picture_in_the_table_view_is_that_of_the_wrist():
    pytest.importorskip("mujoco")
    cfg = ArmConfig(
        type="sim", id="sim_follower", port="sim://follower", expected_voltage=(11.5, 13.5)
    )
    cams = {
        name: CameraConfig(type="sim", path=path, width=640, height=480, fps=30)
        for name, path in {"front": "sim://scene", "wrist": "sim://gripper"}.items()
    }
    arm, _ = build_sim(cfg, cams)
    arm.connect()
    try:
        arm.open_extra_camera("wrist")
        _wait_until(lambda: arm.overview.latest_timestamp() is not None)
        first = arm.overview.latest_timestamp()
        _wait_until(lambda: arm.overview.latest_timestamp() > first)  # the first may have none
        shown, seen = arm.overview.read_latest(2000)[0], arm.observe()
    finally:
        arm.disconnect(torque_off=True)
    (width, height), edge = scene.INSET_SIZE, scene.INSET_MARGIN + scene.INSET_BORDER
    left = 640 - scene.INSET_SPAN[0] + scene.INSET_BORDER
    small = shown[edge : edge + height, left : left + width].astype(int)
    ys = np.linspace(0, 479, height, dtype=int)
    xs = np.linspace(0, 639, width, dtype=int)
    away = {name: np.abs(small - seen[name][np.ix_(ys, xs)]).mean() for name in cams}
    assert away["wrist"] < 3 < away["front"], away


def test_missing_mujoco_sends_clear_error_message(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "mujoco":
            raise ImportError("No module named 'mujoco'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    buf = io.BytesIO()
    code = server.run_server(["--seed", "1"], out_stream=buf, in_stream=io.BytesIO())
    assert code != 0
    buf.seek(0)
    msg, _ = protocol.receive(buf)
    assert msg["type"] == "error"
    assert msg["message"] == f"Simulation needs MuJoCo: {how_to_add('sim')}"


def test_pyproject_package_data_includes_sim_assets():
    root = Path(__file__).resolve().parents[1]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert '"sim/assets/*.xml"' in text
    assert '"sim/assets/LICENSE"' in text
    assert '"sim/assets/assets/*.stl"' in text
    assert '"armlab/sim/assets/LICENSE"' in text
    assert (root / "armlab" / "sim" / "assets" / "so101.xml").is_file()
    assert (root / "armlab" / "sim" / "assets" / "LICENSE").is_file()


def _sim_arm_with_cameras() -> tuple[SimArm, dict[str, CameraConfig]]:
    cfg = ArmConfig(
        type="sim",
        id="sim_follower",
        port="sim://follower",
        expected_voltage=(11.5, 13.5),
    )
    cams = {"front": CameraConfig(type="sim", path="sim://gripper", width=640, height=480, fps=30)}
    arm, _ = build_sim(cfg, cams)
    return arm, cams


def test_mujoco_server_motion_hold_torque_silence_and_shutdown():
    pytest.importorskip("mujoco")
    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        # Move each joint in positive direction
        arm.write_goal({"shoulder_pan": 20.0, "gripper": 60.0})
        _wait_until(lambda: arm.read_positions()["shoulder_pan"] > 10.0)
        _wait_until(lambda: arm.read_positions()["gripper"] > 30.0)

        # Hold keeps current position
        arm.hold()
        hold_seq = arm.last_sent_seq
        _wait_until(lambda: arm.last_acked_seq >= hold_seq)
        held_pos = arm.read_positions()
        time.sleep(0.15)
        assert arm.read_positions()["shoulder_pan"] == pytest.approx(
            held_pos["shoulder_pan"], abs=2.0
        )

        # Torque off: move to horizontal pose (max gravity torque), then drop under gravity
        arm.write_goal({"shoulder_lift": 0.0, "elbow_flex": 0.0})
        _wait_until(lambda: abs(arm.read_positions()["shoulder_lift"]) < 5.0)
        before_drop = arm.read_positions()["shoulder_lift"]
        arm.torque(False)
        off_seq = arm.last_sent_seq
        _wait_until(lambda: arm.last_acked_seq >= off_seq)
        _wait_until(
            lambda: abs(arm.read_positions()["shoulder_lift"] - before_drop) > 5.0,
            timeout=3.0,
        )

        # Torque back on: holds current position without jumping back to old goal
        arm.torque(True)
        on_seq = arm.last_sent_seq
        _wait_until(lambda: arm.last_acked_seq >= on_seq)
        after_on = arm.read_positions()["shoulder_lift"]
        time.sleep(0.15)
        assert arm.read_positions()["shoulder_lift"] == pytest.approx(after_on, abs=3.0)

        # Observe delivers front camera frame
        _wait_until(lambda: arm.camera_ages()["front"] is not None, timeout=3.0)
        obs = arm.observe()
        assert obs["front"].shape == (480, 640, 3)
        assert all(f"{j}.pos" in obs for j in JOINTS)
    finally:
        arm.disconnect(torque_off=True)


def test_mujoco_server_exits_on_stdin_close_and_freezes_on_silence():
    pytest.importorskip("mujoco")
    root = str(Path(__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "armlab.sim.server", "--seed", "7"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        ready, _ = protocol.receive(proc.stdout)
        assert ready["type"] == "ready"
        state0, _ = protocol.receive(proc.stdout)
        assert state0["type"] == "state"

        import threading

        latest_state: dict = state0
        state_lock = threading.Lock()
        stop_read = threading.Event()

        def drain() -> None:
            nonlocal latest_state
            assert proc.stdout is not None
            try:
                while not stop_read.is_set():
                    m, _ = protocol.receive(proc.stdout)
                    with state_lock:
                        latest_state = m
            except (EOFError, OSError, ValueError):
                pass

        t = threading.Thread(target=drain, daemon=True)
        t.start()

        # Send goal then go silent > 200 ms: target should freeze
        protocol.send(proc.stdin, {"type": "goal", "seq": 1, "positions": {"shoulder_pan": 1.0}})
        time.sleep(0.35)
        with state_lock:
            pan1 = latest_state["qpos"]["shoulder_pan"]
        time.sleep(0.15)
        with state_lock:
            pan2 = latest_state["qpos"]["shoulder_pan"]
        assert pan2 == pytest.approx(pan1, abs=0.05)

        # Close stdin -> process exits cleanly
        stop_read.set()
        proc.stdin.close()
        code = proc.wait(timeout=3.0)
        assert code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)


def test_the_arm_does_not_move_before_its_first_goal():
    pytest.importorskip("mujoco")
    root = str(Path(__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": root}
    command = [sys.executable, "-m", "armlab.sim.server", "--seed", "7"]
    command += ["--camera", "front:sim://gripper:640x480@30"]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    try:
        ready, _ = protocol.receive(proc.stdout)
        limits = {j: tuple(ready["limits"][j]) for j in JOINTS}
        farthest = 0.0
        for _ in range(20):
            protocol.send(proc.stdin, {"type": "ping"})
            state, _ = protocol.receive(proc.stdout)
            now = units.radians_to_positions(state["qpos"], limits)
            farthest = max(farthest, *(abs(now[j] - REST_POSE[j]) for j in JOINTS))
        assert farthest < 1
    finally:
        proc.kill()
        proc.communicate(timeout=5)


def test_a_hold_is_not_late_and_drops_the_goals_before_it():
    pytest.importorskip("mujoco")
    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        start = arm.read_positions()
        arm.write_goal({"shoulder_pan": start["shoulder_pan"] + 60.0})
        time.sleep(0.03)  # the server has the goal, the motors do not
        arm.hold()
        end, farthest = time.monotonic() + 0.4, 0.0
        while time.monotonic() < end:
            moved = arm.read_positions()["shoulder_pan"] - start["shoulder_pan"]
            farthest = max(farthest, abs(moved))
            time.sleep(0.004)
        assert farthest < 1
    finally:
        arm.disconnect(torque_off=True)


def test_mujoco_server_holds_under_gravity_on_silence_and_supports_1280x720():
    pytest.importorskip("mujoco")
    cfg = ArmConfig(
        type="sim", id="sim_follower", port="sim://follower", expected_voltage=(11.5, 13.5)
    )
    cams = {"front": CameraConfig(type="sim", path="sim://gripper", width=1280, height=720, fps=15)}
    arm, _ = build_sim(cfg, cams)
    arm.connect()
    try:
        _wait_until(lambda: arm.camera_ages()["front"] is not None, timeout=3.0)
        assert arm.observe()["front"].shape == (720, 1280, 3)

        # Move to horizontal pose under gravity, then stop sending commands for 2 s
        arm.write_goal({"shoulder_lift": 0.0, "elbow_flex": 0.0})
        _wait_until(lambda: abs(arm.read_positions()["shoulder_lift"]) < 5.0)
        # Pause client pings/goals by stopping writer thread via a raw server test?
        # Instead test directly via raw subprocess below, and verify 1280x720 here.
    finally:
        arm.disconnect(torque_off=True)


def test_mujoco_server_silence_freeze_unread_pipe_exit_and_bad_qvel():
    pytest.importorskip("mujoco")
    root = str(Path(__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p),
    }

    # 1. Unread stdout (pipe fills up) + close stdin -> exits in < 1 s
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "armlab.sim.server",
            "--seed",
            "7",
            "--camera",
            "front:sim://gripper:640x480@30",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        ready, _ = protocol.receive(proc.stdout)
        assert ready["type"] == "ready"
        time.sleep(0.5)  # let frames fill the stdout pipe without reading
        t0 = time.monotonic()
        proc.stdin.close()
        code = proc.wait(timeout=1.0)
        assert time.monotonic() - t0 < 1.0
        assert code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)

    # 2. 2 s silence under gravity load: drift < 1 deg
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "armlab.sim.server", "--seed", "7"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc2.stdin is not None and proc2.stdout is not None
        protocol.receive(proc2.stdout)
        import threading

        latest: dict = {}
        lock = threading.Lock()
        stop = threading.Event()

        def drain() -> None:
            assert proc2.stdout is not None
            try:
                while not stop.is_set():
                    m, _ = protocol.receive(proc2.stdout)
                    with lock:
                        latest.clear()
                        latest.update(m)
            except (EOFError, OSError, ValueError):
                pass

        threading.Thread(target=drain, daemon=True).start()
        for seq in range(1, 35):
            protocol.send(
                proc2.stdin,
                {
                    "type": "goal",
                    "seq": seq,
                    "positions": {"shoulder_lift": 0.0, "elbow_flex": 0.0},
                },
            )
            time.sleep(0.03)
        with lock:
            sl0 = latest["qpos"]["shoulder_lift"]
            ef0 = latest["qpos"]["elbow_flex"]
        time.sleep(2.0)
        with lock:
            sl1 = latest["qpos"]["shoulder_lift"]
            ef1 = latest["qpos"]["elbow_flex"]
        assert abs(sl1 - sl0) < math.radians(1.0)
        assert abs(ef1 - ef0) < math.radians(1.0)
        stop.set()
        proc2.stdin.close()
        proc2.wait(timeout=2.0)
    finally:
        if proc2.poll() is None:
            proc2.kill()
            proc2.wait(timeout=2.0)

    # 3. Corrupted qvel triggers error message and leaves no MUJOCO_LOG.TXT in cwd
    import tempfile

    with tempfile.TemporaryDirectory() as cwd_str:
        code_qvel = (
            "import math, mujoco; "
            "orig = mujoco.mj_step; "
            "n = 0\n"
            "def bad(m, d, **more):\n"
            "    global n; n += 1; orig(m, d, **more)\n"
            "    if n == 15: d.qvel[0] = math.nan\n"
            "mujoco.mj_step = bad\n"
            "from armlab.sim import server; server.run_server(['--seed', '7'])"
        )
        proc3 = subprocess.Popen(
            [sys.executable, "-c", code_qvel],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd_str,
            env=env,
        )
        try:
            assert proc3.stdout is not None
            got_error = None
            for _ in range(200):
                msg, _ = protocol.receive(proc3.stdout)
                if msg["type"] == "error":
                    got_error = msg
                    break
            assert got_error is not None
            assert "unstable" in got_error["message"]
            assert list(Path(cwd_str).iterdir()) == []
        finally:
            if proc3.poll() is None:
                proc3.kill()
                proc3.wait(timeout=2.0)


def test_mujoco_overview_immediate_front_and_sigkill_parent(tmp_path):
    pytest.importorskip("mujoco")
    from armlab import oscompat

    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        # Recording camera is already available right after connect()
        obs = arm.observe()
        assert obs["front"].shape == (480, 640, 3)
        assert "overview" not in obs
        assert list(arm.camera_ages()) == ["front"]

        _wait_until(lambda: arm.overview.latest_timestamp() is not None, timeout=3.0)
        ov, _ = arm.overview.read_latest(500)
        assert ov.shape == (480, 640, 3)
    finally:
        arm.disconnect(torque_off=True)

    # Parent killed with SIGKILL -> sim server exits by itself
    import signal

    pid_file = tmp_path / "server.pid"
    root = str(Path(__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p),
    }
    parent_code = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-m', 'armlab.sim.server', '--seed', '7'], "
        "stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", parent_code], env=env)
    try:
        _wait_until(lambda: pid_file.exists() and bool(pid_file.read_text().strip()), timeout=3.0)
        srv_pid = int(pid_file.read_text().strip())
        assert oscompat.pid_alive(srv_pid)
        t0 = time.monotonic()
        os.kill(parent.pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
        parent.wait(timeout=2.0)
        # A slow computer is still starting it then, and it looks for its parent after that.
        _wait_until(lambda: not oscompat.pid_alive(srv_pid), timeout=10.0)
        assert time.monotonic() - t0 < 1.0
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=2.0)


def test_pick_render_target_prioritizes_recording_without_starving_overview():
    targets = [
        ("front", "wrist_cam", 640, 480, 30.0, True),
        ("overview", "overview", 640, 480, 30.0, False),
    ]
    # 1. Both due in same phase: front goes first, then overview right after (no 100ms deferral)
    next_due = {"front": 1.0, "overview": 1.0}
    last_rendered = {"front": 0.967, "overview": 0.967}
    t1, _ = server.pick_render_target(targets, next_due, last_rendered, 1.0)
    assert t1 is not None and t1[0] == "front"
    next_due["front"] = 1.0333
    last_rendered["front"] = 1.002

    t2, _ = server.pick_render_target(targets, next_due, last_rendered, 1.002)
    assert t2 is not None and t2[0] == "overview"

    # 2. Under 25ms render load where front is always due, overview still runs within ~100ms
    next_due = {"front": 1.0, "overview": 1.0}
    last_rendered = {"front": 0.975, "overview": 0.900}
    t3, _ = server.pick_render_target(targets, next_due, last_rendered, 1.025)
    assert t3 is not None and t3[0] == "overview"

    # 3. After a long pause, front runs first and overview is not starved
    next_due = {"front": 1.0, "overview": 1.0}
    last_rendered = {"front": 0.967, "overview": 0.967}
    t4, _ = server.pick_render_target(targets, next_due, last_rendered, 5.0)
    assert t4 is not None and t4[0] == "overview"  # both >= 100ms overdue; overview guaranteed
    last_rendered["overview"] = 5.002
    next_due["overview"] = 5.0353
    t5, _ = server.pick_render_target(targets, next_due, last_rendered, 5.002)
    assert t5 is not None and t5[0] == "front"


@pytest.mark.parametrize("render_ms", [5.0, 20.0, 25.0])
def test_simulated_render_loop_keeps_front_fps_and_overview_freshness(render_ms):
    targets = [
        ("front", "wrist_cam", 640, 480, 30.0, True),
        ("overview", "overview", 640, 480, 30.0, False),
    ]
    now = 0.0
    next_due = {"front": 0.0, "overview": 0.0}
    last_rendered = {"front": 0.0, "overview": 0.0}
    counts = {"front": 0, "overview": 0}
    ov_max_gap = 0.0
    render_s = render_ms / 1000.0
    duration_s = 10.0

    while now < duration_s:
        target, wait_s = server.pick_render_target(targets, next_due, last_rendered, now)
        if target is None:
            now += wait_s
            continue
        name, _, _, _, fps, is_rec = target
        copied_at = now
        now += render_s
        counts[name] += 1
        if not is_rec:
            ov_max_gap = max(ov_max_gap, now - last_rendered[name])
        last_rendered[name] = now
        next_due[name] = server.schedule_next_due(next_due[name], copied_at, now, fps, is_rec)

    front_fps = counts["front"] / now
    ov_fps = counts["overview"] / now
    if render_ms == 5.0:
        assert front_fps >= 29.0
        assert ov_fps >= 29.0
    else:
        assert front_fps >= 27.0
        assert ov_max_gap < 0.200


def test_mujoco_angle_switch_pip_depth_cue_and_reconnect_persistence():
    mujoco = pytest.importorskip("mujoco")
    import numpy as np

    from armlab.sim import scene

    # 1. Exact same physics state: depth cue & PiP change overview only, never recording frame
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed=1000))
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    ren = mujoco.Renderer(model, height=480, width=640)
    try:
        ren.update_scene(data, camera="wrist_cam")
        rec_plain = ren.render().copy()
        ren.update_scene(data, camera="behind")
        ov_plain = ren.render().copy()
        ren.update_scene(data, camera="behind")
        gid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "gripperframe")
        server._add_depth_cue(mujoco, ren.scene, data.site_xpos[gid])
        ov_cued = server._overlay_pip(ren.render().copy(), rec_plain)
        ren.update_scene(data, camera="wrist_cam")
        rec_after = ren.render().copy()
        assert np.array_equal(rec_plain, rec_after)
        assert not np.array_equal(ov_plain, ov_cued)
    finally:
        ren.close()

    # 2. Live server: angle switch without reconnect and preserved across reconnect
    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        arm.hold()
        _wait_until(lambda: arm.overview.latest_timestamp() is not None, timeout=3.0)
        front_behind = arm.observe()["front"].copy()
        ov_behind, _ = arm.overview.read_latest(500)
        ov_behind = ov_behind.copy()

        # Switch angle without reconnecting -> overview changes, recording frame stays unaffected
        arm.set_overview_angle("side")
        _wait_until(
            lambda: (
                np.mean(
                    np.abs(arm.overview.read_latest(500)[0].astype(float) - ov_behind.astype(float))
                )
                > 15.0
            ),
            timeout=3.0,
        )
        ov_side, _ = arm.overview.read_latest(500)
        ov_side = ov_side.copy()
        front_side = arm.observe()["front"].copy()
        assert np.mean(np.abs(front_behind.astype(float) - front_side.astype(float))) < 2.0

        arm.set_overview_angle("top")
        _wait_until(
            lambda: (
                np.mean(
                    np.abs(arm.overview.read_latest(500)[0].astype(float) - ov_side.astype(float))
                )
                > 15.0
            ),
            timeout=3.0,
        )
        ov_top, _ = arm.overview.read_latest(500)
        ov_top = ov_top.copy()
        front_top = arm.observe()["front"].copy()
        assert np.mean(np.abs(front_behind.astype(float) - front_top.astype(float))) < 2.0
    finally:
        arm.disconnect(torque_off=True)

    # Reconnect preserves selected angle ("top")
    arm.connect()
    try:
        _wait_until(lambda: arm.overview.latest_timestamp() is not None, timeout=3.0)
        ov_reconn, _ = arm.overview.read_latest(500)
        assert np.mean(np.abs(ov_reconn.astype(float) - ov_top.astype(float))) < 5.0
    finally:
        arm.disconnect(torque_off=True)


def test_the_place_of_the_cube_is_sent_and_moves_with_a_reset():
    pytest.importorskip("mujoco")
    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        arm.reset_scene(20)
        _wait_until(lambda: arm.scene_ready and arm.scene_seed is not None)
        x, y, yaw = scene.sample_pose(arm.scene_seed)
        told = arm.live_pose()
        assert told is not None
        place = told["objects"]["cube"]
        assert place[:2] == pytest.approx([x, y], abs=0.001)
        assert abs(place[3]) == pytest.approx(abs(math.cos(yaw / 2)), abs=0.01)
    finally:
        arm.disconnect(torque_off=True)


def test_the_overview_is_drawn_often_only_for_a_viewer():
    pytest.importorskip("mujoco")
    arm, _ = _sim_arm_with_cameras()
    arm.connect()

    def drawn(seconds: float, *, look: bool) -> int:
        stamps, end = set(), time.monotonic() + seconds
        while time.monotonic() < end:
            if look:
                arm.overview.read_latest(1000)
            stamps.add(arm.overview.latest_timestamp())
            time.sleep(0.005)
        return len(stamps)

    try:
        _wait_until(lambda: arm.overview.latest_timestamp() is not None)
        idle = drawn(1.5, look=False)
        assert 3 <= idle <= 9  # still fresh enough to begin with
        assert drawn(1.5, look=True) > 1.5 * idle
    finally:
        arm.disconnect(torque_off=True)

"""Guards found by the mutation audit (2026-12-14): each fails when the code it names is broken."""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from armlab import camerasetup, recording, targets, transfer_files
from armlab import worker as worker_module
from armlab.protocol import Command, State, StatusSnapshot
from armlab.protocol import CommandType as C
from armlab.worker import Worker
from tests.test_targets import Ctx, _fake_mv, _protected, dataset, remote  # noqa: F401
from tests.test_web_static import _run_panel_script
from tests.test_worker import strict_rig  # noqa: F401


@pytest.mark.parametrize(
    ("kind", "state"), [(C.PARK, State.PARKING), (C.TELEOP_START, State.TELEOP)]
)
def test_expired_motion_latches_estop_before_return(kind, state):
    arm = SimpleNamespace(
        safety=SimpleNamespace(worker_tick_timeout_ms=500), _state=state, _do_estop=Mock()
    )
    assert Worker._expired_motion_start(arm, Command(type=kind), time.perf_counter() - 2)
    arm._do_estop.assert_called_once()


def test_late_motion_that_never_started_does_not_latch():
    arm = SimpleNamespace(
        safety=SimpleNamespace(worker_tick_timeout_ms=500), _state=State.IDLE, _do_estop=Mock()
    )
    assert not Worker._expired_motion_start(arm, Command(type=C.PARK), time.perf_counter() - 2)
    arm._do_estop.assert_not_called()


@pytest.mark.parametrize(
    ("state", "timeout_ms", "stale"),
    [
        (State.IDLE, 60_000, False),
        (State.TELEOP, 500, True),
    ],
)
def test_worker_stale_respects_state_and_config(state, timeout_ms, stale, monkeypatch):
    monkeypatch.setattr(worker_module, "COMMAND_STALE_S", 30)
    now = time.perf_counter()
    obj = SimpleNamespace(
        _lock=threading.Lock(),
        _snap=StatusSnapshot(state=state),
        _snap_health_at={},
        _last_tick=now - (35 if state == State.IDLE else 2),
        _command_since=now - (35 if state == State.IDLE else 2),
        _thread=SimpleNamespace(is_alive=lambda: True),
        _loading=lambda: False,
        safety=SimpleNamespace(worker_tick_timeout_ms=timeout_ms),
    )
    assert Worker.snapshot(obj).worker_stale is stale


def test_still_in_flight_motion_start_is_stale(strict_rig, monkeypatch):  # noqa: F811
    r = strict_rig
    r.cmd(C.CONNECT)
    original = r.follower.read_positions
    entered = threading.Event()
    release = threading.Event()

    def read():
        entered.set()
        assert release.wait(4)
        return original()

    monkeypatch.setattr(r.follower, "read_positions", read)
    result = r.worker.submit(Command(type=C.TELEOP_START))
    try:
        assert entered.wait(2)
        assert r.wait_for(lambda s: s.worker_stale, timeout=1.4)
        assert not result.done()
    finally:
        release.set()
        result.result(timeout=4)


def make_camera_probe(front_age, ages):
    def silent(limit):
        return [name for name, age in ages.items() if age is None or age > limit]

    return SimpleNamespace(
        camera=SimpleNamespace(latest_timestamp=lambda: time.perf_counter() - front_age),
        device=SimpleNamespace(cameras=dict.fromkeys(["front", *ages])),
        _silent_extra_cameras=silent,
    )


def test_all_silent_extra_cameras_use_observation_threshold():
    limit = worker_module.OBS_MAX_FRAME_AGE_MS / 1000
    age = (limit + worker_module.CAMERA_SILENT_S) / 2
    probe = make_camera_probe(0.0, {"wrist": age, "side": age})
    assert Worker._lost_cameras(probe) == ["wrist", "side"]


def test_old_primary_timestamp_is_a_loss():
    probe = make_camera_probe(worker_module.OBS_MAX_FRAME_AGE_MS / 1000 + 1, {})
    assert Worker._lost_cameras(probe) == ["front"]


@pytest.mark.parametrize("separator", ["\r", "\n", "\0"])
def test_control_character_in_camera_path_is_rejected(separator):
    with pytest.raises(camerasetup.CameraSetupError):
        camerasetup.parse_camera(f"front=/dev/vi{separator}deo0", first=True)


def test_by_path_is_used_if_by_id_is_missing():
    link = "/dev/v4l/by-path/pci-a-video-index0"
    assert camerasetup.stable_path("/dev/video0", {link: "/dev/video0"}) == link


def test_boolean_camera_fps_is_not_an_integer_setting():
    with pytest.raises(camerasetup.CameraSetupError, match="frames per second"):
        camerasetup.validate([camerasetup.CameraDraft("front", "0", fps=True)])


def test_image_feature_is_compatible():
    info = {"features": {"observation.images.front": {"dtype": "image", "shape": [480, 640, 3]}}}
    assert recording.camera_schema_problem(info, {"front": (480, 640)}) is None


def test_float_camera_shape_is_unreadable():
    info = {"features": {"observation.images.front": {"dtype": "video", "shape": [480.0, 640, 3]}}}
    assert "unreadable shape" in recording.camera_schema_problem(info, {"front": (480, 640)})


@pytest.mark.skipif(sys.platform == "win32", reason="the install script needs a POSIX shell")
def test_successful_tar_swap_does_not_try_undo(tmp_path):
    arrived = tmp_path / "demo"
    (arrived / "images").mkdir(parents=True)
    (arrived / "images/keep").touch()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as writer:
        writer.addfile(tarfile.TarInfo("payload"))
        listing = b"0 payload\n"
        manifest = tarfile.TarInfo(targets.MANIFEST)
        manifest.size = len(listing)
        writer.addfile(manifest, io.BytesIO(listing))
    script = targets._tar_command(targets.Target(ssh="stub"), str(arrived))[-1]
    result = subprocess.run(
        ["/bin/sh", "-c", script], input=archive.getvalue(), capture_output=True
    )
    assert result.returncode == 0
    assert result.stderr == b""
    assert (arrived / "images/keep").is_file()


@pytest.mark.parametrize(
    "change",
    [
        {"destination": "other:/demo"},
        {"files": {"meta/info.json": 2}},
        {"existing": {"meta/info.json": 2, "older": 1}},
        {"revision": "after"},
        {"fingerprints": {"older": "after"}},
    ],
)
def test_approval_is_bound_to_each_plan_input(change):
    original = dict(
        destination="stub:/demo",
        files={"meta/info.json": 1},
        existing={"meta/info.json": 1, "older": 1},
        revision="before",
        fingerprints={"older": "before"},
    )
    previous = transfer_files.transfer_plan(**original)
    current = transfer_files.transfer_plan(**(original | change))
    with pytest.raises(RuntimeError, match="transfer changed"):
        transfer_files.require_approval(current, previous["approval"])


def test_stale_approval_is_refused_without_removals():
    before = transfer_files.transfer_plan("stub:/demo", {"meta/info.json": 1}, {})
    after = transfer_files.transfer_plan("stub:/demo", {"meta/info.json": 2}, {})
    with pytest.raises(RuntimeError, match="transfer changed"):
        transfer_files.require_approval(after, before["approval"])


def test_estop_has_three_attempts_and_uses_estop_route():
    _run_panel_script("""
    const endpoints = [];
    globalThis.fetch = async (url) => { endpoints.push(url); throw Error("offline"); };
    await view.estop();
    assert.deepEqual(endpoints, Array(3).fill("/api/estop"));
    assert.equal(view.estopState, "failed");
    """)


def test_in_flight_estop_does_not_start_duplicate_posts():
    _run_panel_script("""
    const pending = [];
    globalThis.fetch = (url) => new Promise(resolve => pending.push(resolve));
    const one = view.estop();
    const two = view.estop();
    const posts = pending.length;
    for (const resolve of pending) resolve({ok: true, json: async () => ({type: "ack"})});
    await Promise.all([one, two]);
    assert.equal(posts, 1);
    """)


@pytest.mark.parametrize(
    ("source", "expected"), [("estop", ""), ("stop", ""), ("record_stop", "failed")]
)
def test_confirmed_estop_clears_estop_and_stop_but_keeps_record_stop(source, expected):
    _run_panel_script(f"""
    view.showToast("failed", {{sticky: true, source: "{source}"}});
    replies.push("ack");
    await view.estop();
    assert.equal(view.estopState, "confirmed");
    assert.equal(view.toast, {expected!r});
    view.dismissToast();
    assert.equal(view.toast, "");
    """)


def test_old_toast_timer_cannot_clear_critical_error():
    _run_panel_script("""
    const cleared = new Set();
    globalThis.clearTimeout = id => cleared.add(id);
    view.showToast("temporary");
    replies.push("down");
    await view.stop();
    for (const [i, timer] of timers.entries()) {
      if (!cleared.has(i + 1)) timer.fn();
    }
    assert.match(view.toast, /stop/);
    """)

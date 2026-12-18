"""The real arm's camera handling, with stand-in LeRobot objects (no LeRobot, no hardware)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from armlab.hw.base import CameraFrameError
from armlab.hw.lerobot_backend import LeRobotArm, _read_camera_frame


class FakeCam:
    """What LeRobot's OpenCVCamera exposes to arm-lab: is_connected, a lock and two fields."""

    def __init__(self, *, fails=False):
        self.is_connected = False
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.latest_timestamp = None
        self.thread = None
        self.fails = fails
        self.connects = 0
        self.disconnects = 0

    def connect(self):
        self.connects += 1
        if self.fails:
            raise ConnectionError("no such camera")
        self.is_connected = True
        self.latest_frame = object()
        self.latest_timestamp = time.perf_counter()

    def disconnect(self):
        self.disconnects += 1
        self.is_connected = False


def arm_with(**cams):
    arm = LeRobotArm("follower", SimpleNamespace(port="x", id="f"), None, {})
    arm.dev = SimpleNamespace(cameras=dict(cams))
    return arm


def test_every_camera_but_the_primary_is_opened_separately():
    front, wrist, side = FakeCam(), FakeCam(), FakeCam()
    arm = arm_with(front=front, wrist=wrist, side=side)
    assert arm.connect_extra_cameras("front") == {}
    assert (front.connects, wrist.connects, side.connects) == (0, 1, 1)  # the worker owns front
    assert arm.connect_extra_cameras("front") == {}  # already open: nothing is reopened
    assert (wrist.connects, side.connects) == (1, 1)


def test_a_camera_that_does_not_open_is_named_and_the_others_still_open():
    wrist, side = FakeCam(fails=True), FakeCam()
    arm = arm_with(front=FakeCam(), wrist=wrist, side=side)
    failed = arm.connect_extra_cameras("front")
    assert list(failed) == ["wrist"] and "no such camera" in failed["wrist"]
    assert side.is_connected


def test_disconnect_closes_the_other_cameras_and_forgets_their_timestamps():
    wrist = FakeCam()
    arm = arm_with(front=FakeCam(), wrist=wrist)
    arm.connect_extra_cameras("front")
    assert arm.camera_ages()["wrist"] is not None
    arm.disconnect_extra_cameras("front")
    assert wrist.disconnects == 1 and arm.camera_ages()["wrist"] is None


def test_ages_never_wait_for_a_camera_lock():
    wrist = FakeCam()
    arm = arm_with(front=FakeCam(), wrist=wrist)
    arm.connect_extra_cameras("front")
    first = arm.camera_ages()["wrist"]
    time.sleep(0.05)
    with wrist.frame_lock:  # the capture thread is in the middle of publishing a frame
        started = time.perf_counter()
        ages = arm.camera_ages()
        waited = time.perf_counter() - started
    assert waited < 0.02  # it returned at once, with the age of the last timestamp it saw
    assert ages["wrist"] >= first + 0.04


def test_a_camera_that_is_not_open_has_no_age():
    arm = arm_with(front=FakeCam(), wrist=FakeCam())
    assert arm.camera_ages() == {"front": None, "wrist": None}


def test_frame_errors_name_the_camera():
    cam = FakeCam()
    with pytest.raises(CameraFrameError, match="'wrist' is not connected") as raised:
        _read_camera_frame(cam, 200, "wrist")
    assert raised.value.camera == "wrist"
    cam.connect()
    cam.latest_timestamp = time.perf_counter() - 1
    with pytest.raises(CameraFrameError, match="'wrist': frame is") as raised:
        _read_camera_frame(cam, 200, "wrist")
    assert isinstance(raised.value, TimeoutError)  # still what the worker catches


def test_a_camera_lock_held_by_a_stuck_capture_never_blocks_the_control_loop():
    """A wait past the control-tick limit latches an emergency stop and delays a real one."""
    from armlab.hw.lerobot_backend import LeRobotCamera

    front = FakeCam()
    arm = arm_with(front=front)
    arm.connect_extra_cameras("none")
    camera = LeRobotCamera(arm, "front")
    first = camera.latest_timestamp()
    assert first is not None

    release = threading.Event()
    holding = threading.Event()

    def hold():
        with front.frame_lock:
            holding.set()
            release.wait(5)

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    assert holding.wait(2)
    try:
        started = time.perf_counter()
        with pytest.raises(CameraFrameError, match="'front': frame lock busy") as raised:
            camera.read_latest(1000)
        assert raised.value.camera == "front"
        assert camera.latest_timestamp() == first  # the last stamp it saw, without waiting
        assert time.perf_counter() - started < 0.2
    finally:
        release.set()
        thread.join(2)


def test_the_preview_reader_names_its_camera():
    from armlab.hw.lerobot_backend import LeRobotCamera

    arm = arm_with(front=FakeCam())
    camera = LeRobotCamera(arm, "front")
    with pytest.raises(CameraFrameError, match="'front' is not connected") as raised:
        camera.read_latest(200)
    assert raised.value.camera == "front"


def test_camera_release_requires_the_original_reader_to_stop():
    from armlab.hw.lerobot_backend import LeRobotCamera

    release = threading.Event()
    reader = threading.Thread(target=release.wait, daemon=True)
    reader.start()
    cam = FakeCam()
    cam.connect()
    cam.thread = reader
    arm = arm_with(front=cam)
    camera = LeRobotCamera(arm, "front")

    def disconnect():
        cam.is_connected = False
        cam.thread = None  # the SDK forgets it even though the reader is still running

    cam.disconnect = disconnect
    try:
        with pytest.raises(RuntimeError, match="reader did not stop"):
            camera.disconnect()
        with pytest.raises(RuntimeError, match="release could not be confirmed"):
            camera.connect()
        with pytest.raises(RuntimeError, match="release could not be confirmed"):
            camera.disconnect()
    finally:
        release.set()
        reader.join(2)


def test_camera_can_reopen_when_the_late_reader_has_stopped():
    from armlab.hw.lerobot_backend import LeRobotCamera

    release = threading.Event()
    reader = threading.Thread(target=release.wait, daemon=True)
    reader.start()
    cam = FakeCam()
    cam.connect()
    cam.thread = reader
    arm = arm_with(front=cam)
    camera = LeRobotCamera(arm, "front")

    def disconnect():
        cam.is_connected = False
        cam.thread = None

    cam.disconnect = disconnect
    try:
        with pytest.raises(RuntimeError, match="reader did not stop"):
            camera.disconnect()
        with pytest.raises(RuntimeError, match="release could not be confirmed"):
            camera.connect()
    finally:
        release.set()
        reader.join(2)
    camera.connect()
    assert cam.is_connected
    assert cam.connects == 2

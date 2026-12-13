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

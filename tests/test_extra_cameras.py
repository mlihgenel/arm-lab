"""The cameras after the first one: they come back by themselves, and never hold up the arm."""

from __future__ import annotations

import threading
import time

import pytest

import armlab.worker as worker_mod
from armlab.extracameras import ExtraCameras
from armlab.hw.mock import MockCamera
from armlab.protocol import Ack, ErrorCode, ErrorMsg, State
from armlab.protocol import CommandType as C
from tests.test_recording import FAST, Factory, Rig, fake_disk, start, wait_phase


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(worker_mod, "CAMERA_SILENT_S", 0.3)
    monkeypatch.setattr(worker_mod, "CAMERA_VERIFY_S", 0.3)
    monkeypatch.setattr(worker_mod, "CAMERA_RETRY_S", (0.2, 0.2))
    monkeypatch.setattr(worker_mod, "EXTRA_CLOSE_TIMEOUT_S", 0.4)


@pytest.fixture
def cams(quick, tmp_path, monkeypatch):
    """A connected rig with the cameras front (primary), wrist and side."""
    fake_disk(monkeypatch, 50)  # not the free space of this computer
    sizes = dict.fromkeys(("front", "wrist", "side"), (480, 640))
    rig = Rig(safety=FAST, dataset_factory=Factory(cameras=sizes), write_root=tmp_path / "datasets")
    rig.follower.camera = ("front", rig.camera)
    for name in ("wrist", "side"):
        rig.device.cameras[name] = rig.device.cameras["front"].model_copy()
        rig.follower.extra_cameras[name] = MockCamera(rig.device.cameras[name])
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: len(s.cameras) == 3 and all(c.ready for c in s.cameras.values()))
    yield rig, rig.follower.extra_cameras["wrist"], rig.follower.extra_cameras["side"]
    rig.close()


def count_opens(camera, before=lambda: None):
    """Count the camera's opens; ``before`` runs first, on the thread that opens it."""
    opens, connect = [], camera.connect

    def counted():
        opens.append(threading.current_thread().name)
        before()
        connect()

    camera.connect = counted
    return opens


def unplug(camera):
    camera.faults = frozenset({"camera_stall"})


def test_an_extra_camera_reopens_while_idle(cams):
    rig, wrist, side = cams
    primary, others = count_opens(rig.camera), count_opens(side)

    opens = count_opens(wrist, lambda: setattr(wrist, "faults", frozenset()))
    unplug(wrist)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)
    assert len(opens) == 1 and "MainThread" not in opens[0] and opens[0] != "armlab-worker"
    assert primary == [] and others == []  # the cameras that work are left alone
    assert rig.wait_for(lambda s: not s.message)


def test_an_extra_camera_reopens_while_the_arm_follows_the_leader(cams):
    rig, wrist, _ = cams
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=5)
    inside = threading.Event()

    def slow():
        inside.set()
        time.sleep(0.6)
        wrist.faults = frozenset()

    count_opens(wrist, slow)
    unplug(wrist)
    assert inside.wait(4)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    rig.calls.clear()
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)
    assert sum(1 for _, name in rig.calls if name == "write_goal") > 20
    assert rig.state == State.TELEOP


def test_a_camera_that_stays_silent_is_tried_again_and_named(cams):
    rig, wrist, _ = cams
    opens = count_opens(wrist)
    unplug(wrist)  # it opens, but never sends a second picture
    end = time.monotonic() + 6
    while len(opens) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert len(opens) >= 2
    said = "Could not open camera 'wrist'"
    assert rig.wait_for(lambda s: said in (s.message or ""), timeout=4)
    assert rig.state == State.IDLE


def test_a_camera_that_was_missing_at_connect_comes_when_it_is_plugged_in(cams):
    rig, wrist, _ = cams
    rig.cmd(C.DISCONNECT)
    wrist.faults = frozenset({"open_fails"})
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    assert rig.wait_for(lambda s: "Could not open camera 'wrist'" in (s.message or ""))
    wrist.faults = frozenset()
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)


def test_no_reopening_during_a_recording(cams):
    rig, wrist, side = cams
    start(rig, episodes=2, episode_s=30)
    assert wait_phase(rig, "ready")
    opens, others, primary = count_opens(wrist), count_opens(side), count_opens(rig.camera)
    unplug(wrist)
    assert rig.wait_for(lambda s: s.cameras["wrist"].problem == "no frames")
    time.sleep(0.8)
    assert opens == []  # not by itself, also between the episodes
    wrist.faults = frozenset({"camera_stall"})
    refused = rig.cmd(C.RECORD_NEXT)
    assert isinstance(refused, ErrorMsg) and "reopen it" in refused.message

    connect = wrist.connect
    wrist.connect = lambda: (setattr(wrist, "faults", frozenset()), connect())
    assert isinstance(rig.cmd(C.CAMERA_RECONNECT), Ack)  # the button does
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)
    assert len(opens) == 1 and others == [] and primary == []
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert wait_phase(rig, "recording")
    refused = rig.cmd(C.CAMERA_RECONNECT)
    assert isinstance(refused, ErrorMsg) and refused.code == ErrorCode.BUSY


def test_the_button_tries_at_once_and_only_once_at_a_time(cams, monkeypatch):
    rig, wrist, _ = cams
    monkeypatch.setattr(worker_mod, "CAMERA_SILENT_S", 60.0)  # nothing happens by itself
    held = threading.Event()
    opens = count_opens(wrist, lambda: held.wait(3))
    unplug(wrist)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    assert isinstance(rig.cmd(C.CAMERA_RECONNECT), Ack)
    assert isinstance(rig.cmd(C.CAMERA_RECONNECT), Ack)
    time.sleep(0.2)
    held.set()
    assert len(opens) == 1


def test_a_hanging_extra_camera_does_not_block_disconnect(cams):
    rig, wrist, side = cams
    held, close = threading.Event(), wrist.disconnect

    def hangs():
        held.wait(10)
        close()

    wrist.disconnect = hangs
    try:
        began = time.monotonic()
        assert isinstance(rig.cmd(C.DISCONNECT), Ack)
        assert time.monotonic() - began < 2
        assert rig.state == State.DISCONNECTED and not rig.follower.connected
        assert not side.connected and not rig.camera.connected  # the others are closed
        assert "Restart the agent" in (rig.worker.setup_refusal() or "")

        # The arms can be used again; the stuck camera is not touched while it is being closed.
        opens = count_opens(wrist)
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        assert rig.state == State.IDLE and side.connected and opens == []
        assert rig.wait_for(lambda s: "'wrist'" in (s.message or ""))
        time.sleep(0.6)
        assert opens == []
        held.set()  # it lets go at last
        assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)
        assert isinstance(rig.cmd(C.DISCONNECT), Ack)
        assert rig.worker.setup_refusal() is None
    finally:
        held.set()


def test_a_camera_that_opens_after_disconnect_is_closed_again(cams):
    rig, wrist, _ = cams
    inside, held = threading.Event(), threading.Event()

    def stuck():
        inside.set()
        held.wait(10)

    count_opens(wrist, stuck)
    unplug(wrist)
    try:
        assert inside.wait(4)
        assert isinstance(rig.cmd(C.DISCONNECT), Ack)  # gives up waiting for it
        held.set()
        time.sleep(0.05)
        assert rig.wait_for(lambda s: not wrist.connected and not reopening())
        assert not wrist.connected
    finally:
        held.set()


def reopening():
    return [t for t in threading.enumerate() if t.name.startswith("camera-")]


def test_an_emergency_stop_does_not_wait_for_a_camera_that_is_being_opened(cams):
    rig, wrist, _ = cams
    inside, held = threading.Event(), threading.Event()

    def stuck():
        inside.set()
        held.wait(10)

    count_opens(wrist, stuck)
    rig.cmd(C.TELEOP_START)
    unplug(wrist)
    try:
        assert inside.wait(4)
        began = time.monotonic()
        rig.worker.request_estop("e").result(timeout=2)
        assert time.monotonic() - began < 0.3 and rig.state == State.ESTOP
    finally:
        held.set()


# ---------------------------------------------------------------- the threads by themselves


class OneCamera:
    """An arm with one extra camera. ``hold`` keeps its driver call from returning."""

    def __init__(self, fails=False):
        self.calls, self.fails = [], fails
        self.hold = threading.Event()
        self.hold.set()

    def open_extra_camera(self, key):
        self.calls.append("open")
        if self.fails:
            raise ConnectionError("no such camera")

    def close_extra_camera(self, key):
        self.calls.append("close")
        self.hold.wait(5)

    def camera_ages(self):
        return {"wrist": 0.0}


def ended(extras):
    job = extras._cameras["wrist"].job
    job.join(2)
    assert not job.is_alive()


def test_the_button_works_right_after_a_try_that_failed():
    """The finished thread may not have been collected yet: the press must not be lost."""
    arm = OneCamera(fails=True)
    extras = ExtraCameras(arm, retry_s=(30.0,), verify_s=0.2)
    extras.open(["wrist"], 0.0)
    extras.reopen(["wrist"], 0.0, at_once=True)
    ended(extras)
    arm.calls.clear()
    extras.reopen(["wrist"], 0.1, at_once=True)
    ended(extras)
    assert arm.calls == ["close", "open"]


def test_a_camera_is_not_opened_again_once_the_arm_disconnects():
    arm = OneCamera()
    extras = ExtraCameras(arm, retry_s=(0.0,), verify_s=0.2)
    extras.open(["wrist"], 0.0)
    arm.calls.clear()
    arm.hold.clear()
    extras.reopen(["wrist"], 1.0)
    threading.Timer(0.2, arm.hold.set).start()
    assert extras.close(3.0)
    assert "open" not in arm.calls


def test_a_camera_that_is_still_being_closed_says_so_and_opens_right_after(caplog):
    caplog.set_level("INFO")
    arm = OneCamera()
    extras = ExtraCameras(arm, retry_s=(30.0,), verify_s=0.2)
    extras.open(["wrist"], 0.0)
    arm.hold.clear()
    assert not extras.close(0.05)
    assert "still being closed" in extras.open(["wrist"], 1.0)["wrist"]
    assert "still being closed" in extras.error("wrist")
    arm.hold.set()
    ended(extras)
    arm.calls.clear()
    extras.collect(2.0)
    assert "reopened" not in caplog.text
    extras.reopen(["wrist"], 2.0)  # by itself, without the usual wait
    ended(extras)
    assert arm.calls == ["close", "open"]


# ---------------------------------------------------------------- live pictures


def watch(rig, name="wrist"):
    seen = []
    off = rig.worker.extra_preview_subscribe(
        name, width=320, fps=30, callback=lambda: seen.append(rig.worker.extra_preview_latest(name))
    )
    return seen, off


def test_an_extra_camera_has_live_pictures(cams):
    pytest.importorskip("cv2")
    rig, _, _ = cams
    seen, off = watch(rig)
    assert rig.wait_for(lambda s: (s.cameras["wrist"].preview_fps or 0) > 5)
    assert seen[-1][1].startswith(b"\xff\xd8")
    assert rig.worker.snapshot().cameras["side"].preview_fps is None  # nobody looks at it
    rig.cmd(C.PREVIEW_SET, mode="off")
    assert rig.worker.extra_preview_latest("wrist") is None
    rig.cmd(C.PREVIEW_SET, mode="normal")
    count = len(seen)
    rig.cmd(C.DISCONNECT)
    assert rig.worker.extra_preview_latest("wrist") is None
    rig.cmd(C.CONNECT)
    end = time.monotonic() + 3
    while len(seen) <= count + 3 and time.monotonic() < end:
        time.sleep(0.02)
    assert len(seen) > count + 3  # the viewer that stayed sees it again
    off()


def test_an_extra_camera_is_seen_while_the_primary_one_is_gone(cams):
    pytest.importorskip("cv2")
    rig, _, _ = cams
    held = threading.Event()
    count_opens(rig.camera, lambda: held.wait(5))
    try:
        rig.cmd(C.CAMERA_RECONNECT)
        assert rig.wait_for(lambda s: s.camera.problem is not None)
        seen, off = watch(rig)
        assert rig.wait_for(lambda s: (s.cameras["wrist"].preview_fps or 0) > 5)
        off()
    finally:
        held.set()


def test_pictures_come_back_with_the_camera(cams):
    pytest.importorskip("cv2")
    rig, wrist, _ = cams
    seen, off = watch(rig)
    count_opens(wrist, lambda: setattr(wrist, "faults", frozenset()))
    unplug(wrist)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready is False)
    count = len(seen)
    assert rig.wait_for(lambda s: s.cameras["wrist"].ready, timeout=4)
    time.sleep(0.3)
    assert len(seen) > count
    off()

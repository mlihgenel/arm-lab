"""Live pictures of the cameras after the first one (armlab/previewhub.py)."""

from __future__ import annotations

import threading
import time

import pytest

from armlab import preview
from armlab.previewhub import PreviewHub


class Cam:
    """Delivers 60 pictures a second; ``hold`` keeps a read from returning."""

    def __init__(self, name):
        self.name, self.reads = name, 0
        self.hold = threading.Event()
        self.hold.set()

    def latest_timestamp(self):
        return int(time.perf_counter() * 60) / 60

    def read_latest(self, max_age_ms):
        self.reads += 1
        self.hold.wait(5)
        return self.name, self.latest_timestamp()


@pytest.fixture
def encoded(monkeypatch):
    """Every encode as (camera, width); the JPEG names both."""
    done = []

    def encode(frame, *, width=None, quality=70):
        done.append((frame, width))
        return f"{frame} {width}".encode()

    monkeypatch.setattr(preview, "encode_jpeg", encode)
    return done


@pytest.fixture
def hub(encoded):
    hub = PreviewHub(width=640, quality=70, fps=30)
    hub.set_mode("normal")
    yield hub
    assert hub.stop()


def until(what, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return
        time.sleep(0.005)
    pytest.fail("did not happen in time")


def look(hub, camera, width=320, fps=30, seen=lambda: None):
    return hub.subscribe(camera, width=width, fps=fps, callback=seen)


def test_each_watched_camera_has_its_own_picture(hub):
    hub.attach({"wrist": Cam("wrist"), "side": Cam("side")})
    look(hub, "wrist")
    look(hub, "side")
    until(lambda: hub.latest("wrist") and hub.latest("side"))
    assert hub.latest("wrist")[1] == b"wrist 320" and hub.latest("side")[1] == b"side 320"


def test_an_unwatched_camera_is_not_encoded(hub):
    wrist, side = Cam("wrist"), Cam("side")
    hub.attach({"wrist": wrist, "side": side})
    off = look(hub, "wrist")
    until(lambda: hub.latest("wrist"))
    assert hub.fps("wrist") is not None and hub.fps("side") is None
    off()
    time.sleep(0.1)
    reads = wrist.reads
    time.sleep(0.2)
    assert wrist.reads == reads and side.reads == 0
    assert hub.fps("wrist") is None


def test_one_silent_camera_does_not_delay_the_other(hub):
    wrist, side = Cam("wrist"), Cam("side")
    wrist.hold.clear()
    hub.attach({"wrist": wrist, "side": side})
    look(hub, "wrist")
    until(lambda: wrist.reads)
    pictures = []
    look(hub, "side", seen=lambda: pictures.append(1))
    until(lambda: len(pictures) >= 5, 1.0)
    began = time.perf_counter()
    hub.set_mode("low")  # the worker does these: never wait for a camera
    hub.attach({})
    look(hub, "wrist")()
    assert time.perf_counter() - began < 0.05
    wrist.hold.set()


def test_nothing_touches_a_camera_after_attach_empty(hub):
    wrist = Cam("wrist")
    hub.attach({"wrist": wrist})
    look(hub, "wrist")
    until(lambda: hub.latest("wrist"))
    hub.attach({})
    assert hub.latest("wrist") is None
    time.sleep(0.05)  # a read that was under way
    reads = wrist.reads
    time.sleep(0.15)
    assert wrist.reads == reads
    hub.attach({"wrist": wrist})  # connected again: the same viewer sees it again
    until(lambda: hub.latest("wrist"))


def test_the_widest_viewer_decides_up_to_the_limit(hub):
    hub.attach({"wrist": Cam("wrist")})
    look(hub, "wrist", width=320)
    until(lambda: hub.latest("wrist"))
    large = look(hub, "wrist", width=480)
    until(lambda: hub.latest("wrist")[1] == b"wrist 480")
    larger = look(hub, "wrist", width=960)
    until(lambda: hub.latest("wrist")[1] == b"wrist 640")
    hub.configure(width=400, fps=30)
    until(lambda: hub.latest("wrist")[1] == b"wrist 400")
    large()
    larger()
    larger()  # twice does no harm
    until(lambda: hub.latest("wrist")[1] == b"wrist 320")


def test_the_fastest_viewer_decides_up_to_the_limit(hub, encoded):
    hub.attach({"wrist": Cam("wrist")})
    look(hub, "wrist", fps=5)
    until(lambda: encoded)
    encoded.clear()
    time.sleep(1.0)
    assert 3 <= len(encoded) <= 7


def test_off_means_no_picture_and_a_later_viewer_gets_the_mode_too(hub):
    wrist = Cam("wrist")
    hub.set_mode("off")
    hub.attach({"wrist": wrist})
    look(hub, "wrist")
    time.sleep(0.1)
    assert wrist.reads == 0 and hub.latest("wrist") is None
    hub.set_mode("normal")
    until(lambda: hub.latest("wrist"))


def test_after_stop_a_late_viewer_starts_nothing(encoded):
    hub = PreviewHub(width=640, quality=70, fps=30)
    assert hub.stop()
    hub.attach({"wrist": Cam("wrist")})
    look(hub, "wrist")()
    assert not [t for t in threading.enumerate() if t.name == "armlab-preview-wrist"]

"""Preview frame selection (docs/architecture.md, rule 4). Ticks are driven by hand."""

from __future__ import annotations

import time

import numpy as np
import pytest
from pydantic import ValidationError

from armlab import preview
from armlab.config import PreviewConfig


class FakeCamera:
    def __init__(self) -> None:
        self.ts = time.perf_counter()
        self.reads: list[float] = []

    def latest_timestamp(self) -> float:
        return self.ts

    def read_latest(self, max_age_ms: float):
        self.reads.append(self.ts)
        return np.zeros((4, 4, 3), dtype=np.uint8), self.ts


@pytest.fixture(autouse=True)
def no_opencv(monkeypatch):
    monkeypatch.setattr(preview, "encode_jpeg", lambda *_a, **_k: b"jpeg")


def run(mode, *, source_fps: float, fps: float = 30, seconds: float = 1.0) -> list[float]:
    """Capture times (s from start) of the frames encoded from ``seconds`` of camera output."""
    enc = preview.PreviewEncoder(fps=fps)
    cam = FakeCamera()
    enc.attach(cam)
    enc.set_mode(mode)
    enc.subscribe(lambda: None)  # nothing is encoded without a viewer
    start = cam.ts  # later frames are "in the future"; only the stale-frame guard cares
    for i in range(round(source_fps * seconds)):
        cam.ts = start + i / source_fps
        enc._tick()
        enc._tick()  # the same frame is never encoded twice
    return [t - start for t in cam.reads]


@pytest.mark.parametrize(
    ("source_fps", "cap", "every"),
    [
        (30, 30, 1),  # every camera frame
        (30.3, 30, 1),  # a slightly fast camera clock must not cause periodic drops
        (15, 30, 1),  # slower camera sets the pace
        (60, 30, 2),
        (30, 10, 3),  # even decimation, no beating
    ],
)
def test_normal_mode_picks_frames_evenly(source_fps, cap, every):
    taken = run("normal", source_fps=source_fps, fps=cap, seconds=2.0)
    assert len(taken) == pytest.approx(source_fps * 2.0 / every, abs=1)
    gaps = np.diff(taken)
    assert gaps == pytest.approx(np.full(len(gaps), every / source_fps))


def test_low_mode_is_two_fps():
    taken = run("low", source_fps=30, seconds=2.0)
    assert np.diff(taken) == pytest.approx([0.5] * (len(taken) - 1))
    assert len(taken) == 4


def test_off_mode_reads_nothing():
    assert run("off", source_fps=30) == []


def test_preview_fps_defaults_to_30_and_must_be_positive():
    assert PreviewConfig().fps == 30
    with pytest.raises(ValidationError):
        PreviewConfig(fps=0)


def test_nothing_is_encoded_while_nobody_watches():
    enc = preview.PreviewEncoder(fps=30)
    cam = FakeCamera()
    enc.attach(cam)
    enc.set_mode("normal")
    assert not enc.watched()
    assert enc.status_stats()[3] is False
    for _ in range(10):
        cam.ts += 1 / 30
        enc._tick()
    assert cam.reads == []  # no read, no JPEG
    unsubscribe = enc.subscribe(lambda: None)
    assert enc.watched()
    assert enc.status_stats()[3] is True
    enc._tick()
    assert len(cam.reads) == 1  # the first frame is taken at once
    unsubscribe()
    fps, age, _, watched = enc.status_stats()
    assert fps > 0 and age is not None  # rolling window still holds a JPEG
    assert watched is False
    cam.ts += 1
    enc._tick()
    assert len(cam.reads) == 1  # and it stops again when the last viewer goes


def test_a_new_viewer_is_not_stale_while_its_first_jpeg_is_on_its_way():
    enc = preview.PreviewEncoder(fps=30)
    enc.attach(FakeCamera())
    enc.set_mode("normal")
    enc.subscribe(lambda: None)  # no JPEG yet: the panel would close the stream if it read "stale"
    assert enc.stats()[2] is False
    enc._watch_since -= preview.WATCH_GRACE_S + 1  # the grace is over and still no frame
    assert enc.stats()[2] is True


def test_a_second_viewer_does_not_restart_the_rate_limit():
    enc = preview.PreviewEncoder(fps=30)
    cam = FakeCamera()
    enc.attach(cam)
    enc.set_mode("low")  # 2 frames a second
    enc.subscribe(lambda: None)
    enc._tick()
    assert len(cam.reads) == 1
    cam.ts += 0.033  # far too soon for another low-mode frame
    enc.subscribe(lambda: None)  # a second viewer joins
    enc._tick()
    assert len(cam.reads) == 1


def test_a_simulated_camera_is_sent_sharper_than_a_real_one():
    """Its pictures are flat colours with hard edges, and drawing them costs more than sending."""
    from armlab.config import PreviewConfig, SafetyConfig
    from armlab.hw.mock import MockArm
    from armlab.worker import Worker
    from tests.test_sim_views import _sim_device

    sim = _sim_device()
    real = sim.model_copy(update={"robot": sim.teleop})
    chosen = sim.model_copy(update={"preview": PreviewConfig(quality=97)})
    for device, wanted in ((sim, 90), (real, 70), (chosen, 97)):
        arms = MockArm("follower", device.teleop), MockArm("leader", device.teleop)
        worker = Worker(device, SafetyConfig(), *arms)
        assert worker._preview_enc.quality == worker._extra_previews._quality == wanted


def test_a_computer_without_opencv_says_why_there_is_no_picture(monkeypatch):
    from armlab import installation, preview

    how = installation.command("pip install opencv-python-headless", "sim")
    assert preview.unavailable() is None
    monkeypatch.setattr(preview.importlib.util, "find_spec", lambda name: None)
    assert "need OpenCV" in preview.unavailable() and preview.unavailable().endswith(how)

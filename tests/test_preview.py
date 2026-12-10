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

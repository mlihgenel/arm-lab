"""Choosing a camera mode from what the camera really delivered (no camera is opened here)."""

from __future__ import annotations

import pytest

from armlab import cameradetect
from armlab.cameradetect import choose_mode, snap_rate


def mode(asked, got, fps):
    return {"asked": list(asked), "width": got[0], "height": got[1], "fps": fps}


def test_the_first_mode_that_arrives_as_asked_wins():
    modes = [mode((640, 480, 30), (640, 480), 29.8), mode((1280, 720, 30), (1280, 720), 30.0)]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 30}


def test_a_mode_that_arrives_too_slowly_is_passed_over():
    modes = [
        mode((640, 480, 30), (640, 480), 14.8),  # asked 30, got half
        mode((1280, 720, 30), (1280, 720), 9.1),
        mode((640, 480, 15), (640, 480), 15.0),
    ]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 15}


def test_a_driver_that_changes_the_size_is_not_believed():
    modes = [mode((1920, 1080, 30), (1280, 720), 30.0), mode((640, 480, 30), (640, 480), 30.0)]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 30}


def test_when_nothing_arrives_as_asked_the_label_is_the_truth():
    modes = [mode((640, 480, 30), (320, 240), 29.7), mode((1280, 720, 30), (320, 240), 5.0)]
    assert choose_mode(modes) == {"width": 320, "height": 240, "fps": 30}


def test_no_picture_is_no_mode():
    assert choose_mode([]) is None
    assert choose_mode([mode((640, 480, 30), (640, 480), 0.0)]) is None


@pytest.mark.parametrize(
    "measured, expected", [(29.7, 30), (14.4, 15), (59.0, 60), (7.3, 7), (0.2, 1), (500.0, 120)]
)
def test_measured_rates_become_usual_rates(measured, expected):
    assert snap_rate(measured) == expected


def test_a_child_that_fails_gives_a_readable_error(monkeypatch):
    import subprocess

    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "OpenCV: a note\n", "Segmentation fault")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(cameradetect.DetectError, match="Segmentation fault"):
        cameradetect.detect("0", 5)

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(cameradetect.DetectError, match="did not answer"):
        cameradetect.detect("0", 5)


def test_the_child_prints_one_json_line_without_opencv_or_with_a_bad_path(capsys, monkeypatch):
    import json

    monkeypatch.setattr(
        cameradetect,
        "detect_in_process",
        lambda path: (_ for _ in ()).throw(cameradetect.DetectError("no camera")),
    )
    assert cameradetect._main(["0"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {"error": "no camera"}

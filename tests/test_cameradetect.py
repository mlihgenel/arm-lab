"""Choosing a camera mode from what the camera really delivered (no camera is opened here)."""

from __future__ import annotations

import pytest

from armlab import cameradetect
from armlab.cameradetect import choose_mode, snap_rate


def mode(asked, got, fps):
    return {"asked": list(asked), "width": got[0], "height": got[1], "fps": fps}


def test_the_first_mode_that_arrives_as_asked_wins():
    modes = [mode((640, 480, 30), (640, 480), 29.8), mode((1280, 720, 30), (1280, 720), 30.0)]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 30, "fourcc": None}


def test_a_mode_that_arrives_too_slowly_is_passed_over():
    modes = [
        mode((640, 480, 30), (640, 480), 14.8),  # asked 30, got half
        mode((1280, 720, 30), (1280, 720), 9.1),
        mode((640, 480, 15), (640, 480), 15.0),
    ]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 15, "fourcc": None}


def test_a_driver_that_changes_the_size_is_not_believed():
    modes = [mode((1920, 1080, 30), (1280, 720), 30.0), mode((640, 480, 30), (640, 480), 30.0)]
    assert choose_mode(modes) == {"width": 640, "height": 480, "fps": 30, "fourcc": None}


def test_when_nothing_arrives_as_asked_the_label_is_the_truth():
    modes = [mode((640, 480, 30), (320, 240), 29.7), mode((1280, 720, 30), (320, 240), 5.0)]
    assert choose_mode(modes) == {"width": 320, "height": 240, "fps": 30, "fourcc": None}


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


# ------------------------------------------------------------------------------ a pretend camera


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def fake_cv2(monkeypatch, behaviour, default="YUYV", opens=True):
    """A camera whose rate depends on the pixel format: ``behaviour[(fourcc, w, h)] = fps``."""
    import sys
    from types import ModuleType

    import numpy as np

    from armlab import preview

    clock = Clock()
    monkeypatch.setattr(cameradetect.time, "perf_counter", clock)
    monkeypatch.setattr(preview, "encode_jpeg", lambda frame, **kw: b"jpeg")
    cv2 = ModuleType("cv2")
    cv2.CAP_PROP_FOURCC, cv2.CAP_PROP_FRAME_WIDTH = 6, 3
    cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FPS, cv2.COLOR_BGR2RGB = 4, 5, 0
    code = lambda text: sum(ord(c) << 8 * i for i, c in enumerate(text))  # noqa: E731
    cv2.VideoWriter = type("VideoWriter", (), {"fourcc": staticmethod(lambda *c: code("".join(c)))})
    cv2.cvtColor = lambda frame, _: frame
    opened = []

    class Capture:
        def __init__(self, source):
            opened.append(source)
            self.props = {6: code(default), 3: 640, 4: 480, 5: 30}

        def isOpened(self):
            return opens

        def release(self):
            pass

        def get(self, prop):
            return self.props[prop]

        def set(self, prop, value):
            self.props[prop] = value
            return True

        def read(self):
            fourcc = "".join(chr((int(self.props[6]) >> 8 * i) & 0xFF) for i in range(4))
            w, h = int(self.props[3]), int(self.props[4])
            fps = behaviour.get((fourcc, w, h))
            if fps is None:  # this size does not exist: the driver keeps 640x480
                w, h, fps = 640, 480, behaviour.get((fourcc, 640, 480), 30)
            clock.t += 1 / fps
            return True, np.zeros((h, w, 3), dtype=np.uint8)

    cv2.VideoCapture = Capture
    monkeypatch.setitem(sys.modules, "cv2", cv2)
    monkeypatch.setattr(
        cameradetect, "lerobot_check", lambda path, mode: {"ok": True, "error": None}
    )
    return opened


def test_a_mode_too_slow_in_the_cameras_format_is_found_in_another(monkeypatch):
    opened = fake_cv2(monkeypatch, {("YUYV", 640, 480): 15, ("MJPG", 640, 480): 30})
    out = cameradetect.detect_in_process("0")
    assert out["chosen"] == {"width": 640, "height": 480, "fps": 30, "fourcc": "MJPG"}
    assert out["default_fourcc"] == "YUYV"
    assert [(m["fourcc"], m["fps"]) for m in out["modes"]] == [(None, 15.0), ("MJPG", 30.0)]
    assert out["lerobot"]["ok"] is True
    assert opened == [0]  # YUYV was skipped (the camera's own), MJPG needed no reopening


def test_the_cameras_own_format_wins_when_it_delivers(monkeypatch):
    fake_cv2(monkeypatch, {("YUYV", 640, 480): 30, ("MJPG", 640, 480): 30})
    out = cameradetect.detect_in_process("0")
    assert out["chosen"]["fourcc"] is None and len(out["modes"]) == 1


def test_after_another_format_the_camera_is_reopened_for_its_own(monkeypatch):
    # 640x480 never reaches 30; 1280x720 does in the camera's own format
    opened = fake_cv2(
        monkeypatch,
        {("YUYV", 640, 480): 10, ("MJPG", 640, 480): 12, ("YUYV", 1280, 720): 30},
    )
    out = cameradetect.detect_in_process("2")
    assert out["chosen"] == {"width": 1280, "height": 720, "fps": 30, "fourcc": None}
    assert opened == [2, 2]  # reopened before trying the camera's own format again


def test_a_camera_that_does_not_open_says_so(monkeypatch):
    fake_cv2(monkeypatch, {}, opens=False)
    with pytest.raises(cameradetect.DetectError, match="did not open"):
        cameradetect.detect_in_process("0")


def test_without_lerobot_the_check_says_not_checked(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_lerobot(name, *a, **kw):
        if name.startswith("lerobot"):
            raise ImportError(name)
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_lerobot)
    out = cameradetect.lerobot_check("0", {"width": 640, "height": 480, "fps": 30})
    assert out["ok"] is None and "not checked" in out["error"]


def test_the_lerobot_check_reports_lerobots_own_refusal(monkeypatch):
    import sys
    from types import ModuleType

    closed = []

    class Camera:
        is_connected = False

        def __init__(self, cfg):
            self.cfg = cfg

        def connect(self):
            raise RuntimeError("OpenCVCamera(0) failed to set fps=30 (actual_fps=15.0).")

        def disconnect(self):
            closed.append(True)

    opencv = ModuleType("lerobot.cameras.opencv")
    opencv.OpenCVCamera = Camera
    opencv.OpenCVCameraConfig = lambda **kw: kw
    for name in ("lerobot", "lerobot.cameras"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "lerobot.cameras.opencv", opencv)
    out = cameradetect.lerobot_check(
        "0", {"width": 640, "height": 480, "fps": 30, "fourcc": "MJPG"}
    )
    assert out == {
        "ok": False,
        "error": "RuntimeError: OpenCVCamera(0) failed to set fps=30 (actual_fps=15.0).",
    }

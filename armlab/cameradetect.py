"""Find out what a camera really delivers, so nobody has to type a size or a frame rate.

A camera driver often *accepts* a size or rate it cannot deliver and quietly gives another one
(1920x1080 at 60 asked, 1280x720 at 30 received). A recording would then carry labels that do not
match its pictures. So the choice is measured: ask for a few usual modes, read some frames, and keep
the first mode that arrives as asked. This opens the camera, so it runs in a child process (see
``armlab.setupmode.probe_camera`` for why) and only when the user asks to find cameras.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from armlab import oscompat

# Usual modes, best first: what LeRobot datasets and the panel are built for comes first.
MODES: tuple[tuple[int, int, int], ...] = ((640, 480, 30), (1280, 720, 30), (640, 480, 15))
WARMUP_FRAMES = 3
MEASURE_FRAMES = 12
MODE_BUDGET_S = 2.5  # per mode: a camera that is slower than this is not delivering the mode
GOOD_FPS_SHARE = 0.8  # measured rate / asked rate that still counts as delivered
USUAL_RATES = (5, 10, 15, 20, 24, 25, 30, 50, 60)
# Pixel formats tried when a mode does not arrive with the camera's own: many USB 2 cameras give
# 1280x720 at 30 only as MJPG, and some need YUYV for a clean picture.
FOURCCS: tuple[str | None, ...] = (None, "MJPG", "YUYV")


class DetectError(Exception):
    """The camera could not be read. The text is shown to the user."""


def snap_rate(measured: float) -> int:
    """A measured rate as a usual one (29.7 → 30), else the nearest whole number (1 to 120)."""
    near = min(USUAL_RATES, key=lambda r: abs(r - measured))
    if abs(near - measured) <= 0.1 * near:
        return near
    return max(1, min(120, round(measured)))


def choose_mode(modes: list[dict[str, Any]]) -> dict[str, int] | None:
    """The mode to record in. ``modes``: what each asked mode really gave, best first.

    Each is ``{"asked": [w, h, fps], "width": w, "height": h, "fps": measured}``. The first one
    that arrived at the size asked and at least ``GOOD_FPS_SHARE`` of the rate asked wins. If none
    did, the first one that gave any picture wins, under its real size and rate: a label that is
    true beats one that is wanted.
    """
    for mode in modes:
        asked_w, asked_h, asked_fps = mode["asked"]
        if (mode["width"], mode["height"]) == (asked_w, asked_h) and mode[
            "fps"
        ] >= GOOD_FPS_SHARE * asked_fps:
            return {
                "width": asked_w,
                "height": asked_h,
                "fps": asked_fps,
                "fourcc": mode.get("fourcc"),
            }
    for mode in modes:
        if mode["fps"] > 0:
            return {
                "width": mode["width"],
                "height": mode["height"],
                "fps": snap_rate(mode["fps"]),
                "fourcc": mode.get("fourcc"),
            }
    return None


def _fourcc_text(code: float) -> str | None:
    value = int(code)
    text = "".join(chr((value >> 8 * i) & 0xFF) for i in range(4))
    return text if value and text.isprintable() and text.strip() else None


def _measure(cap: Any, cv2: Any, w: int, h: int, fps: int, fourcc: str | None) -> Any:
    """Ask for one mode, read frames for a while; ``(result, last frame)`` or ``(None, None)``."""
    if fourcc:  # before the size, as LeRobot does it (except on Windows)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*fourcc))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    cap.set(cv2.CAP_PROP_FPS, fps)
    for _ in range(WARMUP_FRAMES):
        cap.read()
    started, count, frame = time.perf_counter(), 0, None
    while count < MEASURE_FRAMES and time.perf_counter() - started < MODE_BUDGET_S:
        ok, got = cap.read()
        if ok and got is not None:
            frame, count = got, count + 1
    elapsed = time.perf_counter() - started
    if frame is None:
        return None, None
    got_h, got_w = frame.shape[:2]
    result = {
        "asked": [w, h, fps],
        "fourcc": fourcc,
        "width": int(got_w),
        "height": int(got_h),
        "fps": round(count / elapsed, 1) if elapsed > 0 else 0.0,
    }
    return result, frame


def camera_label(path: str) -> str | None:
    """The camera's own name (Linux: from sysfs, as LeLab and Chrome read it), or None."""
    import os
    import re

    from armlab import camerasetup

    real = f"/dev/video{path}" if camerasetup.is_index(path) else os.path.realpath(path)
    match = re.fullmatch(r"/dev/video([0-9]+)", real)
    if not match or not sys.platform.startswith("linux"):
        return None
    for leaf in ("device/interface", "name"):
        try:
            name = Path(f"/sys/class/video4linux/video{match[1]}/{leaf}").read_text().strip()
        except (OSError, UnicodeError):
            continue
        if name:
            return name
    return None


def lerobot_check(path: str, mode: dict[str, Any]) -> dict[str, Any]:
    """Open the camera the way a recording will (LeRobot's ``OpenCVCamera.connect``, with its own
    size, rate and format checks and its warm-up), read one frame, close it.

    ``ok`` is None when LeRobot is not installed here: the mode was measured, not checked."""
    try:
        from lerobot.cameras.opencv import OpenCVCamera

        from armlab.config import CameraConfig
        from armlab.hw.lerobot_backend import _opencv_config
    except ImportError:
        return {"ok": None, "error": "LeRobot is not installed on this computer: not checked"}
    cfg = CameraConfig(
        path=path,
        width=mode["width"],
        height=mode["height"],
        fps=mode["fps"],
        fourcc=mode.get("fourcc"),
    )
    cam = OpenCVCamera(_opencv_config(cfg))
    try:
        cam.connect()
        cam.read()
        return {"ok": True, "error": None}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            if cam.is_connected:
                cam.disconnect()
        except Exception:  # noqa: BLE001 - closing a failed camera
            pass


def detect_in_process(path: str) -> dict[str, Any]:
    """Open the camera at ``path``, measure the usual modes (with other pixel formats when the
    camera's own does not deliver one), then check the chosen mode with LeRobot. Main thread of a
    child process."""
    import cv2

    from armlab import camerasetup
    from armlab.preview import encode_jpeg

    source: int | str = int(path) if camerasetup.is_index(path) else path

    def open_camera() -> Any:
        cap = cv2.VideoCapture(source)
        if not cap.isOpened():
            cap.release()
            raise DetectError(
                f"camera {path!r} did not open. Is it plugged in, and not used by another "
                "program? If macOS or Windows showed a camera permission box, allow it and "
                "search again (the first search only asks for permission)."
            )
        return cap

    cap = open_camera()
    default_fourcc = _fourcc_text(cap.get(cv2.CAP_PROP_FOURCC))
    jpeg = b""
    results: list[dict[str, Any]] = []
    changed_format = False
    try:
        for w, h, fps in MODES:
            delivered = False
            for fourcc in FOURCCS:
                if fourcc is not None and fourcc == default_fourcc:
                    continue  # the same as the camera's own
                if fourcc is None and changed_format:
                    cap.release()  # back to the camera's own format: open it afresh
                    cap = open_camera()
                    changed_format = False
                result, frame = _measure(cap, cv2, w, h, fps, fourcc)
                changed_format = changed_format or fourcc is not None
                if result is None:
                    continue
                results.append(result)
                if not jpeg:
                    jpeg = encode_jpeg(
                        cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), width=640, quality=70
                    )
                chosen = choose_mode([result])
                if chosen and (chosen["width"], chosen["height"], chosen["fps"]) == (w, h, fps):
                    delivered = True
                    break
            if delivered:
                break  # a usual mode arrived as asked: nothing better to look for
    finally:
        cap.release()
    if not results:
        raise DetectError(f"camera {path!r} opened but gave no picture")
    chosen = choose_mode(results)
    if chosen is None:
        raise DetectError(f"camera {path!r} gave no picture")
    return {
        "jpeg": base64.b64encode(jpeg).decode(),
        "modes": results,
        "chosen": chosen,
        "default_fourcc": default_fourcc,
        "label": camera_label(path),
        "lerobot": lerobot_check(path, chosen),  # after the capture above is closed
    }


def detect(path: str, timeout: float) -> dict[str, Any]:
    """Measure one camera in a child process. Raises :class:`DetectError`."""
    try:
        done = subprocess.run(
            [*oscompat.module_command("armlab.cameradetect"), path],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise DetectError(
            f"camera {path!r} did not answer in {timeout:.0f} s. If a permission box is waiting "
            "for you, allow it and search again."
        ) from None
    last = done.stdout.strip().splitlines()[-1:] or [""]
    try:
        reply = json.loads(last[0])
    except ValueError:
        detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no answer"]
        raise DetectError(f"camera {path!r} failed: {detail[0][:200]}") from None
    if "error" in reply:
        raise DetectError(str(reply["error"]))
    return reply


def _main(argv: list[str]) -> int:
    """``python -m armlab.cameradetect PATH``: one JSON line, never a traceback."""
    try:
        out: dict[str, Any] = detect_in_process(argv[0])
    except DetectError as exc:
        out = {"error": str(exc)}
    except ImportError:
        out = {"error": "OpenCV is not installed, so cameras cannot be searched"}
    except Exception as exc:
        out = {"error": f"camera failed: {type(exc).__name__}: {exc}"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))

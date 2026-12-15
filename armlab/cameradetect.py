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
from typing import Any

# Usual modes, best first: what LeRobot datasets and the panel are built for comes first.
MODES: tuple[tuple[int, int, int], ...] = ((640, 480, 30), (1280, 720, 30), (640, 480, 15))
WARMUP_FRAMES = 3
MEASURE_FRAMES = 12
MODE_BUDGET_S = 2.5  # per mode: a camera that is slower than this is not delivering the mode
GOOD_FPS_SHARE = 0.8  # measured rate / asked rate that still counts as delivered
USUAL_RATES = (5, 10, 15, 20, 24, 25, 30, 50, 60)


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
            return {"width": asked_w, "height": asked_h, "fps": asked_fps}
    for mode in modes:
        if mode["fps"] > 0:
            return {"width": mode["width"], "height": mode["height"], "fps": snap_rate(mode["fps"])}
    return None


def detect_in_process(path: str) -> dict[str, Any]:
    """Open the camera at ``path`` and measure the usual modes. Main thread of a child process."""
    import cv2

    from armlab import camerasetup
    from armlab.preview import encode_jpeg

    source: int | str = int(path) if camerasetup.is_index(path) else path
    cap = cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            raise DetectError(
                f"camera {path!r} did not open. Is it plugged in, and not used by another "
                "program? If macOS or Windows showed a camera permission box, allow it and "
                "search again (the first search only asks for permission)."
            )
        jpeg = b""
        results: list[dict[str, Any]] = []
        for w, h, fps in MODES:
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
                continue
            got_h, got_w = frame.shape[:2]
            results.append(
                {
                    "asked": [w, h, fps],
                    "width": int(got_w),
                    "height": int(got_h),
                    "fps": round(count / elapsed, 1) if elapsed > 0 else 0.0,
                }
            )
            if not jpeg:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                jpeg = encode_jpeg(rgb, width=640, quality=70)
            if choose_mode(results[-1:]) == {"width": w, "height": h, "fps": fps}:
                break  # delivered as asked: nothing better to look for
        if not results:
            raise DetectError(f"camera {path!r} opened but gave no picture")
        return {"jpeg": base64.b64encode(jpeg).decode(), "modes": results}
    finally:
        cap.release()


def detect(path: str, timeout: float) -> dict[str, Any]:
    """Measure one camera in a child process. Raises :class:`DetectError`."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", "armlab.cameradetect", path],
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

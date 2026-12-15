"""Camera choices for a device file, decided without opening a camera.

Opening a camera is what asks for the camera permission on macOS and Windows, and what can
hang on a half-working device. Setup therefore only lists and checks *names*: nothing here
imports OpenCV. The camera is first opened when the panel asks for a preview or a recording.

The first camera is the primary one: it is shown in the panel and its state is also the legacy
``camera`` status field. The others are recorded and watched, but not previewed.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass

NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
DEFAULT_NAME = "front"
SIZE_RE = re.compile(r"([0-9]{2,4})x([0-9]{2,4})")
MAX_CAMERAS = 6
FPS_RANGE = (1, 120)
SIZE_RANGE = (16, 4096)
FOURCC_RE = re.compile(r"[A-Z0-9]{3}[A-Z0-9 ]")


class CameraSetupError(ValueError):
    pass


@dataclass(frozen=True)
class CameraDraft:
    name: str
    path: str  # a device path (Linux, stable if possible) or an index such as "0" (macOS/Windows)
    width: int = 640
    height: int = 480
    fps: int = 30
    fourcc: str | None = None  # pixel format (MJPG, YUYV); None: the camera's own default


INDEX_RE = re.compile(
    r"[0-9]{1,6}"
)  # ASCII digits only ("²" passes str.isdigit(), not int()); short


def is_index(text: str) -> bool:
    """A menu number or a camera index. Never ``str.isdigit()``: it accepts "²", int() does not."""
    return INDEX_RE.fullmatch(text) is not None


def parse_size(text: str) -> tuple[int, int]:
    match = SIZE_RE.fullmatch(text.strip().lower())
    if not match:
        raise CameraSetupError(f"{text!r} is not a size like 640x480")
    return check_size(int(match.group(1)), int(match.group(2)))


def check_size(width: int, height: int) -> tuple[int, int]:
    low, high = SIZE_RANGE
    if not (low <= width <= high and low <= height <= high):
        raise CameraSetupError(f"a camera size must be between {low} and {high} pixels")
    return width, height


def normalise_path(path: str) -> str:
    """An index is one ASCII integer without leading zeros ("00" is "0"); a path stays as is."""
    path = path.strip()
    return str(int(path)) if INDEX_RE.fullmatch(path) else path


def parse_camera(spec: str, *, first: bool, size=(640, 480), fps: int = 30) -> CameraDraft:
    """``NAME=PATH``, or a bare ``PATH`` for the first camera (it is called ``front``)."""
    name, sep, path = spec.partition("=")
    if not sep:
        if not first:
            raise CameraSetupError(f"{spec!r}: name the other cameras, as NAME=PATH")
        name, path = DEFAULT_NAME, spec
    return check_draft(CameraDraft(name.strip(), normalise_path(path), size[0], size[1], fps))


def check_draft(draft: CameraDraft) -> CameraDraft:
    """Every field of one camera: the entrance for the terminal now, and for any panel later."""
    name, path = draft.name, draft.path
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise CameraSetupError(
            f"{name!r} is not a camera name: lowercase letters, digits and _, "
            "starting with a letter"
        )
    if not isinstance(path, str) or not path or path.lower() == "none":
        raise CameraSetupError(f"camera {name!r} needs a path or an index")
    if path.startswith("-") or any(c in path for c in "\r\n\x00"):
        raise CameraSetupError(f"{path!r} is not a camera path")
    if path != normalise_path(path):
        raise CameraSetupError(f"{path!r}: write an index without leading zeros or spaces")
    lo, hi = FPS_RANGE
    if isinstance(draft.fps, bool) or not isinstance(draft.fps, int) or not lo <= draft.fps <= hi:
        raise CameraSetupError(f"frames per second must be between {lo} and {hi}")
    check_size(draft.width, draft.height)
    if draft.fourcc is not None and (
        not isinstance(draft.fourcc, str) or not FOURCC_RE.fullmatch(draft.fourcc)
    ):
        raise CameraSetupError(f"{draft.fourcc!r} is not a pixel format such as MJPG or YUYV")
    return draft


def path_key(path: str, *, linux: bool | None = None) -> str:
    """Two spellings of one camera compare equal. On Linux OpenCV opens an index N as
    ``/dev/videoN``, so ``0``, ``/dev/video0`` and a by-id link to it are one camera."""
    linux = sys.platform.startswith("linux") if linux is None else linux
    if INDEX_RE.fullmatch(path):
        index = str(int(path))
        return os.path.realpath(f"/dev/video{index}") if linux else index
    return os.path.realpath(path)


def validate(drafts: list[CameraDraft], *, linux: bool | None = None) -> list[CameraDraft]:
    """Check every camera, and refuse the same name twice or the same camera twice: that would
    record one stream under two names (or lose one). Run before a device file is written."""
    if len(drafts) > MAX_CAMERAS:
        raise CameraSetupError(f"at most {MAX_CAMERAS} cameras")
    names: set[str] = set()
    paths: dict[str, str] = {}
    for draft in drafts:
        check_draft(draft)
        if draft.name in names:
            raise CameraSetupError(f"two cameras are called {draft.name!r}")
        names.add(draft.name)
        key = path_key(draft.path, linux=linux)
        if key in paths:
            raise CameraSetupError(
                f"{draft.name!r} and {paths[key]!r} are the same camera ({draft.path})"
            )
        paths[key] = draft.name
    return drafts


def stable_path(path: str, links: Mapping[str, str]) -> str | None:
    """A stable name for ``/dev/videoN``: the by-id or by-path link that points to it.

    ``links`` maps link paths to their targets (``{"/dev/v4l/by-id/usb-X-video-index0":
    "/dev/video2"}``). ``/dev/videoN`` can change between reboots and with the plug order, a
    by-id link does not. None when ``path`` is not a plain ``/dev/videoN`` or has no link."""
    if not re.fullmatch(r"/dev/video[0-9]+", path):
        return None
    by_id = sorted(link for link, target in links.items() if target == path and "by-id" in link)
    by_path = sorted(link for link, target in links.items() if target == path and "by-path" in link)
    return (by_id or by_path or [None])[0]

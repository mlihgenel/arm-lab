"""Where LeRobot calibration files live, on any computer, whatever LeRobot calibrated the arm.

LeRobot keeps one ``<id>.json`` per arm under a root folder, and that root and the sub-folder names
are not the same everywhere:

- the root is ``HF_LEROBOT_CALIBRATION``, else ``HF_LEROBOT_HOME/calibration``, else
  ``HF_HOME/lerobot/calibration``; without ``HF_HOME`` huggingface_hub uses
  ``XDG_CACHE_HOME/huggingface``, else ``~/.cache/huggingface`` (the same rules in LeRobot 0.3.3,
  0.4.4 and 0.7.1, Windows included);
- LeRobot 0.4 and later use ``robots/so_follower`` and ``teleoperators/so_leader``; up to 0.3 the
  SO-101 folders were ``robots/so101_follower`` and ``teleoperators/so101_leader``;
- a device file (ours or LeRobot's) may name its own ``calibration_dir``.

The supported LeRobot lines (0.4.4 and 0.7) only read the new sub-folders, so a file found anywhere
else is *copied* there before a device uses it; the original is never moved or deleted.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

ROLES = ("follower", "leader")
CURRENT = {"follower": ("robots", "so_follower"), "leader": ("teleoperators", "so_leader")}
LEGACY = {"follower": ("robots", "so101_follower"), "leader": ("teleoperators", "so101_leader")}


def lerobot_root(env: dict[str, str] | None = None) -> Path:
    """LeRobot's calibration root, by its own rules (see the module docstring)."""
    env = os.environ if env is None else env
    if env.get("HF_LEROBOT_CALIBRATION"):
        return Path(env["HF_LEROBOT_CALIBRATION"]).expanduser()
    if env.get("HF_LEROBOT_HOME"):
        return Path(env["HF_LEROBOT_HOME"]).expanduser() / "calibration"
    if env.get("HF_HOME"):
        hf_home = Path(env["HF_HOME"]).expanduser()
    else:
        hf_home = Path(env.get("XDG_CACHE_HOME") or "~/.cache").expanduser() / "huggingface"
    return hf_home / "lerobot" / "calibration"


def current_path(root: Path, role: str, calib_id: str) -> Path:
    """Where LeRobot 0.4+ reads ``calib_id`` of ``role`` under ``root``."""
    kind, sub = CURRENT[role]
    return Path(root).expanduser() / kind / sub / f"{calib_id}.json"


@dataclass(frozen=True)
class Found:
    id: str
    path: Path
    root: Path  # the calibration root it was found under
    legacy: bool  # in a LeRobot <= 0.3 sub-folder
    source: str  # "lerobot" (the default root), "device <name>", or "added"


def roots(extra: list[Path] | None = None) -> list[tuple[Path, str]]:
    """Every calibration root to look in: LeRobot's, each device file's own, then ``extra``."""
    import yaml

    from armlab import paths

    out: list[tuple[Path, str]] = [(lerobot_root(), "lerobot")]
    for entry in paths.list_devices():
        if entry.builtin:
            continue
        try:
            data = yaml.safe_load(entry.path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError):
            continue
        own = data.get("calibration_dir") if isinstance(data, dict) else None
        if isinstance(own, str) and own.strip():
            out.append((Path(own).expanduser(), f"device {entry.name}"))
    out += [(Path(p).expanduser(), "added") for p in extra or []]
    seen: set[str] = set()
    unique = []
    for root, source in out:
        key = os.path.realpath(root)
        if key not in seen:
            seen.add(key)
            unique.append((root, source))
    return unique


def find(role: str, extra: list[Path] | None = None) -> list[Found]:
    """Every calibration file of ``role`` in every root, new sub-folders before old ones."""
    found: list[Found] = []
    seen: set[str] = set()
    for root, source in roots(extra):
        for legacy, (kind, sub) in ((False, CURRENT[role]), (True, LEGACY[role])):
            folder = root / kind / sub
            try:
                files = sorted(folder.glob("*.json"))
            except OSError:
                continue
            for path in files:
                key = os.path.realpath(path)
                if key in seen or not path.is_file():
                    continue
                seen.add(key)
                found.append(Found(path.stem, path, root, legacy, source))
    return found


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CopyConflict(Exception):
    """Another file of the same name is already where the copy would go."""


def bring_to(found_path: Path, root: Path, role: str, calib_id: str) -> Path | None:
    """Make ``found_path`` readable as ``calib_id`` by LeRobot 0.4+ under ``root``.

    Nothing happens when it is already there (same file, or the same content). Otherwise it is
    copied; the original stays. A *different* file already at the target is never replaced:
    :class:`CopyConflict` says so. Returns the new copy, or None when nothing was copied.
    """
    target = current_path(root, role, calib_id)
    if os.path.realpath(target) == os.path.realpath(found_path):
        return None
    if target.exists():
        if target.is_file() and _digest(target) == _digest(found_path):
            return None
        raise CopyConflict(
            f"{target} already exists with other values; it was not replaced. Rename one of "
            f"them, or remove the one you do not use."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    shutil.copy2(found_path, tmp)
    os.replace(tmp, target)
    return target

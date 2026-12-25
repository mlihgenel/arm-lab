"""Validated local settings and device backups."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import math
import os
import re
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from armlab import config, oscompat, paths
from armlab.config import DeviceConfig, SafetyConfig


class Conflict(RuntimeError):
    """A settings change needs a fresh view or explicit confirmation."""


LIVE = frozenset(
    {
        "preview.fps",
        "preview.width",
        "preview.quality",
        "preview.during_recording",
        "datasets.write_root",
        "datasets.read_roots",
        "loop.record_hz",
    }
)

EDITABLE = {
    *LIVE,
    "record.streaming_encode",
}


def revision(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return "missing"


def text_revision(text: str) -> str:
    """The revision of a file that ``atomic_write_text`` made of this text."""
    return hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest()


def check_revision(path: Path, expected: str):
    if not isinstance(expected, str) or not expected:
        raise ValueError("Missing revision.")
    if revision(path) != expected:
        raise Conflict("The file changed. Reload settings.")


def write_device(path, old, new, *, now=None, expected=None, before_write=None, after_write=None):
    """Validate, back up and reload a device for setup or the settings page.

    ``after_write`` is given the text of the new file: the file itself may be edited by then."""
    changed = _changed_keys(old, new)
    if not changed:
        return None, []
    try:
        DeviceConfig.model_validate(new)
    except Exception as exc:
        raise ValueError(f"the updated file would not be valid: {exc}") from exc
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    suffix = 0
    while os.path.lexists(backup):
        suffix += 1
        backup = path.with_name(f"{path.name}.bak-{stamp}-{suffix}")
    if before_write:
        before_write()
    if expected is not None:
        check_revision(path, expected)
    shutil.copy2(path, backup)
    if expected is not None:
        check_revision(backup, expected)
        check_revision(path, expected)
    header = (
        f"# Updated by `armlab setup` ({stamp}): ports, calibration ids and cameras.\n"
        f"# The previous version, with its comments, is {backup.name}.\n"
    )
    if expected is not None:
        header = f"# Updated by arm-lab settings. Previous version: {backup.name}.\n"
    text = header + yaml.safe_dump(new, sort_keys=False, allow_unicode=True)
    try:  # before it is written: afterwards somebody else may have edited the file
        config.parse_device(text, path)
    except Exception as exc:
        raise ValueError(f"the updated file would not load: {exc}") from exc
    oscompat.atomic_write_text(path, text)
    if after_write:
        after_write(text)
    return backup, changed


def _changed_keys(old, new, prefix: str = "") -> list[str]:
    """Dotted keys whose value differs (``robot.port``, ``cameras.front.fps``)."""
    if isinstance(old, dict) and isinstance(new, dict):
        out: list[str] = []
        for key in list(old) + [k for k in new if k not in old]:
            out += _changed_keys(old.get(key), new.get(key), f"{prefix}{key}.")
        return out
    return [] if old == new else [prefix.rstrip(".")]


def _folder(value, roots, *, writable=False):
    from armlab.dataset_import import permitted

    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Invalid folder.")
    try:
        folder = Path(value).expanduser()
        permitted(folder, roots)
    except (RuntimeError, PermissionError):
        raise ValueError("Choose a folder in the permitted roots.") from None
    if (
        not folder.is_absolute()
        or not folder.is_dir()
        or not os.access(folder, os.W_OK if writable else os.R_OK)
    ):
        raise ValueError("Choose an accessible folder.")


def save_device(
    path: Path, changes: dict[str, Any], revision: str, *, before_write=None, after_write=None
) -> tuple[Path | None, list[str]]:
    if not isinstance(changes, dict) or changes.keys() - EDITABLE:
        raise ValueError("Unknown setting.")
    check_revision(path, revision)
    try:
        old = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        raise ValueError("Check the device file.") from None
    device = DeviceConfig.model_validate(old)
    roots = []
    if changes.keys() & {"datasets.write_root", "datasets.read_roots"}:
        from armlab.dataset_import import allowed_roots

        roots = allowed_roots(device)
    new = old.copy()
    for key, value in changes.items():
        section, field = key.split(".")
        if key == "datasets.write_root":
            _folder(value, roots, writable=True)
        elif key == "datasets.read_roots":
            if not isinstance(value, list):
                raise ValueError("Expected folders.")
            for folder in value:
                _folder(folder, roots)
        elif key == "preview.fps":
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("Invalid preview rate.")
        elif key == "preview.during_recording":
            if value not in ("low", "normal", "off"):
                raise ValueError("Invalid preview mode.")
        elif key == "record.streaming_encode":
            if not isinstance(value, bool):
                raise ValueError("Expected a boolean.")
        elif type(value) is not int or value <= 0 or (key == "preview.quality" and value > 100):
            raise ValueError("Invalid integer setting.")
        if getattr(getattr(device, section), field) != value:
            new[section] = {**new.get(section, {}), field: value}
    if "datasets.write_root" in changes and "datasets.read_roots" not in changes:
        previous = str(Path(device.datasets.write_root).expanduser())
        if (
            previous != str(Path(changes["datasets.write_root"]).expanduser())
            and previous not in device.datasets.read_roots
        ):
            new["datasets"] = {
                **new["datasets"],
                "read_roots": [*device.datasets.read_roots, previous],
            }
    updated = DeviceConfig.model_validate(new)
    changed = [key for key in sorted(EDITABLE) if _value(device, key) != _value(updated, key)]
    backup, _ = write_device(
        path, old, new, expected=revision, before_write=before_write, after_write=after_write
    )
    return backup, changed


def _value(device, key):
    section, field = key.split(".")
    return getattr(getattr(device, section), field)


def refusal(entry: paths.DeviceEntry | None):
    if entry is None or entry.builtin:
        return "The built-in demo cannot be edited."
    if entry.path.is_symlink() or entry.path.resolve().parent != paths.devices_dir().resolve():
        return "Only files in the devices folder can be edited."
    if not entry.path.is_file():
        return "The device file is missing."
    return None


def restore_backup(path: Path, backup: Path):
    shutil.copy2(backup, path)


def save_limit(max_job_usd: Decimal, revision: str, *, confirm_increase=False) -> None:
    from armlab import training

    path = training.limits_file()
    check_revision(path, revision)
    amount = training.Limits(max_job_usd=max_job_usd).max_job_usd
    current = training.load_limits().max_job_usd
    if amount > current and confirm_increase is not True:
        raise Conflict("Confirm the higher training limit.")
    check_revision(path, revision)
    oscompat.atomic_write_text(path, yaml.safe_dump({"max_job_usd": str(amount)}))


def _training():
    from armlab import training

    try:
        version = revision(training.limits_file())
        amount = training.load_limits().max_job_usd
        return {"revision": version, "max_job_usd": str(amount), "error": None}
    except (ValueError, OSError, yaml.YAMLError):
        return {"revision": None, "max_job_usd": None, "error": "Check training.yaml."}


_TRASH = re.compile(r"([a-z0-9][a-z0-9_-]{0,63})-([0-9]{8}-[0-9]{6})(?:-[0-9]+)?")


def trash_entry(root: Path, entry: str):
    from armlab.recording import TRASH_DIR

    match = _TRASH.fullmatch(entry) if isinstance(entry, str) else None
    if not match:
        raise ValueError("Invalid trash entry.")
    folder = root / TRASH_DIR
    source = folder / entry
    if (
        folder.is_symlink()
        or source.is_symlink()
        or source.resolve() != root.resolve() / TRASH_DIR / entry
    ):
        raise ValueError("Linked trash entry.")
    if not source.is_dir():
        raise FileNotFoundError
    stamp = datetime.datetime.strptime(match[2], "%Y%m%d-%H%M%S")
    return source, match[1], stamp.isoformat()


def folder_token(root: Path, trash: int | None = None) -> str:
    """Which folder this is, not only its path: a link can lead elsewhere later, and another disk
    can be mounted in the same place. Opaque; "" for a folder that is not there.
    ``trash``: the opened trash folder to look at, in place of the one at the path."""
    from armlab import recording

    try:
        parts = [root.stat()]
        with contextlib.suppress(FileNotFoundError):
            parts.append((root / recording.TRASH_DIR).lstat() if trash is None else os.fstat(trash))
    except OSError:
        return ""
    known = [str(root), *(f"{one.st_dev}:{one.st_ino}" for one in parts)]
    return hashlib.sha256("\0".join(known).encode()).hexdigest()


def _trash(root):
    from armlab import recording

    rows = []
    folder = root / recording.TRASH_DIR
    if folder.is_symlink() or folder.resolve() != root.resolve() / recording.TRASH_DIR:
        return []
    for entry in recording.trashed(root):
        try:
            source, name, date = trash_entry(root, entry)
            size = sum(
                p.stat().st_size for p in source.rglob("*") if not p.is_symlink() and p.is_file()
            )
            rows.append({"entry": entry, "name": name, "deleted_at": date, "bytes": size})
        except (ValueError, OSError):
            continue
    return rows


def read(
    entry: paths.DeviceEntry,
    device: DeviceConfig,
    safety: SafetyConfig,
    *,
    running: DeviceConfig | None = None,
) -> dict:
    """``device``: the values to show. ``running``: the device in use, when the file differs from
    it. Free space and trash are those of the folder in use, where restore and empty work."""
    from armlab import recording, targets

    reason = refusal(entry)
    root = Path((running or device).datasets.write_root).expanduser().resolve()
    try:
        destinations = [{"name": name, "ssh": t.ssh} for name, t in targets.load_targets().items()]
    except (ValueError, OSError):
        destinations = []
    return {
        "device": {
            "editable": reason is None,
            "reason": reason,
            "path": str(entry.path) if entry else None,
            "revision": revision(entry.path) if not reason else None,
            "changed_on_disk": False,
            "values": {key: _value(device, key) for key in sorted(EDITABLE)},
            "fields": {
                key: {"needs": "live" if key in LIVE else "reconnect", "locked": reason}
                for key in sorted(EDITABLE)
            },
            "teleop_hz": device.loop.teleop_hz,
            "vcodec": device.record.vcodec,
        },
        "storage": {
            "root": folder_token(root),
            "free_bytes": recording.free_bytes(root),
            "trash": _trash(root),
        },
        "training": _training(),
        "targets": destinations,
        "safety": safety.model_dump(),
    }

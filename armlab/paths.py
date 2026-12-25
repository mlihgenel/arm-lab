"""Where arm-lab keeps its files (docs/configuration.md, "Files and folders").

Nothing depends on the current directory. Each location is taken from an environment variable,
then the XDG base directory, then the usual default of the operating system:

- config: ``ARMLAB_CONFIG_DIR`` → ``$XDG_CONFIG_HOME/armlab`` → ``~/.config/armlab``
  (Windows: ``%APPDATA%\\armlab``) for ``config.yaml``, ``safety.yaml``, ``remotes.yaml``,
  ``devices/<name>.yaml`` and rest poses
- data: ``ARMLAB_DATA_DIR`` → ``$XDG_DATA_HOME/armlab`` → ``~/.local/share/armlab``
  (Windows: ``%LOCALAPPDATA%\\armlab``) for ``datasets/`` and ``scenes/``
- state: ``ARMLAB_STATE_DIR`` → ``$XDG_STATE_HOME/armlab`` → ``~/.local/state/armlab``
  (Windows: ``%LOCALAPPDATA%\\armlab``) for ``logs/`` and the pid file of a background agent

macOS uses the same folders as Linux, as most command line tools do. On Windows, datasets and
logs go to the local (not roaming) profile: they can be large and belong to this computer.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

APP = "armlab"
BUILTIN_DEVICES = Path(__file__).resolve().parent / "devices"


def _dir(env: str, xdg: str, fallback: str, windows: str) -> Path:
    if os.environ.get(env):
        return Path(os.environ[env]).expanduser()
    if os.environ.get(xdg):
        return Path(os.environ[xdg]).expanduser() / APP
    if sys.platform == "win32" and os.environ.get(windows):
        return Path(os.environ[windows]) / APP
    return Path.home() / fallback / APP


def config_dir() -> Path:
    return _dir("ARMLAB_CONFIG_DIR", "XDG_CONFIG_HOME", ".config", "APPDATA")


def data_dir() -> Path:
    return _dir("ARMLAB_DATA_DIR", "XDG_DATA_HOME", ".local/share", "LOCALAPPDATA")


def state_dir() -> Path:
    return _dir("ARMLAB_STATE_DIR", "XDG_STATE_HOME", ".local/state", "LOCALAPPDATA")


def devices_dir() -> Path:
    return config_dir() / "devices"


def default_datasets_dir() -> Path:
    return data_dir() / "datasets"


def scenes_dir() -> Path:
    """The simulated scenes that the user made."""
    return data_dir() / "scenes"


def default_log_dir() -> Path:
    return state_dir() / "logs"


def user_safety_file() -> Path | None:
    """``<config>/safety.yaml`` if it exists (it overrides the built-in defaults)."""
    path = config_dir() / "safety.yaml"
    return path if path.is_file() else None


@dataclass(frozen=True)
class DeviceEntry:
    name: str
    path: Path
    builtin: bool


class DeviceNotFound(LookupError):
    pass


class NoDeviceConfigured(DeviceNotFound):
    """The valid configuration has no selected or user device yet."""


def list_devices() -> list[DeviceEntry]:
    """User devices first; a built-in device of the same name is hidden by the user's."""
    entries: dict[str, DeviceEntry] = {}
    for folder, builtin in ((devices_dir(), False), (BUILTIN_DEVICES, True)):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            if path.name.endswith(".rest.yaml"):
                continue
            entries.setdefault(path.stem, DeviceEntry(path.stem, path, builtin))
    return list(entries.values())


def default_device_name_or_none() -> str | None:
    """``default_device`` of config.yaml, or None when it is unset or cannot be read."""
    try:
        return _default_device_name()
    except DeviceNotFound:
        return None


def _default_device_name() -> str | None:
    path = config_dir() / "config.yaml"
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeError, OSError) as exc:
        raise DeviceNotFound(f"{path} cannot be read ({exc}); fix or remove it") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise DeviceNotFound(f"{path} must hold a mapping such as `default_device: so101`")
    name = data.get("default_device")
    return str(name) if name else None


def resolve_device(spec: str | Path | None) -> DeviceEntry:
    """A device file from a path, a name, or (``None``) the configured default.

    Without ``spec``: ``default_device`` in ``<config>/config.yaml``, else the only user device.
    """
    if spec is not None:
        text = str(spec)
        path = Path(text).expanduser()
        if text.endswith((".yaml", ".yml")) or os.sep in text or "/" in text:
            if not path.is_file():
                raise DeviceNotFound(f"device file not found: {path}")
            return DeviceEntry(path.stem, path.resolve(), False)
        for entry in list_devices():
            if entry.name == text:
                return entry
        raise DeviceNotFound(_not_found(f"no device named {text!r}"))
    name = _default_device_name()
    if name:
        return resolve_device(name)
    user = [e for e in list_devices() if not e.builtin]
    if len(user) == 1:
        return user[0]
    if not user:
        raise NoDeviceConfigured(_not_found("no device configured"))
    raise DeviceNotFound(_not_found("several devices and no default_device"))


def practice_device() -> DeviceEntry:
    """The simulated arm, or without the simulator the pretend ones: what a computer without a
    device shows, so that nobody has to set up arms before looking around."""
    from armlab.config import sim_available

    name = "sim" if sim_available() else "mock"
    return DeviceEntry(name, BUILTIN_DEVICES / f"{name}.yaml", True)


def needs_setup() -> bool:
    """Whether this computer has no device file of its own yet."""
    return all(entry.builtin for entry in list_devices())


def resolve_start_device(spec: str | Path | None) -> DeviceEntry:
    """The device to run. A valid, empty configuration gives :func:`practice_device`."""
    try:
        return resolve_device(spec)
    except NoDeviceConfigured:
        if spec is not None:
            raise
        return practice_device()


def _not_found(why: str) -> str:
    names = ", ".join(e.name for e in list_devices()) or "none"
    return (
        f"{why}. Available: {names}. Create one with `armlab setup`, pass --device "
        f"<name|path>, or set default_device in {config_dir() / 'config.yaml'}."
    )


def rest_pose_file(device: DeviceEntry, *, sim: bool = False) -> Path:
    """Saved rest pose: next to the user's device file; built-in devices keep it in config."""
    name = f"{device.name}-sim" if sim else device.name
    return _beside(device, sim) / f"{name}.rest.yaml"


def sim_settings_file(device: DeviceEntry) -> Path:
    """Settings of the simulated arm, beside the rest pose. Not in the device file: versions
    without the simulator refuse a device file with a field they do not know."""
    return _beside(device, True) / f"{device.name}-sim.json"


def _beside(device: DeviceEntry, sim: bool) -> Path:
    builtin = device.builtin or (sim and device.path.parent.resolve() == BUILTIN_DEVICES.resolve())
    return devices_dir() if builtin else device.path.parent

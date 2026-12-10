"""Device resolution and file locations (armlab/paths.py)."""

from __future__ import annotations

import pytest

from armlab import paths


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.delenv(f"ARMLAB_{name}_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # Path.home() on Windows
    return tmp_path


def test_env_then_xdg_then_home(home, monkeypatch):
    monkeypatch.setattr(paths.sys, "platform", "linux")
    assert paths.config_dir() == home / "xdg-config" / "armlab"
    assert paths.data_dir() == home / "home" / ".local/share/armlab"
    assert paths.state_dir() == home / "home" / ".local/state/armlab"
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(home / "elsewhere"))
    assert paths.default_datasets_dir() == home / "elsewhere" / "datasets"


def test_windows_uses_appdata(home, monkeypatch):
    monkeypatch.setattr(paths.sys, "platform", "win32")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("APPDATA", str(home / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "Local"))
    assert paths.config_dir() == home / "Roaming" / "armlab"
    assert paths.default_datasets_dir() == home / "Local" / "armlab" / "datasets"
    assert paths.default_log_dir() == home / "Local" / "armlab" / "logs"
    monkeypatch.delenv("LOCALAPPDATA")  # unusual, but never a crash
    assert paths.data_dir() == home / "home" / ".local/share/armlab"


def _device(name: str) -> None:
    folder = paths.devices_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.yaml").write_text("name: x\n")


def test_builtin_mock_always_available(home):
    entry = paths.resolve_device("mock")
    assert entry.builtin and entry.path.parent == paths.BUILTIN_DEVICES
    # its rest pose goes to the user's config, never into the installed package
    assert paths.rest_pose_file(entry) == paths.devices_dir() / "mock.rest.yaml"


def test_default_device_resolution(home):
    with pytest.raises(paths.DeviceNotFound, match="armlab setup"):
        paths.resolve_device(None)
    _device("arm1")
    assert paths.resolve_device(None).name == "arm1"  # the only user device
    _device("arm2")
    with pytest.raises(paths.DeviceNotFound, match="several devices"):
        paths.resolve_device(None)
    (paths.config_dir() / "config.yaml").write_text("default_device: arm2\n")
    entry = paths.resolve_device(None)
    assert entry.name == "arm2" and not entry.builtin
    assert paths.rest_pose_file(entry) == paths.devices_dir() / "arm2.rest.yaml"


def test_user_device_shadows_builtin_and_paths_work(home, tmp_path):
    _device("mock")
    assert not paths.resolve_device("mock").builtin
    other = tmp_path / "custom.yaml"
    other.write_text("name: custom\n")
    assert paths.resolve_device(str(other)).path == other.resolve()
    with pytest.raises(paths.DeviceNotFound, match="not found"):
        paths.resolve_device(str(tmp_path / "missing.yaml"))
    with pytest.raises(paths.DeviceNotFound, match="Available: .*mock"):
        paths.resolve_device("nope")

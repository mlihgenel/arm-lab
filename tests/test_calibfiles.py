"""Finding LeRobot calibration files wherever LeRobot (any version) or a device file put them."""

from __future__ import annotations

import pytest

from armlab import calibfiles, paths
from armlab.calibfiles import CopyConflict, bring_to, current_path, find, lerobot_root


@pytest.mark.parametrize(
    "env, expected",
    [
        ({"HF_LEROBOT_CALIBRATION": "/c"}, "/c"),
        ({"HF_LEROBOT_CALIBRATION": "/c", "HF_LEROBOT_HOME": "/h"}, "/c"),
        ({"HF_LEROBOT_HOME": "/h", "HF_HOME": "/hf"}, "/h/calibration"),
        ({"HF_HOME": "/hf", "XDG_CACHE_HOME": "/x"}, "/hf/lerobot/calibration"),
        ({"XDG_CACHE_HOME": "/x"}, "/x/huggingface/lerobot/calibration"),
        ({}, "~/.cache/huggingface/lerobot/calibration"),
        ({"HF_LEROBOT_CALIBRATION": ""}, "~/.cache/huggingface/lerobot/calibration"),
    ],
)
def test_the_root_follows_lerobots_own_rules(env, expected):
    from pathlib import Path

    assert lerobot_root(env) == Path(expected).expanduser()


def put(root, role, calib_id, legacy=False, body='{"a": 1}'):
    kind, sub = (calibfiles.LEGACY if legacy else calibfiles.CURRENT)[role]
    path = root / kind / sub / f"{calib_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return path


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("HF_LEROBOT_HOME", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "lerobot"))
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    return tmp_path


def test_old_and_new_folders_device_folders_and_added_ones_are_all_found(home):
    put(home / "lerobot", "leader", "new_one")
    put(home / "lerobot", "leader", "from_0_3", legacy=True)
    own = home / "own"
    put(own, "leader", "device_one")
    paths.devices_dir().mkdir(parents=True)
    (paths.devices_dir() / "arm.yaml").write_text(f"calibration_dir: {own}\n")
    put(home / "usb", "leader", "added_one")
    found = {f.id: f for f in find("leader", [home / "usb"])}
    assert set(found) == {"new_one", "from_0_3", "device_one", "added_one"}
    assert found["from_0_3"].legacy and not found["new_one"].legacy
    assert found["device_one"].source == "device arm"
    assert found["added_one"].source == "added"
    assert find("follower") == []


def test_a_root_listed_twice_is_read_once(home):
    put(home / "lerobot", "follower", "f")
    paths.devices_dir().mkdir(parents=True)
    (paths.devices_dir() / "a.yaml").write_text(f"calibration_dir: {home / 'lerobot'}\n")
    assert [f.id for f in find("follower", [home / "lerobot"])] == ["f"]


def test_a_broken_device_file_does_not_stop_the_search(home):
    put(home / "lerobot", "follower", "f")
    paths.devices_dir().mkdir(parents=True)
    (paths.devices_dir() / "broken.yaml").write_text(": [")
    assert [f.id for f in find("follower")] == ["f"]


def test_bring_to_copies_an_old_file_and_keeps_the_original(home):
    old = put(home / "lerobot", "leader", "my_leader", legacy=True)
    copied = bring_to(old, home / "lerobot", "leader", "my_leader")
    assert copied == current_path(home / "lerobot", "leader", "my_leader")
    assert copied.read_text() == old.read_text() and old.is_file()
    # once there, nothing more happens
    assert bring_to(old, home / "lerobot", "leader", "my_leader") is None
    assert bring_to(copied, home / "lerobot", "leader", "my_leader") is None


def test_bring_to_never_replaces_another_file_of_the_same_name(home):
    old = put(home / "lerobot", "leader", "my_leader", legacy=True, body='{"old": 1}')
    there = put(home / "lerobot", "leader", "my_leader", body='{"other": 2}')
    with pytest.raises(CopyConflict, match="not replaced"):
        bring_to(old, home / "lerobot", "leader", "my_leader")
    assert there.read_text() == '{"other": 2}'

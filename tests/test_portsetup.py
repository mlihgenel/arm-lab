"""Port selection using synthetic USB observations only."""

from __future__ import annotations

import argparse
from types import SimpleNamespace

import pytest

from armlab import paths, portsetup, serialports
from armlab.cli import setup
from armlab.serialports import SerialPort


def port(path, serial=None):
    return SerialPort(path, serial, "")


@pytest.mark.parametrize(
    ("platform", "follower", "leader"),
    [
        ("win32", "COM4", "com4"),
        ("win32", "COM4", r"\\.\COM4"),
        ("darwin", "/dev/cu.arm", "/dev/tty.arm"),
        ("linux", "/dev/serial/by-id/usb-arm", "/dev/serial/by-path/pci-arm"),
    ],
)
def test_setup_refuses_aliases_for_one_port(
    tmp_path, monkeypatch, capsys, platform, follower, leader
):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serialports, "sys", SimpleNamespace(platform=platform))
    if platform == "linux":
        realpath = serialports.os.path.realpath
        monkeypatch.setattr(
            serialports.os.path,
            "realpath",
            lambda path, *a, **kw: (
                leader if path in (follower, leader) else realpath(path, *a, **kw)
            ),
        )
    monkeypatch.setattr(serialports, "list_ports", lambda: [port(follower, "A")])
    args = argparse.Namespace(
        name="bench", follower_port=follower, leader_port=leader, force=True, yes=True,
        camera="none", calibration_dir=str(tmp_path / "calib"), follower_id="f", leader_id="l",
    )  # fmt: skip
    file = paths.devices_dir() / "bench.yaml"
    file.parent.mkdir()
    file.write_text("original", encoding="utf-8")
    assert setup.run(args) == 1
    assert file.read_text(encoding="utf-8") == "original"
    assert "same serial port" in capsys.readouterr().err


def test_candidates_sort_and_merge_aliases_without_trusting_conflicting_serials():
    observed = [port("COM9", "B"), port("com4", "other"), port("COM4", "A")]
    assert portsetup.candidate_ports(observed, key=str.upper) == (port("COM4"), port("COM9", "B"))


def test_unplug_delta_ignores_reordering_and_unique_usb_renumbering():
    follower = port("COM4", "F")
    leader = port("COM5", "L")
    assert portsetup.unplug_delta([follower, leader], [leader, follower]) == (
        portsetup.PortDelta((), ())
    )
    assert portsetup.unplug_delta([follower, leader], [port("COM9", "L")]) == (
        portsetup.PortDelta((follower,), ())
    )


def test_unplug_delta_cannot_match_cloned_serials_across_names():
    follower, leader = port("COM4", "clone"), port("COM5", "clone")
    renamed = port("COM9", "clone")
    assert portsetup.unplug_delta([follower, leader], [follower, renamed]) == (
        portsetup.PortDelta((leader,), (renamed,))
    )


def test_unplug_delta_detects_a_different_adapter_at_the_same_port():
    original, replacement = port("COM4", "A"), port("COM4", "B")
    assert portsetup.unplug_delta([original], [replacement]) == (
        portsetup.PortDelta((original,), (replacement,))
    )


@pytest.mark.parametrize(
    ("expected", "observed", "status", "device"),
    [
        (port("COM4", "F"), [port("com4", "F")], "match", "com4"),
        (port("COM4", "F"), [port("COM4", "L"), port("COM7", "F")], "moved", "COM7"),
        (port("COM4", "F"), [port("COM4", "L")], "mismatch", "COM4"),
        (port("COM4", "F"), [port("COM4")], "mismatch", "COM4"),
        (port("COM4"), [port("COM4")], "unverified", "COM4"),
        (port("COM4", "F"), [port("COM7", "F"), port("COM8", "F")], "ambiguous", None),
        (port("COM4"), [port("COM7", "F")], "missing", None),
    ],
)
def test_identity_check_never_assigns_an_unverified_role(expected, observed, status, device):
    match = portsetup.compare_identity(expected, observed, key=str.upper)
    assert match.status == status
    assert (match.port.device if match.port else None) == device


def test_role_validation_does_not_save_serials_shared_by_distinct_ports():
    observed = [port("COM4", "clone"), port("COM5", "clone"), port("COM8", "unique")]
    assert portsetup.validate_roles("COM4", "COM5", observed) == (None, None)
    assert portsetup.validate_roles("COM4", "COM8", observed) == (None, "unique")


def test_interactive_setup_checks_serials_when_the_ports_move(monkeypatch):
    scans = iter(
        [
            [port("COM4", "F"), port("COM5", "L")],
            [port("COM5", "L")],
            [port("COM4", "L"), port("COM7", "F")],
        ]
    )
    monkeypatch.setattr(serialports, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(serialports, "list_ports", lambda: next(scans))
    prompts = []
    found = setup._identify_arm_ports(lambda prompt: prompts.append(prompt) or "")
    assert tuple(port.device for port in found) == ("COM7", "COM4")
    assert len(prompts) == 2 and "FOLLOWER" in prompts[0]


def test_interactive_setup_does_not_take_a_new_device_as_the_leader(monkeypatch):
    scans = iter(
        [
            [port("COM4", "F"), port("COM5", "L")],
            [port("COM5", "L")],
            [port("COM4", "F"), port("COM5", "unknown")],
        ]
    )
    monkeypatch.setattr(serialports, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(serialports, "list_ports", lambda: next(scans))
    with pytest.raises(setup.SetupError, match="leader USB adapter could not be verified"):
        setup._identify_arm_ports(lambda _: "")


def test_interactive_setup_rechecks_that_the_leader_came_back(monkeypatch):
    ports = (port("COM4", "F"), port("COM5", "L"), port("COM6", "X"))
    scans = iter([ports, ports[1:], ports, (ports[0], ports[2]), (ports[0], ports[2])])
    monkeypatch.setattr(serialports, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(serialports, "list_ports", lambda: next(scans))
    with pytest.raises(setup.SetupError, match="the leader port did not come back"):
        setup._identify_arm_ports(lambda _: "")


def test_noninteractive_setup_refuses_an_identity_swap_before_writing(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serialports, "sys", SimpleNamespace(platform="win32"))
    scans = iter([[port("COM4", "F"), port("COM5", "L")], [port("COM4", "L"), port("COM5", "F")]])
    monkeypatch.setattr(serialports, "list_ports", lambda: next(scans))
    args = argparse.Namespace(
        name="bench", follower_port="COM4", leader_port="COM5", force=False, yes=True,
        camera="none", calibration_dir=str(tmp_path / "calib"), follower_id="f", leader_id="l",
    )  # fmt: skip
    assert setup.run(args) == 1
    assert not (paths.devices_dir() / "bench.yaml").exists()
    assert "follower serial port changed" in capsys.readouterr().err

"""Finding the calibration file of an arm by reading its motors (no hardware here)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from armlab import calibcheck
from armlab.calibcheck import CalibCheckError, compare

JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
MOTORS = {
    j: {"homing_offset": i, "range_min": 900 + i, "range_max": 3100 + i}
    for i, j in enumerate(JOINTS)
}


def write(folder, role, name, values):
    kind, sub = calibcheck.FOLDERS[role]
    path = folder / kind / sub / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {j: {"id": i + 1, "drive_mode": 0, **v} for i, (j, v) in enumerate(values.items())}
    path.write_text(json.dumps(body))
    return path


def test_the_file_with_the_motors_values_is_the_match_whatever_its_name_or_age(tmp_path):
    old = {j: {**v, "homing_offset": v["homing_offset"] + 7} for j, v in MOTORS.items()}
    write(tmp_path, "leader", "leader", old)  # alphabetically first, but stale
    write(tmp_path, "leader", "my_leader", MOTORS)
    out = compare(MOTORS, tmp_path, "leader")
    assert [(e["id"], e["match"], e["differs"]) for e in out] == [
        ("my_leader", True, 0),
        ("leader", False, 6),
    ]


def test_broken_and_foreign_files_are_listed_but_never_match(tmp_path):
    kind, sub = calibcheck.FOLDERS["follower"]
    (tmp_path / kind / sub).mkdir(parents=True)
    (tmp_path / kind / sub / "broken.json").write_text("{not json")
    write(tmp_path, "follower", "four_joints", dict(list(MOTORS.items())[:4]))
    bad_type = {j: {**v, "range_min": "900"} for j, v in MOTORS.items()}
    write(tmp_path, "follower", "strings", bad_type)
    out = {e["id"]: e for e in compare(MOTORS, tmp_path, "follower")}
    assert not any(e["match"] for e in out.values())
    assert out["broken"]["error"] and out["strings"]["error"]
    assert "joints differ" in out["four_joints"]["error"]


def test_no_folder_is_no_files(tmp_path):
    assert compare(MOTORS, tmp_path, "follower") == []


class FakeBus:
    def __init__(self, calls, fail=None):
        self.calls, self.fail = calls, fail

    def connect(self):
        self.calls.append("connect")
        if self.fail:
            raise self.fail

    def read_calibration(self):
        self.calls.append("read_calibration")
        return {j: SimpleNamespace(**v, drive_mode=0, id=1) for j, v in MOTORS.items()}

    def __getattr__(self, name):  # any other call (a write, torque, configure) is a failure
        raise AssertionError(f"calibration check called bus.{name}")


def fake_arm(monkeypatch, calls, fail=None):
    from armlab.hw import lerobot_backend, lerobot_compat

    class Arm:
        def __init__(self, role, cfg, root):
            calls.append(("arm", role, cfg.id, cfg.port))
            self.bus = FakeBus(calls, fail)

    monkeypatch.setattr(lerobot_backend, "LeRobotArm", Arm)
    monkeypatch.setattr(lerobot_compat, "force_close", lambda bus: calls.append("force_close"))
    monkeypatch.setattr("armlab.serialports.serial_mismatch", lambda port, serial: None)


def test_reading_only_connects_reads_and_closes_without_writing(monkeypatch):
    calls = []
    fake_arm(monkeypatch, calls)
    out = calibcheck.read_in_process("leader", "/dev/serial/by-id/x", "SER")
    assert out == MOTORS
    assert calls[1:] == ["connect", "read_calibration", "force_close"]
    assert calls[0][2] == calibcheck.PROBE_ID  # never an id that has a real file


def test_a_silent_arm_is_reported_and_its_port_still_closed(monkeypatch):
    calls = []
    fake_arm(monkeypatch, calls, fail=ConnectionError("no status packet"))
    with pytest.raises(CalibCheckError, match="did not answer"):
        calibcheck.read_in_process("follower", "/dev/serial/by-id/x", "SER")
    assert calls[-1] == "force_close"


def test_a_swapped_cable_is_refused_before_the_port_is_opened(monkeypatch):
    calls = []
    fake_arm(monkeypatch, calls)
    monkeypatch.setattr("armlab.serialports.serial_mismatch", lambda port, serial: "other adapter")
    with pytest.raises(CalibCheckError, match="other adapter"):
        calibcheck.read_in_process("follower", "/dev/serial/by-id/x", "SER")
    assert calls == []


def test_the_child_answers_one_json_line(monkeypatch, capsys):
    monkeypatch.setattr(calibcheck, "read_in_process", lambda *a: MOTORS)
    assert calibcheck._main([json.dumps({"role": "leader", "port": "p"})]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"motors": MOTORS}
    assert calibcheck._main(["not json"]) == 0
    assert "error" in json.loads(capsys.readouterr().out.splitlines()[-1])


def test_the_parent_reports_a_hung_or_crashed_child(monkeypatch):
    import subprocess

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(CalibCheckError, match="did not answer"):
        calibcheck.read("leader", "p", None, 5)
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "Killed")
    )
    with pytest.raises(CalibCheckError, match="Killed"):
        calibcheck.read("leader", "p", None, 5)

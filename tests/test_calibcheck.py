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


def _cal_for_spans(spans_deg: dict[str, float]) -> dict[str, dict[str, int]]:
    from armlab.hw.base import TICKS_PER_TURN

    out = {}
    for i, (joint, deg) in enumerate(spans_deg.items()):
        ticks = round(deg * (TICKS_PER_TURN - 1) / 360.0)
        out[joint] = {
            "homing_offset": i,
            "range_min": 2048 - ticks // 2,
            "range_max": 2048 + (ticks - ticks // 2),
        }
    return out


def test_span_differences_thresholds_and_narrower_arm():
    # Just below body threshold (227 ticks = 19.956 deg) and gripper threshold (34%)
    f_ok = {
        "shoulder_pan": {"homing_offset": 0, "range_min": 1000, "range_max": 3000},
        "gripper": {"homing_offset": 0, "range_min": 1000, "range_max": 1660},
        "wrist_roll": {"homing_offset": 0, "range_min": 0, "range_max": 500},
    }
    l_ok = {
        "shoulder_pan": {"homing_offset": 0, "range_min": 1000, "range_max": 3227},
        "gripper": {"homing_offset": 0, "range_min": 1000, "range_max": 2000},
        "wrist_roll": {"homing_offset": 0, "range_min": 0, "range_max": 4095},
    }
    assert calibcheck.span_differences(f_ok, l_ok) == []

    # At/above thresholds: body >= 20 deg (228 ticks), gripper >= 35% (650 vs 1000)
    f_warn = {
        "shoulder_pan": {"homing_offset": 0, "range_min": 1000, "range_max": 3000},
        "elbow_flex": {"homing_offset": 0, "range_min": 1000, "range_max": 3200},
        "gripper": {"homing_offset": 0, "range_min": 1000, "range_max": 2000},
        "wrist_roll": {"homing_offset": 0, "range_min": 0, "range_max": 100},
    }
    l_warn = {
        "shoulder_pan": {"homing_offset": 0, "range_min": 1000, "range_max": 3228},
        "elbow_flex": {"homing_offset": 0, "range_min": 1000, "range_max": 2365},
        "gripper": {"homing_offset": 0, "range_min": 1000, "range_max": 1650},
        "wrist_roll": {"homing_offset": 0, "range_min": 0, "range_max": 4095},
    }
    diffs = calibcheck.span_differences(f_warn, l_warn)
    assert [d.joint for d in diffs] == ["shoulder_pan", "elbow_flex", "gripper"]
    assert diffs[0].narrower == "follower"
    assert "apart" in diffs[0].message
    assert "Calibrate the follower again" in diffs[0].message
    assert diffs[1].narrower == "leader"
    assert diffs[1].offset_deg == pytest.approx((2200 - 1365) * 360.0 / 4095 / 2.0)
    assert "Calibrate the leader again" in diffs[1].message
    assert diffs[2].narrower == "leader"
    assert diffs[2].offset_deg is None
    assert "apart" not in diffs[2].message
    assert "Calibrate the leader again" in diffs[2].message


def test_span_differences_skips_missing_joints_and_passes_reference_values():
    f_cal = _cal_for_spans(
        {
            "shoulder_pan": 169.6,
            "shoulder_lift": 206.5,
            "elbow_flex": 194.1,
            "wrist_flex": 201.1,
            "wrist_roll": 360.0,
            "gripper": 130.2,
        }
    )
    l_cal = _cal_for_spans(
        {
            "shoulder_pan": 161.9,
            "shoulder_lift": 207.9,
            "elbow_flex": 193.4,
            "wrist_flex": 201.6,
            "wrist_roll": 360.0,
            "gripper": 108.3,
        }
    )
    assert calibcheck.span_differences(f_cal, l_cal) == []
    l_partial = {k: v for k, v in l_cal.items() if k != "elbow_flex"}
    assert calibcheck.span_differences(f_cal, l_partial) == []


def test_doctor_warns_on_calibration_span_without_failing(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from armlab.cli import doctor

    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    calib_dir = tmp_path / "calib"
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(calib_dir))

    dev_dir = tmp_path / "cfg" / "devices"
    dev_dir.mkdir(parents=True)
    (dev_dir / "bench.yaml").write_text(
        "name: bench\n"
        f"calibration_dir: {calib_dir}\n"
        "robot:\n"
        "  type: so101_follower\n"
        "  port: /dev/mock-f\n"
        "  id: f1\n"
        "  expected_voltage: [10.0, 14.0]\n"
        "teleop:\n"
        "  type: so101_leader\n"
        "  port: /dev/mock-l\n"
        "  id: l1\n"
        "  expected_voltage: [4.5, 6.0]\n"
        "datasets:\n  write_root: " + str(tmp_path / "data") + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(doctor.serialports, "list_ports", lambda: [])
    monkeypatch.setattr(doctor.serialports, "present", lambda port, listed: True)
    monkeypatch.setattr(doctor.os, "access", lambda p, mode: True)
    ver = "0.7.1" if sys.version_info >= (3, 12) else "0.4.4"
    monkeypatch.setattr(doctor, "_version", lambda dist: ver)
    monkeypatch.setattr(doctor, "_has_module", lambda mod: True)

    f_vals = _cal_for_spans({"shoulder_pan": 120.0, "elbow_flex": 120.0, "gripper": 120.0})
    l_vals = _cal_for_spans({"shoulder_pan": 125.0, "elbow_flex": 193.0, "gripper": 120.0})
    write(calib_dir, "follower", "f1", f_vals)

    # Only follower calibrated: silent
    rep = doctor.report("bench", redact=True)
    assert not any(c["name"] == "calibration span" for c in rep["checks"])

    # Both calibrated with wide span mismatch: WARN, exit code still 0
    write(calib_dir, "leader", "l1", l_vals)
    rep = doctor.report("bench", redact=True)
    span_checks = [c for c in rep["checks"] if c["name"] == "calibration span"]
    assert len(span_checks) == 1
    assert span_checks[0]["status"] == doctor.WARN
    assert "elbow_flex" in span_checks[0]["detail"]
    assert rep["ok"] is True
    assert doctor.run(SimpleNamespace(device="bench", json=True)) == 0

    # Corrupt leader file: does not crash doctor
    (calib_dir / "teleoperators" / "so_leader" / "l1.json").write_text("{broken", encoding="utf-8")
    rep = doctor.report("bench", redact=True)
    assert not any(c["name"] == "calibration span" for c in rep["checks"])

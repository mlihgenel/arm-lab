"""Unit conversion tests: degrees / 0..100 <-> radians, matching mapping.mjs."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from armlab.sim import units

MAPPING_MJS = Path(__file__).resolve().parents[1] / "armlab/web/static/js/arm3d/mapping.mjs"

LIMITS = {
    "shoulder_pan": (-1.92, 1.92),
    "shoulder_lift": (-1.75, 1.75),
    "elbow_flex": (-1.69, 1.69),
    "wrist_flex": (-1.66, 1.66),
    "wrist_roll": (-2.74, 2.84),
    "gripper": (-0.2, 1.8),
}

TABLE = [
    ("shoulder_pan", 0.0),
    ("shoulder_pan", 90.0),
    ("shoulder_pan", -90.0),
    ("shoulder_lift", 45.0),
    ("elbow_flex", -120.0),
    ("wrist_flex", 30.0),
    ("wrist_roll", -180.0),
    ("wrist_roll", 180.0),
    ("gripper", 0.0),
    ("gripper", 50.0),
    ("gripper", 100.0),
    ("gripper", 150.0),
    ("gripper", -20.0),
]


def test_python_and_js_mapping_match_for_every_joint():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for cross-checking mapping.mjs")

    script = r"""
const assert = require("node:assert/strict");
const rows = JSON.parse(process.argv[2]);
const limits = JSON.parse(process.argv[3]);
import(require("node:url").pathToFileURL(process.argv[1])).then(({ toRadians }) => {
  const out = rows.map(([name, val]) => {
    const [lower, upper] = limits[name];
    return toRadians(name, val, { lower, upper });
  });
  process.stdout.write(JSON.stringify(out));
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(MAPPING_MJS), json.dumps(TABLE), json.dumps(LIMITS)],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    js_values = json.loads(proc.stdout)
    for (joint, val), js_rad in zip(TABLE, js_values, strict=True):
        py_rad = units.to_radians(joint, val, LIMITS[joint])
        assert py_rad == pytest.approx(js_rad, abs=1e-12)


def test_round_trip_and_direction_for_all_joints():
    for joint, lim in LIMITS.items():
        if joint == "gripper":
            for val in (0.0, 25.0, 50.0, 75.0, 100.0):
                rad = units.to_radians(joint, val, lim)
                assert units.from_radians(joint, rad, lim) == pytest.approx(val, abs=1e-9)
            assert units.to_radians(joint, 100.0, lim) > units.to_radians(joint, 0.0, lim)
        else:
            for val in (-90.0, 0.0, 45.0, 90.0):
                rad = units.to_radians(joint, val, lim)
                assert units.from_radians(joint, rad, lim) == pytest.approx(val, abs=1e-9)
            assert units.to_radians(joint, 45.0, lim) > 0.0
            assert units.to_radians(joint, -45.0, lim) < 0.0


def test_non_finite_values_are_rejected():
    with pytest.raises(ValueError):
        units.to_radians("shoulder_pan", math.nan, LIMITS["shoulder_pan"])
    with pytest.raises(ValueError):
        units.to_radians("gripper", math.inf, LIMITS["gripper"])
    with pytest.raises(ValueError):
        units.from_radians("elbow_flex", -math.inf, LIMITS["elbow_flex"])


def test_limits_to_arm_units_shrinks_by_margin():
    out = units.limits_to_arm_units(LIMITS, margin_deg=5.0)
    lo_pan, hi_pan = out["shoulder_pan"]
    assert lo_pan == pytest.approx(math.degrees(LIMITS["shoulder_pan"][0]) + 5.0)
    assert hi_pan == pytest.approx(math.degrees(LIMITS["shoulder_pan"][1]) - 5.0)
    lo_g, hi_g = out["gripper"]
    assert 0.0 < lo_g < 25.0
    assert 75.0 < hi_g < 100.0

"""Unit conversion tests: degrees / 0..100 <-> radians, the same as in the panel."""

from __future__ import annotations

import math

import pytest

from armlab.sim import units

LIMITS = {
    "shoulder_pan": (-1.92, 1.92),
    "shoulder_lift": (-1.75, 1.75),
    "elbow_flex": (-1.69, 1.69),
    "wrist_flex": (-1.66, 1.66),
    "wrist_roll": (-2.74, 2.84),
    "gripper": (-0.2, 1.8),
}


def test_a_joint_turns_as_far_as_in_the_panel():
    """The same values as in web/src/stage/three/mapping.test.ts, so that both draw one pose."""
    jaw = (-0.17, 1.75)
    assert units.to_radians("shoulder_pan", 90.0, jaw) == pytest.approx(math.pi / 2)
    assert units.to_radians("wrist_roll", -180.0, jaw) == pytest.approx(-math.pi)
    for value, angle in ((0.0, jaw[0]), (50.0, sum(jaw) / 2), (100.0, jaw[1]), (130.0, jaw[1])):
        assert units.to_radians("gripper", value, jaw) == pytest.approx(angle)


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

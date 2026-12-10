"""Which LeRobot release and Python combinations arm-lab accepts (armlab/hw/lerobot_compat.py)."""

from __future__ import annotations

import pytest

from armlab.hw import lerobot_compat as compat


@pytest.mark.parametrize(
    ("version", "line"),
    [
        ("0.4.4", "0.4"),
        ("0.4.9", "0.4"),
        ("0.7.0", "0.7"),
        ("0.7.3rc1", "0.7"),
        ("0.4.3", None),  # SO arm modules were renamed in 0.4.3; 0.4.4 is the tested floor
        ("0.5.1", None),
        ("0.6.1", None),
        ("0.8.0", None),
        ("main", None),
        (None, None),
    ],
)
def test_line_for(version, line):
    found = compat.line_for(version)
    assert (found.name if found else None) == line


def test_expected_line_follows_python():
    assert compat.expected_line((3, 10)).name == "0.4"
    assert compat.expected_line((3, 11)).name == "0.4"
    assert compat.expected_line((3, 12)).name == "0.7"
    assert compat.expected_line((3, 13)).name == "0.7"
    assert compat.expected_line((3, 14)) is None


def test_problem_explains_each_case():
    assert compat.problem("0.4.4", (3, 10)) is None
    assert compat.problem("0.4.4", (3, 12)) is None  # an existing 0.4 env on 3.12 still works
    assert compat.problem("0.7.0", (3, 13)) is None
    assert "not installed" in compat.problem(None, (3, 12))
    assert "not supported" in compat.problem("0.6.1", (3, 12))
    assert "needs Python 3.12" in compat.problem("0.7.0", (3, 10))
    assert "does not run on Python 3.14" in compat.problem("0.7.0", (3, 14))

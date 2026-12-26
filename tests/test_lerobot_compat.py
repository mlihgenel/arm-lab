"""Which LeRobot release and Python combinations arm-lab accepts (armlab/hw/lerobot_compat.py)."""

from __future__ import annotations

import pytest

from armlab.hw import lerobot_compat as compat


@pytest.mark.parametrize(
    ("version", "fits"),
    [
        ("0.7.1", True),
        ("0.7.3rc1", True),
        ("0.7.0", False),  # 0.7.1 is the oldest one tested
        ("0.4.4", False),  # arm-lab 0.2 was the last one for it
        ("0.5.1", False),
        ("0.6.1", False),
        ("0.8.0", False),
        ("main", False),
    ],
)
def test_which_releases_fit(version, fits):
    assert compat.fits(version) is fits


def test_problem_explains_each_case():
    assert compat.problem("0.7.1", (3, 12)) is None
    assert compat.problem("0.7.3", (3, 13)) is None
    for old in ("0.4.4", "0.7.0"):
        text = compat.problem(old, (3, 12))
        assert f"LeRobot {old} is not supported" in text and "0.7.1" in text
    assert "not installed" in compat.problem(None, (3, 12))
    assert "not supported" in compat.problem("0.6.1", (3, 12))
    assert "needs Python 3.12" in compat.problem("0.7.1", (3, 10))
    assert "does not run on Python 3.14" in compat.problem("0.7.1", (3, 14))


def test_send_action_works_while_a_camera_is_closed():
    """LeRobot refuses send_action unless every camera is open; the arm must not depend on that."""
    from functools import wraps

    def check_if_not_connected(func):  # LeRobot's decorator, in short
        @wraps(func)
        def wrapper(self, *args):
            raise ConnectionError("not connected")

        return wrapper

    class Robot:
        @check_if_not_connected
        def send_action(self, action):
            return {k: v + 1 for k, v in action.items()}

    assert compat.send_action(Robot(), {"a.pos": 1.0}) == {"a.pos": 2.0}


def test_send_action_bypass_matches_the_installed_lerobot():
    pytest.importorskip("lerobot")
    from lerobot.robots.so_follower import SO101Follower

    assert hasattr(SO101Follower.send_action, "__wrapped__")


def test_episodes_are_saved_without_the_process_pool():
    calls = []

    class Dataset:
        def save_episode(self, **kwargs):
            calls.append(kwargs)

    compat.save_episode(Dataset())
    assert calls == [{"parallel_encoding": False}]

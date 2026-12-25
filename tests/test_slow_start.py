"""The first start in a new environment is slow: say so, and wait long enough."""

from __future__ import annotations

import argparse

import pytest

from armlab import oscompat
from armlab.cli import daemon, remote


class Clock:
    """Time that passes only when somebody sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Process:
    pid = 999_999

    def poll(self) -> None:
        return None


@pytest.fixture
def start_after(tmp_path, monkeypatch, capsys):
    """Start an agent that first answers after so many seconds; None: never."""
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))

    def start(seconds: float | None) -> tuple[int, str]:
        clock = Clock()
        started = []
        monkeypatch.setattr(daemon, "time", clock)
        monkeypatch.setattr(
            oscompat, "detached_popen", lambda *a, **k: started.append(1) or Process()
        )

        def answer(port, timeout=1.0):
            ready = started and seconds is not None and clock.now >= seconds
            return {"type": "status", "state": "DISCONNECTED"} if ready else None

        monkeypatch.setattr(daemon, "status_json", answer)
        code = daemon.start(argparse.Namespace(device="mock", port=18999, safety=None))
        return code, capsys.readouterr().out

    return start


def test_a_quick_start_says_nothing_about_waiting(start_after):
    code, out = start_after(1.0)
    assert code == 0
    assert "Still starting" not in out


def test_a_slow_start_says_once_that_it_is_still_starting(start_after):
    code, out = start_after(60.0)
    assert code == 0
    assert out.count("Still starting") == 1
    assert out.index("Still starting") < out.index("Agent running")


def test_a_start_without_an_answer_ends(start_after):
    code, out = start_after(None)
    assert code == 1
    assert "no answer on port 18999" in out


def test_a_remote_start_gets_longer_than_the_start_itself():
    assert remote.REMOTE_START_TIMEOUT_S > daemon.START_TIMEOUT_S

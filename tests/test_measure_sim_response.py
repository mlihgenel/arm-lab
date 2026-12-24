"""The tool that compares the simulated arm's response with a recording of the real one."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.test_replay import START, make_set

TOOL = Path(__file__).resolve().parent.parent / "tools/measure_sim_response.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("measure_sim_response", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    yield module
    del sys.modules[spec.name]


def wave(frames=120):
    t = np.arange(frames)[:, None] / 30
    return np.array(START) + 10 * np.sin(2 * t + np.arange(6))


def test_the_delay_is_the_shift_that_fits_best(tool):
    goals = wave()
    late = np.vstack([np.repeat(goals[:1], 3, axis=0), goals[:-3]])
    assert tool.delays([(goals, late)]).tolist() == [3] * 6
    assert tool.delays([(goals, goals)]).tolist() == [0] * 6


def test_the_limits_decide(tool):
    good = tool.Response(np.full(6, 3.0), np.full(6, 2.0), np.zeros(6))
    assert tool.problems(good, np.full(6, 3.0)) == []
    assert tool.problems(good, np.full(6, 4.0)) == []
    late = tool.problems(good, np.array([5.0, 3, 3, 3, 3, 3]))
    assert len(late) == 1 and "shoulder_pan" in late[0] and "delay" in late[0]
    off = tool.Response(np.full(6, 3.0), np.array([3.1, 3, 3, 3, 3, 4.0]), np.zeros(6))
    assert len(tool.problems(off, np.full(6, 3.0))) == 1
    off = tool.Response(np.full(6, 3.0), np.array([0, 0, 0, 0, 0, 4.1]), np.zeros(6))
    assert "gripper" in tool.problems(off, np.full(6, 3.0))[0]


def test_the_simulated_arm_follows_and_what_it_cannot_reach_is_counted(tool):
    pytest.importorskip("mujoco")
    goals = wave()
    arm = tool.SimulatedArm()
    moved = arm.play(goals, goals[0], fps=30)
    assert moved.shape == goals.shape and np.isfinite(moved).all()
    assert moved[0] == pytest.approx(goals[0], abs=0.01)
    assert np.abs(moved - goals).mean() < 5
    assert (arm.play(goals, goals[0], fps=30) == moved).all()  # no wall clock, no chance
    assert arm.clipped(goals).tolist() == [0] * 6
    goals[60:, 3] = 97.0
    assert arm.clipped(goals).tolist() == [0, 0, 0, 0.5, 0, 0]


def test_other_settings_change_the_response(tool):
    pytest.importorskip("mujoco")
    goals = wave()
    plain = tool.SimulatedArm(tool.Settings(delay_ms=0)).play(goals, goals[0], fps=30)
    late = tool.SimulatedArm(tool.Settings(delay_ms=100)).play(goals, goals[0], fps=30)
    assert tool.delays([(goals, late)])[0] == tool.delays([(goals, plain)])[0] + 3
    slow = tool.SimulatedArm(tool.Settings(kp=0.02, delay_ms=0)).play(goals, goals[0], fps=30)
    assert np.abs(slow - goals).mean() > np.abs(plain - goals).mean()


def test_without_settings_it_measures_the_arm_of_the_product(tool):
    pytest.importorskip("mujoco")
    goals = wave()
    product = tool.SimulatedArm().play(goals, goals[0], fps=30)
    same = tool.Settings(delay_ms=1000 * tool.scene.GOAL_DELAY_S)
    assert (tool.SimulatedArm(same).play(goals, goals[0], fps=30) == product).all()
    assert tool.delays([(goals, product)]).tolist() == [3] * 6


def test_it_reads_the_chosen_episodes_and_prints_a_result(tool, tmp_path, capsys):
    pytest.importorskip("mujoco")
    path = make_set(tmp_path / "set", [wave().tolist(), wave(60).tolist()])
    assert tool.main([str(path), "--episodes", "2-2"]) in (0, 1)
    out = capsys.readouterr().out
    assert "episodes 2-2, 60 frames" in out and "shoulder_pan" in out
    with pytest.raises(SystemExit):
        tool.main([str(path), "--episodes", "2-9"])

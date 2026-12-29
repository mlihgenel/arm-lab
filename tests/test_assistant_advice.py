"""What is said before a person agrees to teach a model from few episodes."""

from __future__ import annotations

import pytest

from armlab import evaluation
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant import advice
from armlab.sim.scene import EXAM_FROM
from tests.test_assistant_exams import install_model
from tests.test_web_app import FakeWorker

A, B = "aaaaaaaaaaaa", "bbbbbbbbbbbb"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    worker = FakeWorker()
    rows = []
    for name, episodes in (("plates", 50), ("cubes", 120)):
        folder = tmp_path / name
        (folder / "meta").mkdir(parents=True)
        rows.append({"name": name, "source": "sim", "episodes": episodes, "path": str(folder)})
    worker.datasets = lambda: rows
    runtime = AgentRuntime(worker)
    runtime.rows = rows
    return runtime


def exam(model, worked, places=10, *, tries=None, by="exam"):
    """A test in which ``model`` worked in the first ``worked`` places."""
    round_ = evaluation.create(
        evaluation.RoundSpec(
            title="test",
            target="sim",
            seconds=25,
            look_every_s=2.8,
            blind=False,
            models=[model],
            names={model: "a model"},
            places=list(range(1, places + 1)),
            by=by,
            scene=evaluation.Scene(name="cube", scene_id="s1", gripper_turn=0),
        ),
        seeds=[EXAM_FROM + n for n in range(places)] if by == "exam" else None,
    )
    for item in round_.plan[:tries]:
        result = evaluation.TryResult(
            attempt=f"{item.n:012x}",
            worked=item.place <= worked,
            why=None if item.place <= worked else "grip",
            seconds=9.0,
            end="time",
        )
        evaluation.note(round_.id, item.n, result, by=by)
    return round_


def test_a_lab_without_tests_hears_what_was_measured(lab):
    said = advice.few_episodes(lab, 50)
    assert "from 50 episodes" in said and advice.MEASURED in said and "In this lab" not in said
    assert "at most 1 episode." in advice.few_episodes(lab, 1, most=True)
    assert advice.few_episodes(lab, advice.FEW_EPISODES) is None


def test_the_models_of_this_lab_are_named_with_what_they_had(lab):
    install_model(A, dataset="plates", steps=20000)
    exam(A, 2)
    assert advice.tested(lab) == [
        {"dataset": "plates", "episodes": 50, "steps": 20000, "worked": 2, "places": 10}
    ]
    assert '"plates" (50 episodes, 20,000 steps) 2 of 10' in advice.few_episodes(lab, 100)


def test_a_model_that_worked_from_as_few_is_no_reason_to_warn(lab):
    install_model(B, dataset="cubes")
    exam(B, 8)
    assert advice.few_episodes(lab, 120) is None
    assert "2" in advice.few_episodes(lab, 119), "that one had more"


def test_only_whole_tests_in_simulation_count(lab):
    install_model(A, dataset="plates")
    exam(A, 10, tries=9)
    exam(A, 10, by="person")
    assert advice.tested(lab) == []


def test_the_larger_test_of_a_model_counts(lab):
    install_model(A, dataset="plates")
    exam(A, 9, places=10)
    exam(A, 4, places=20)
    exam(A, 10, places=10)
    assert [(m["worked"], m["places"]) for m in advice.tested(lab)] == [(4, 20)]


def test_a_dataset_that_is_gone_or_recorded_says_nothing(lab):
    install_model(A, dataset="plates")
    exam(A, 9)
    lab.rows[0]["source"] = "real"
    assert advice.tested(lab) == []
    del lab.rows[0]
    assert advice.tested(lab) == []


def test_what_cannot_be_read_does_not_stop_a_card(lab, monkeypatch):
    def busy():
        raise RuntimeConflict("the setup is open")

    install_model(A, dataset="plates")
    exam(A, 9)
    monkeypatch.setattr(lab, "datasets", busy)
    assert advice.MEASURED in advice.few_episodes(lab, 50)
    monkeypatch.setattr(evaluation, "rounds", lambda: (_ for _ in ()).throw(OSError("disk")))
    assert advice.MEASURED in advice.few_episodes(lab, 50)

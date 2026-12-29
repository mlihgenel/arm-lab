"""What is said before a person agrees to teach a model from few episodes."""

from __future__ import annotations

import json

import pytest

from armlab import evaluation, recording
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant import advice
from armlab.sim.scene import EXAM_FROM
from tests.test_assistant_exams import install_model
from tests.test_web_app import FakeWorker

HERE = evaluation.Scene(name="cube", scene_id="s1", gripper_turn=0)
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
        row = {"name": name, "source": "sim", "episodes": episodes, "path": str(folder)}
        row |= {"sim_scene": "cube", "hub_revision": "a" * 40, "revision_status": "uploaded"}
        rows.append(row)
    worker.datasets = lambda: rows
    runtime = AgentRuntime(worker)
    runtime.rows = rows
    return runtime


def exam(model, worked, places=20, *, tries=None, by="exam", scene=HERE):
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
            scene=scene,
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
    said = advice.few_episodes(lab, 50, HERE)
    assert "from 50 episodes" in said and advice.MEASURED in said and "In this lab" not in said
    assert "at most 1 episode." in advice.few_episodes(lab, 1, HERE, most=True)
    assert advice.few_episodes(lab, advice.FEW_EPISODES, HERE) is None


def test_the_models_of_this_lab_are_named_with_what_they_had(lab):
    install_model(A, dataset="plates", steps=20000)
    exam(A, 2)
    assert advice.tested(lab) == [
        {
            "dataset": "plates",
            "episodes": 50,
            "steps": 20000,
            "scene": HERE,
            "worked": 2,
            "places": 20,
        }
    ]
    assert '"plates" (50 episodes, 20,000 steps) 2 of 20' in advice.few_episodes(lab, 100, HERE)


def test_a_model_that_worked_from_as_few_is_no_reason_to_warn(lab):
    install_model(B, dataset="cubes")
    exam(B, 16)
    assert advice.few_episodes(lab, 120, HERE) is None
    assert advice.few_episodes(lab, 119, HERE), "that one had more"
    for other in ({"scene_id": "s2"}, {"gripper_turn": 270}):  # the name can be the same
        scene = HERE.model_copy(update=other)
        assert "16 of 20" in advice.few_episodes(lab, 120, scene), "it may be harder there"
    assert advice.few_episodes(lab, 120, None)


def test_a_larger_test_elsewhere_does_not_hide_the_one_of_here(lab):
    install_model(B, dataset="cubes")
    exam(B, 16)
    exam(B, 2, places=50, scene=HERE.model_copy(update={"gripper_turn": 90}))
    assert advice.few_episodes(lab, 120, HERE) is None


def test_the_scene_of_a_dataset(tmp_path):
    def scene(side):
        (tmp_path / "meta").mkdir(exist_ok=True)
        (tmp_path / "meta" / recording.SIDECAR).write_text(json.dumps(side))
        return advice.scene_of_dataset({"path": str(tmp_path), "sim_scene": "cube"})

    one = {"source": "sim", "sim": {"scene": "cube", "scene_id": "s1", "gripper_turn": 0}}
    other = {"source": "sim", "sim": {**one["sim"], "scene_id": "s2"}}
    assert scene(one) == HERE
    assert scene({"merged": {"sources": [one, one]}}) == HERE
    assert scene({"merged": {"sources": [one, other]}}) is None
    assert scene({"source": "sim", "sim": {"scene": "cube"}}) is None
    assert scene({"source": "sim", "sim": {**one["sim"], "scene_id": 3}}) is None
    assert scene({"merged": 4}) is None


def test_a_few_lucky_tries_do_not_silence_it(lab):
    install_model(B, dataset="cubes")
    exam(B, 1, places=1)
    assert "1 of 1" in advice.few_episodes(lab, 120, HERE)


@pytest.mark.parametrize(
    "changes",
    [
        {"hub_revision": "b" * 40},
        {"hub_revision": None},
        {"revision_status": "local_changes"},
        {"revision_status": "unverified"},
    ],
)
def test_episodes_that_were_deleted_or_added_later_are_not_counted(lab, changes):
    """How many there were when the model learned is not known then."""
    install_model(B, dataset="cubes")
    exam(B, 20)
    lab.rows[1] |= changes
    assert advice.tested(lab) == []


def test_only_whole_tests_in_simulation_count(lab):
    install_model(A, dataset="plates")
    exam(A, 20, tries=19)
    exam(A, 20, by="person")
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
    assert advice.MEASURED in advice.few_episodes(lab, 50, HERE)
    monkeypatch.setattr(evaluation, "rounds", lambda: (_ for _ in ()).throw(OSError("disk")))
    assert advice.MEASURED in advice.few_episodes(lab, 50, HERE)

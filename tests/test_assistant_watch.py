"""What ends a step of an experiment: jobs, trainings on Hugging Face, and cards."""

from __future__ import annotations

import pytest

from armlab.assistant import watch
from armlab.assistant.chats import Chats
from armlab.assistant.experiments import Experiments, Limits, Measure, Scene
from armlab.jobs import Store

DESK = Scene(name="desk", scene_id="s1", gripper_turn=270)
MODEL = "111111111111"


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


class World:
    """Real files, and a Hugging Face and a download that the test decides about."""

    def __init__(self, folder):
        self.folder, self.clock = folder, Clock()
        self.jobs, self.chats = Store(folder / "jobs"), Chats(folder / "chats")
        self.runs, self.asked, self.downloads = {}, [], []
        self.here, self.scores, self.tried = set(), {}, 3
        self.restart()

    def restart(self):
        self.lab = Experiments(self.folder / "experiments", self.clock)
        self.watch = watch.Watch(
            self.lab,
            self.jobs,
            self.chats,
            refresh=self.refresh,
            model_here=lambda run: run["id"] in self.here,
            download=self.download,
            scores=lambda name: self.scores[name],
            tried=lambda job: self.tried,
            clock=self.clock,
        )

    def refresh(self, run_id):
        self.asked.append(run_id)
        found = self.runs[run_id]
        if isinstance(found, Exception):
            raise found
        return found

    def download(self, run_id):
        job = self.jobs.new("pull_model", None, {"id": run_id})
        self.downloads.append(job["id"])
        return job["id"]

    def going(self):
        made = self.lab.plan(
            goal="x", scene=DESK, measure=Measure(places=20, wanted=16), limits=Limits(), by="a"
        )
        return self.lab.start(made.id).id

    def step(self, one, kind="episodes", **fields):
        if kind == "episodes":
            fields["episodes"] = 40
        return self.lab.begin(one, kind, now=DESK, **fields).n

    def job(self, one, n, kind="sim_generate"):
        return self.jobs.new(kind, None, {"experiment": [one, n]})

    def ends(self, job, state, result=None, message=None):
        self.jobs.write({**job, "state": state, "result": result, "message": message})

    def last(self, one):
        return self.lab.get(one).steps[-1]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_nothing_to_watch(world):
    world.watch.jobs()
    world.watch.trainings()
    assert world.asked == []


def test_a_job_that_goes_on_changes_nothing(world):
    one = world.going()
    n = world.step(one)
    job = world.job(one, n)
    for state in ("queued", "running"):
        world.ends(job, state)
        world.watch.jobs()
        assert (world.last(one).state, world.last(one).job) == ("running", job["id"])


@pytest.mark.parametrize(
    ("state", "result", "made", "how"),
    [
        ("done", {"name": "d", "episodes": 40, "tries": 50}, 40, "done"),
        ("cancelled", {"name": "d", "episodes": 7, "tries": 9}, 7, "failed"),
        ("failed", {"episodes": 0}, 0, "failed"),
        ("lost", None, None, "failed"),
        ("done", {"episodes": True}, None, "done"),
    ],
)
def test_the_end_of_a_generation(world, state, result, made, how):
    one = world.going()
    n = world.step(one)
    world.ends(world.job(one, n), state, result)
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).made) == (how, made)
    assert world.last(one).result["job"] == state
    assert world.lab.get(one).left()["episodes"] == 500 - (40 if made is None else made)


def test_a_job_whose_id_was_never_noted_is_found(world):
    """arm-lab ended between the start of the job and the note of it."""
    one = world.going()
    n = world.step(one)
    job = world.job(one, n)
    world.ends(job, "done", {"episodes": 40})
    world.restart()
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).job) == ("done", job["id"])


def test_a_step_that_never_began_ends_after_a_while(world):
    one = world.going()
    world.step(one)
    world.watch.jobs()
    assert world.last(one).state == "running"
    world.clock.now += watch.BEGINS_S + 1
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).made) == ("failed", None)
    assert world.lab.get(one).left()["episodes"] == 460  # it may come yet


def test_a_job_that_comes_very_late_is_still_a_step(world):
    one = world.going()
    n = world.step(one)
    world.clock.now += watch.BEGINS_S + 1
    world.watch.jobs()
    job = world.job(one, n)
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).job) == ("running", job["id"])
    world.ends(job, "done", {"episodes": 38, "tries": 50})
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).made) == ("done", 38)
    assert world.lab.get(one).left()["episodes"] == 462


def test_a_job_whose_record_is_gone(world):
    one = world.going()
    n = world.step(one)
    world.lab.began(one, n, job="0" * 12)
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).made) == ("failed", None)


@pytest.mark.parametrize("kind", ["exam", "final_exam"])
def test_an_exam_brings_the_numbers_of_its_round_and_never_its_places(world, kind):
    one = world.going()
    n = world.step(one, "exam")
    world.scores["r1"] = {MODEL: (17, 20)}
    world.ends(
        world.job(one, n, "sim_exam"), "done", {"round": "r1", "done": 20, "total": 20, "seed": 5}
    )
    world.watch.jobs()
    assert world.lab.get(one).best.model == MODEL
    if kind == "final_exam":
        n = world.step(one, kind)
        world.scores["r2"] = {MODEL: (45, 50)}
        world.ends(world.job(one, n, "sim_exam"), "done", {"round": "r2", "plan": [5]})
        world.watch.jobs()
        assert world.lab.get(one).end == "reached"
    assert world.last(one).result.keys() == {"job", "round", "scores"}


@pytest.mark.parametrize("state", ["failed", "cancelled", "lost"])
def test_an_exam_that_broke_off_decides_nothing(world, state):
    one = world.going()
    n = world.step(one, "exam")
    world.scores["r1"] = {MODEL: (20, 20)}
    world.ends(world.job(one, n, "sim_exam"), state, {"round": "r1"})
    world.watch.jobs()
    assert world.last(one).state == "failed" and world.lab.get(one).best is None
    assert world.last(one).result == {"job": state, "tried": 3}


def test_a_round_that_cannot_be_read(world):
    one = world.going()
    n = world.step(one, "exam")
    world.ends(world.job(one, n, "sim_exam"), "done", {"round": "gone"})
    world.watch.jobs()
    assert world.last(one).state == "failed"


# ------------------------------------------------------------------ cards


def card(world, one):
    chat = world.chats.create(model="m", system="", tools=[])
    world.chats.said(chat, "t1", "hello")
    world.chats.asked(chat, "t1", {"id": "c1", "title": "Train"})
    world.step(one, "training", card="c1", chat=chat)
    return chat


def test_a_card_that_waits(world):
    one = world.going()
    chat = card(world, one)
    world.watch.jobs()
    assert world.lab.get(one).state == "waiting_person"
    world.chats.decided(chat, "c1", "starting")  # nobody can tell yet whether it was paid
    world.watch.jobs()
    assert world.lab.get(one).state == "waiting_job"
    assert world.lab.get(one).left()["trainings"] == 2
    world.chats.delete(chat)  # and nobody will know from its chat
    world.watch.jobs()
    assert world.lab.get(one).left()["trainings"] == 2
    assert world.last(one).state == "running"


def test_what_became_of_a_card_is_known_later(world):
    one = world.going()
    chat = card(world, one)
    world.chats.decided(chat, "c1", "starting")
    world.watch.jobs()
    world.chats.decided(chat, "c1", "started", "run1", was="starting")
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).training) == ("running", "run1")


def test_a_card_that_began_nothing_after_all_waits_again(world):
    one = world.going()
    chat = card(world, one)
    world.chats.decided(chat, "c1", "starting")
    world.watch.jobs()
    world.chats.decided(chat, "c1", None, was="starting")
    world.watch.jobs()
    assert world.lab.get(one).state == "waiting_person"
    assert world.lab.get(one).left()["trainings"] == 3


@pytest.mark.parametrize("outcome", ["declined", "changed"])
def test_a_card_that_begins_nothing(world, outcome):
    one = world.going()
    world.chats.decided(card(world, one), "c1", outcome)
    world.watch.jobs()
    assert world.last(one).state == "declined"
    assert world.lab.get(one).left()["trainings"] == 3


def test_a_card_that_was_deleted_with_its_chat(world):
    one = world.going()
    world.chats.delete(card(world, one))
    world.watch.jobs()
    assert world.last(one).state == "declined"


def training(world):
    one = world.going()
    world.chats.decided(card(world, one), "c1", "started", "t9")
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).training) == ("running", "t9")
    return one


# ------------------------------------------------------------------ trainings


def test_a_training_wakes_nobody_before_its_model_is_here(world):
    one = training(world)
    run = {"id": "t9", "state": "running", "output_state": "pending"}
    world.runs["t9"] = run
    world.watch.trainings()
    assert world.last(one).state == "running" and world.downloads == []
    world.runs["t9"] = run | {"state": "done"}  # the model was not looked at yet
    world.watch.trainings()
    assert world.downloads == []
    world.runs["t9"] = run | {"state": "done", "output_state": "verified"}
    world.watch.trainings()
    world.watch.trainings()
    assert len(world.downloads) == 1 and world.last(one).state == "running"
    world.ends(world.jobs.get(world.downloads[0]), "done")
    world.here.add("t9")
    world.watch.trainings()
    assert world.last(one).state == "done"
    assert world.last(one).result == {"training": "done", "model": "t9"}


@pytest.mark.parametrize("state", ["failed", "cancelled", "done"])
def test_a_training_without_a_model(world, state):
    one = training(world)
    world.runs["t9"] = {"id": "t9", "state": state, "output_state": "missing"}
    world.watch.trainings()
    assert world.last(one).state == "failed"
    assert world.lab.get(one).left()["trainings"] == 2  # it began, so it counts


def test_hugging_face_that_does_not_answer(world):
    one = training(world)
    world.runs["t9"] = OSError("no network")
    world.watch.trainings()
    assert world.last(one).state == "running"


def test_a_training_that_is_no_longer_known(world):
    one = training(world)
    world.watch.trainings()  # a KeyError, as from the store
    assert world.last(one).state == "failed"


def test_a_download_that_fails_is_tried_again_but_not_for_ever(world):
    one = training(world)
    world.runs["t9"] = {"id": "t9", "state": "done", "output_state": "verified"}
    for number in range(watch.DOWNLOADS):
        world.watch.trainings()
        assert len(world.downloads) == number + 1
        world.ends(world.jobs.get(world.downloads[-1]), "failed")
    world.watch.trainings()
    assert len(world.downloads) == watch.DOWNLOADS
    assert world.last(one).state == "failed"
    assert world.last(one).result == {"training": "done", "model": None}


@pytest.mark.parametrize("problem", [OSError("disk"), RuntimeError("being downloaded already")])
def test_a_download_that_cannot_begin_now_is_tried_later(world, monkeypatch, problem):
    one = training(world)
    world.runs["t9"] = {"id": "t9", "state": "done", "output_state": "verified"}

    def refuse(run_id):
        raise problem

    monkeypatch.setattr(world.watch, "_download", refuse)
    world.watch.trainings()
    assert world.last(one).state == "running"
    monkeypatch.undo()
    world.watch.trainings()
    assert len(world.downloads) == 1


def test_hugging_face_is_asked_only_while_the_experiment_waits_for_it(world):
    one = world.going()
    world.step(one)
    world.watch.trainings()
    assert world.asked == []


def test_an_experiment_that_is_paused_or_over_still_learns_what_became_of_its_steps(world):
    one = training(world)
    world.runs["t9"] = {"id": "t9", "state": "running", "output_state": "pending"}
    world.lab.pause(one, "stopped")
    world.runs["t9"] = {"id": "t9", "state": "failed", "output_state": "missing"}
    world.watch.trainings()
    assert world.last(one).state == "failed"
    n = None
    world.lab.go_on(one)
    n = world.step(one)
    job = world.job(one, n)
    world.lab.stop(one)
    world.ends(job, "cancelled", {"episodes": 4})
    world.watch.jobs()
    assert (world.last(one).state, world.last(one).made) == ("failed", 4)
    assert world.lab.get(one).end == "stopped"


def test_after_the_agent_closed_nothing_is_begun_or_noted(world):
    one = training(world)
    world.runs["t9"] = {"id": "t9", "state": "done", "output_state": "verified"}
    refresh = world.watch._refresh

    def closes(run_id):  # Hugging Face answers while the agent ends
        world.watch.close()
        return refresh(run_id)

    world.watch._refresh = closes
    world.watch.trainings()
    assert world.downloads == [] and world.last(one).state == "running"
    world.watch.trainings()
    world.watch.jobs()
    assert world.asked == ["t9"]

"""What a person sees of the experiments and does with them in the panel."""

from __future__ import annotations

import json

import pytest

from tests import test_web_chat, test_web_experiments
from tests.test_assistant_exams import M1

place, make, lab = test_web_chat.place, test_web_experiments.make, test_web_experiments.lab


@pytest.fixture
def quiet(lab):
    """Nobody is woken: the test alone changes the record."""
    lab.assistant.port = None
    return lab


def act(lab, one, what):
    return lab.post(f"/api/experiments/{one}/{what}")


def test_the_list_and_one_of_them(quiet):
    assert quiet.get("/api/experiments").json() == {"experiments": [], "unreadable": []}
    one = quiet.going()
    [row] = quiet.get("/api/experiments").json()["experiments"]
    assert (row["id"], row["state"], row["goal"]) == (one, "working", "x")
    shown = quiet.get(f"/api/experiments/{one}").json()["experiment"]
    assert shown["left"] == {"episodes": 500, "trainings": 3, "usd": 2.0}
    assert shown["scene"]["name"] == "desk" and shown["steps"] == [] and shown["names"] == {}
    assert not {"held", "events", "wakes", "wake_at", "reminded", "looked"} & shown.keys()


def test_models_have_names_a_person_knows(quiet):
    one = quiet.going()
    n = quiet.lab.begin(one, "exam", now=quiet.scene()).n
    quiet.lab.finish(one, n, "done", result={"round": "r", "scores": {M1: [17, 20]}})
    shown = quiet.get(f"/api/experiments/{one}").json()["experiment"]
    assert shown["best"]["model"] == M1 and "cube" in shown["names"][M1]


def test_stop_go_on_and_end(quiet):
    one = quiet.going()
    assert act(quiet, one, "pause").json()["experiment"]["paused"] == "stopped"
    assert act(quiet, one, "go_on").json()["experiment"]["state"] == "working"
    assert act(quiet, one, "end").json()["experiment"]["end"] == "stopped"
    for what in ("pause", "go_on", "end", "start"):
        reply = act(quiet, one, what)
        assert reply.status_code == 409 and reply.json()["error"], what


def test_a_person_starts_the_plan_of_an_app(quiet):
    from armlab.assistant.experiments import Limits, Measure

    made = quiet.lab.plan(
        goal="x", scene=quiet.scene(), measure=Measure(wanted=16), limits=Limits(), by="Claude"
    )
    assert act(quiet, made.id, "start").json()["experiment"]["state"] == "working"


def test_stop_also_ends_what_the_assistant_does_for_it(lab):
    lab.todo({"how": "wait"})
    one = lab.going()
    lab.until(lambda: lab.seen("allowed") if lab.woken() else None)
    assert act(lab, one, "pause").status_code == 200
    lab.until_done(3)
    assert lab.lab.get(one).paused == "stopped"


def test_stop_leaves_the_chat_of_a_person_alone(quiet):
    one = quiet.going()
    quiet.say("WAIT")
    act(quiet, one, "pause")
    assert quiet.now()["turn"]["stopping"] is False
    quiet.post("/api/chat/stop")
    quiet.until_done()


def test_what_is_not_there_or_cannot_be_read(quiet, place):
    assert quiet.get(f"/api/experiments/{'0' * 12}").status_code == 404
    assert act(quiet, "0" * 12, "pause").status_code == 404
    assert act(quiet, quiet.going(), "delete").status_code == 404
    broken = place / "state/assistant/experiments" / f"{'a' * 12}.json"
    broken.write_text(json.dumps({"v": 1}))
    assert quiet.get("/api/experiments").json()["unreadable"] == ["a" * 12]
    reply = quiet.get(f"/api/experiments/{'a' * 12}")
    assert reply.status_code == 500 and "damaged" in reply.json()["error"]


def test_only_the_tab_in_control_changes_an_experiment(quiet):
    one = quiet.going()
    other = quiet._tab()
    assert quiet.get(f"/api/experiments/{one}").status_code == 200
    assert quiet.post(f"/api/experiments/{one}/end", tab=other).status_code == 403
    assert quiet.lab.get(one).end is None


def test_a_person_puts_a_damaged_record_aside(quiet, place):
    broken = place / "state/assistant/experiments" / f"{'a' * 12}.json"
    quiet.lab.folder.mkdir(parents=True, exist_ok=True)
    broken.write_text("{")
    assert act(quiet, "a" * 12, "put_aside").json() == {"ok": True}
    assert quiet.get("/api/experiments").json() == {"experiments": [], "unreadable": []}
    assert act(quiet, "a" * 12, "put_aside").status_code == 404
    one = quiet.going()
    assert act(quiet, one, "put_aside").status_code == 409 and quiet.lab.get(one)

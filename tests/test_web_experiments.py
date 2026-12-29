"""An experiment through the panel, with a process that stands in for the assistant: it is woken,
begins a step, sleeps, and is woken again when something happened."""

from __future__ import annotations

import json
import time

import pytest

from armlab import training, trainruns
from armlab.assistant import experiments, watch
from armlab.assistant.experiments import Limits, Measure, Scene
from armlab.jobs import sim_exam, sim_generate
from armlab.recording import write_sidecar
from armlab.sim import scenefile
from tests import test_web_chat, test_web_chat_cards
from tests.test_assistant_exams import M1, bring_model, install_model
from tests.training_fixture import make_training

place, paid = test_web_chat.place, test_web_chat_cards.paid
PLAN = {"goal": "Teach it the cube", "scene": "desk", "wanted": 16}
MAKE = ["episodes_generate", {"scene": "desk", "name": "made", "episodes": 40}]
EXAM = ["model_exam", {"scene": "desk", "models": [M1]}]
TRAIN = ["propose_training", {"dataset": "pens", "steps": 40000, "reason": "40 are ready."}]
LAST = ["experiment_finish", {"how": "last_exam", "why": "Good."}]


class Lab(test_web_chat_cards.Lab):
    def __init__(self, folder):
        super().__init__(folder)
        self.lab = self.assistant.experiments
        desk = scenefile.revision(test_web_chat_cards.OWN)
        self.store.keep_check(desk, {"ok": True, "problems": [], "view": None})
        self.assistant.port = self.server.servers[0].sockets[0].getsockname()[1]

    def todo(self, *wakes):
        rows = [{"calls": wake} if isinstance(wake, list) else wake for wake in wakes]
        (self.folder / "todo.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    def start(self, **changes):
        chat, card = self.card("experiment_propose", {**PLAN, **changes})
        assert card["kind"] == "experiment"
        made = self.decide(chat, card)
        assert made.status_code == 200, made.text
        return self.lab.current().id

    def going(self, **limits):
        """Without the chat of a person before it."""
        made = self.lab.plan(
            goal="x",
            scene=self.scene(),
            measure=Measure(places=20, wanted=16),
            limits=Limits(**limits),
            by="x",
        )
        return self.lab.start(made.id).id

    def scene(self):
        from armlab.sim import scenebuild

        table = scenebuild.setup("desk", test_web_chat_cards.OWN).scene_id()
        return Scene(name="desk", scene_id=table, gripper_turn=0)

    def until(self, what, seconds=10):
        end = time.monotonic() + seconds
        while not (found := what()):
            assert time.monotonic() < end, self.lab.all()
            time.sleep(0.02)
        return found

    def woken(self):
        file = self.folder / "seen.jsonl"
        return self.seen("woken") if file.exists() else []

    def running(self):
        return [row["kind"] for row in self.manager.store.list() if row["state"] == "queued"]

    def ends(self, state="done", **result):
        """The job that runs now."""
        [job] = [row for row in self.manager.store.list() if row["state"] == "queued"]
        self.manager.store.write(job | {"state": state, "result": result})


@pytest.fixture
def make(place, monkeypatch):
    monkeypatch.setattr(watch, "JOBS_S", 0.02)
    monkeypatch.setattr(watch, "TRAININGS_S", 0.02)
    monkeypatch.setattr(watch, "WAKES_S", 0.02)
    for job in (sim_exam, sim_generate):
        monkeypatch.setattr(job, "unavailable", lambda: None)
    monkeypatch.setattr("armlab.jobs.manager.JobManager._spawn", lambda *_: None)
    install_model(M1)
    made = []

    def make():
        made.append(Lab(place))
        return made[-1]

    yield make
    for lab in made:
        if lab.thread.is_alive():
            lab.close()


@pytest.fixture
def lab(make):
    return make()


def test_from_the_plan_to_the_result_with_one_press(lab, monkeypatch):
    scores = {}
    monkeypatch.setattr(watch, "scores_of", lambda name: scores[name])
    lab.todo([MAKE], [EXAM], [LAST], [["experiment_note", {"text": "It works."}]])
    one = lab.start()
    lab.until(lambda: lab.jobs() == ["sim_generate"])
    assert lab.lab.get(one).state == "waiting_job"
    lab.ends(episodes=40)
    lab.until(lambda: "sim_exam" in lab.jobs())
    scores["r1"] = {M1: (17, 20)}
    lab.ends(round="r1")
    lab.until(lambda: lab.jobs().count("sim_exam") == 2)
    scores["r2"] = {M1: (44, 50)}
    lab.ends(round="r2")
    lab.until(lambda: lab.lab.get(one).notes)
    lab.until_done()
    now = lab.lab.get(one)
    assert (now.state, now.end, now.best.model) == ("ended", "reached", M1)
    assert [step.kind for step in now.steps] == ["episodes", "exam", "final_exam"]
    time.sleep(0.2)
    assert len(lab.woken()) == 4  # each event once, and nobody after the end
    assert all(one in text for text in lab.woken())


def test_two_rounds_with_paid_trainings_and_a_restart_up_to_the_last_exam(make, place, monkeypatch):
    """The whole way with what a person does in it: only two cards of trainings are pressed."""
    first, second = names = ["222222222222", "333333333333"]
    scores, paid = {}, []
    store, folder = training.RunStore(), place / "datasets"

    def start(path, options, approval, parent=None, card=None):
        paid.append((path.name, card))
        return make_training(
            names[len(paid) - 1], path.name, state="running", output_state="pending"
        )

    monkeypatch.setattr(trainruns, "start", start)
    monkeypatch.setattr(trainruns, "refresh", store.get)
    monkeypatch.setattr(watch, "scores_of", lambda name: scores[name])

    def panel():
        lab = make()
        lab.datasets = [recorded(name) for name in made]
        lab.worker.dataset_path = lambda dataset: folder / dataset.removeprefix("id-")
        lab.worker.job_params = lambda kind, name, params: {"name": name, "path": f"/data/{name}"}
        return lab

    def recorded(name):
        return {
            "name": name,
            "dataset_id": f"id-{name}",
            "path": str(folder / name),
            "episodes": 40,
            "frames": 900,
            "linked": False,
        }

    made: list[str] = []

    def job(lab, kind, **result):
        lab.until(lambda: kind in lab.running())
        assert lab.running() == [kind]
        if kind in ("sim_generate", "merge_datasets"):
            made.append(result.pop("dataset"))
            (folder / made[-1]).mkdir(parents=True)
            lab.datasets = [recorded(name) for name in made]
        lab.ends(**result)

    def pays(lab, dataset):
        lab.until(lambda: lab.lab.get(one).state == "waiting_person")
        step = lab.lab.get(one).steps[-1]
        about = {"dataset": dataset, "dataset_id": f"id-{dataset}"}
        body = {
            **test_web_chat_cards.APPROVED,
            **about,
            "card": {"chat": step.chat, "id": step.card},
        }
        lab.until_done()
        reply = lab.panel.post("/api/training/start", headers=lab.tab, json=body)
        assert reply.status_code == 202, reply.text

    def trained(lab, name):
        store.change(name, state="done", output_state="verified", output_revision="rev111111111")
        lab.until(lambda: "pull_model" in lab.running())
        bring_model(name)
        lab.ends()

    lab = panel()
    more = ["episodes_generate", {"scene": "desk", "name": "more", "episodes": 40}]
    both = ["datasets_merge", {"datasets": ["made", "more"], "name": "both"}]
    lab.todo(
        [MAKE],
        [["propose_training", {"dataset": "made", "steps": 40000, "reason": "40 are ready."}]],
        [["model_exam", {"scene": "desk", "models": [first]}]],
        [more],
        [both],
        [["propose_training", {"dataset": "both", "steps": 40000, "reason": "80 are ready."}]],
        [["model_exam", {"scene": "desk", "models": [first, second]}]],
        [LAST],
        [["experiment_note", {"text": "It works."}]],
    )
    one = lab.start()
    job(lab, "sim_generate", dataset="made", episodes=40)
    pays(lab, "made")
    lab.close()  # the computer goes off while the training runs
    lab = panel()
    trained(lab, first)
    scores["r1"] = {first: (9, 20)}
    job(lab, "sim_exam", round="r1")
    job(lab, "sim_generate", dataset="more", episodes=40)
    job(lab, "merge_datasets", dataset="both")
    pays(lab, "both")
    trained(lab, second)
    scores["r2"] = {first: (8, 20), second: (17, 20)}
    job(lab, "sim_exam", round="r2")
    scores["r3"] = {second: (44, 50)}
    job(lab, "sim_exam", round="r3")
    lab.until(lambda: lab.lab.get(one).notes)
    lab.until_done()

    now = lab.lab.get(one)
    assert (now.state, now.end) == ("ended", "reached")
    assert (now.best.model, now.best.worked, now.best.total) == (second, 17, 20)
    assert [(step.kind, step.state) for step in now.steps] == [
        (kind, "done")
        for kind in ("episodes", "training", "exam", "episodes", "merge")
        + ("training", "exam", "final_exam")
    ]
    assert [name for name, _ in paid] == ["made", "both"]
    assert [card for _, card in paid] == [now.steps[1].card, now.steps[5].card]
    assert now.left()["episodes"] == 420 and now.left()["trainings"] == 1
    assert len(lab.woken()) == 9  # each event once, also over the restart


def test_each_wake_is_a_new_and_short_chat(lab):
    lab.todo([MAKE], [["episodes_generate", {**MAKE[1], "name": "made-2"}]])
    lab.going()
    lab.until(lab.jobs)
    lab.until_done()
    lab.ends("failed", episodes=0)
    lab.until(lambda: len(lab.woken()) >= 2)
    lab.until_done()
    first, second = lab.turns()
    assert first["messages"] == second["messages"] == []
    chats = lab.get("/api/chat/list").json()["chats"]
    assert len(chats) == 2


def test_what_a_wake_costs_counts_for_the_experiment_and_the_month(lab):
    lab.todo([MAKE])
    one = lab.going()
    lab.until(lab.jobs)
    now = lab.until_done()
    assert now["month"]["used"] == pytest.approx(0.024)  # 1000 in and 1000 out of Opus
    assert lab.lab.get(one).paid == pytest.approx(0.024)
    assert lab.lab.get(one).held == {}


def test_a_request_that_the_experiment_cannot_pay_does_not_go(lab):
    lab.todo({"usd": 0.4, "calls": [MAKE]})
    one = lab.going(usd=0.3)
    lab.until(lambda: lab.lab.get(one).paused)
    lab.until_done()
    assert lab.lab.get(one).paused == "limit" and lab.jobs() == []
    assert lab.now()["month"]["used"] == 0
    [answer] = lab.seen("allowed")
    assert (answer["ok"], answer["why"]) == (False, "experiment")


def test_stop_ends_the_wake_and_pauses_the_experiment(lab):
    lab.todo({"how": "wait"}, [MAKE])
    one = lab.going()
    lab.until(lambda: lab.seen("allowed") if lab.woken() else None)
    lab.post("/api/chat/stop")
    lab.until(lambda: lab.lab.get(one).paused)
    assert lab.lab.get(one).paused == "stopped"
    time.sleep(0.2)
    assert len(lab.woken()) == 1
    lab.lab.go_on(one)
    lab.until(lab.jobs)


def test_the_stop_of_the_arm_does_the_same(lab):
    lab.todo({"how": "wait"})
    one = lab.going()
    lab.until(lambda: lab.seen("allowed") if lab.woken() else None)
    lab.person_stops()
    lab.until(lambda: lab.lab.get(one).paused)
    assert lab.lab.get(one).paused == "stopped"


def test_a_person_who_writes_comes_first(lab):
    lab.todo([MAKE])
    said = lab.say("WAIT")
    assert said.status_code == 200
    lab.going()
    time.sleep(0.2)
    assert lab.woken() == []
    lab.post("/api/chat/stop")
    lab.until(lab.jobs)


def test_an_assistant_that_breaks_down_is_told_again_later(lab, monkeypatch):
    monkeypatch.setattr(experiments, "AGAIN_S", (0.2, 0.2, 0.2))
    lab.todo({"how": "die"}, [MAKE])
    one = lab.going()
    lab.until(lab.jobs)
    first, second = lab.woken()
    assert first == second and lab.lab.get(one).state == "waiting_job"


def test_it_goes_on_after_a_restart_and_hears_what_it_missed_once(make):
    lab = make()
    lab.todo([MAKE], [EXAM])
    one = lab.going()
    lab.until(lab.jobs)
    lab.until_done()
    lab.close()
    lab.ends(episodes=40)
    again = make()
    again.until(lambda: "sim_exam" in again.jobs())
    again.until_done()
    assert len(again.woken()) == 2 and "step 1 done" in again.woken()[1]
    assert again.lab.get(one).left()["episodes"] == 460


def test_an_agent_that_is_closed_in_a_wake_does_not_pause_the_experiment(make, monkeypatch):
    monkeypatch.setattr(experiments, "AGAIN_S", (0.2, 0.2, 0.2))
    lab = make()
    lab.todo({"how": "wait"}, [MAKE])
    one = lab.going()
    lab.until(lambda: lab.seen("allowed") if lab.woken() else None)
    lab.close()
    assert lab.lab.get(one).paused is None
    again = make()
    again.until(again.jobs)


def test_the_limit_of_the_month_pauses_it(lab):
    lab.todo([MAKE])
    lab.assistant.room.ledger.allow("before", 10, 10)
    one = lab.going()
    lab.until(lambda: lab.lab.get(one).paused)
    assert lab.lab.get(one).paused == "limit" and lab.woken() == []


def test_without_the_key_it_pauses_and_says_so(lab, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    one = lab.going()
    lab.until(lambda: lab.lab.get(one).paused)
    assert lab.lab.get(one).paused == "provider"


def test_the_panel_sees_which_experiment_the_assistant_works_for(lab):
    lab.todo({"how": "wait"})
    one = lab.going()
    lab.until(lambda: lab.now()["turn"])
    assert lab.now()["turn"]["experiment"] == one
    lab.post("/api/chat/stop")
    lab.until_done()


# ------------------------------------------------------------------ trainings


def asks_for_a_training(lab, *then, **limits):
    lab.todo([TRAIN], *then)
    one = lab.going(**limits)
    lab.until(lambda: lab.lab.get(one).steps)
    lab.until_done()
    [step] = lab.lab.get(one).steps
    chat = lab.get(f"/api/chat/{step.chat}").json()
    return one, chat, chat["cards"][step.card]


def test_a_training_waits_for_its_own_card_also_inside_the_plan(lab, paid):
    one, chat, card = asks_for_a_training(lab)
    assert lab.lab.get(one).state == "waiting_person" and paid == []
    assert (card["kind"], card["body"]["experiment"]) == ("training", one)
    time.sleep(0.2)
    assert len(lab.woken()) == 1  # nobody is asked while a person thinks about it


def test_a_training_that_a_person_paid_for_goes_on_to_the_model(lab, paid, monkeypatch):
    one, chat, card = asks_for_a_training(lab, [EXAM])
    run = {"state": "running", "output_state": "pending"}
    monkeypatch.setattr("armlab.trainruns.refresh", lambda name: {"id": name, **run})
    here = []
    monkeypatch.setattr("armlab.modelload.here", lambda run: here or None)
    asked = []
    monkeypatch.setattr("armlab.modelload.download", lambda jobs, name: asked.append(name) or "j")
    assert test_web_chat_cards.pay(lab, chat, card).status_code == 202
    lab.until(lambda: lab.lab.get(one).state == "waiting_job")
    assert lab.lab.get(one).left()["trainings"] == 2
    run |= {"state": "done", "output_state": "verified"}
    lab.until(lambda: asked)
    assert len(lab.woken()) == 1  # a model that is not here is no news
    here.append("model")
    lab.until(lambda: len(lab.woken()) >= 2)
    assert "step 1 done" in lab.woken()[1]
    assert lab.lab.get(one).steps[0].result["model"] == asked[0]


def test_a_card_of_an_experiment_that_a_person_ended_cannot_be_paid_for(lab, paid):
    one, chat, card = asks_for_a_training(lab)
    lab.lab.stop(one)
    reply = test_web_chat_cards.pay(lab, chat, card)
    assert reply.status_code == 409 and "over" in reply.json()["error"] and paid == []


def test_not_now_is_told_and_uses_up_nothing(lab, paid):
    one, chat, card = asks_for_a_training(lab, [])
    assert lab.decide(chat, card, "declined").status_code == 200
    lab.until(lambda: len(lab.woken()) >= 2)
    assert "step 1 declined" in lab.woken()[1] and paid == []
    assert lab.lab.get(one).left()["trainings"] == 3


def test_no_card_for_a_training_that_the_plan_does_not_allow(lab):
    lab.todo([TRAIN])
    one = lab.going(trainings=0)
    lab.until(lambda: lab.seen("reply") if lab.woken() else None)
    [reply] = lab.seen("reply")
    assert not reply["ok"] and "no more trainings" in reply["error"]
    assert lab.lab.get(one).steps == []


@pytest.mark.parametrize(("turn", "asked"), [(270, 0), (0, 1), (None, 1)])
def test_no_training_on_episodes_with_the_gripper_turned_otherwise(lab, place, turn, asked):
    """Its model would see everything turned, and fail every test of the experiment."""
    folder = place / "pens"
    folder.mkdir()
    sim = {"scene": "desk", "scene_id": lab.scene().scene_id, "gripper_turn": turn}
    write_sidecar(folder, {"source": "sim", "sim": sim})
    lab.worker.dataset_path = lambda dataset_id: folder
    lab.todo([TRAIN])
    one = lab.going()
    lab.until(lambda: lab.seen("reply") if lab.woken() else None)
    [reply] = lab.seen("reply")
    assert len(lab.lab.get(one).steps) == asked
    assert reply["ok"] or "gripper" in reply["error"]


def test_an_ai_app_cannot_ask_for_a_training_of_an_experiment(lab):
    import httpx

    one = lab.going()
    _, secret = lab.assistant.keys.make("Claude", "act")
    body = {"name": TRAIN[0], "arguments": {**TRAIN[1], "experiment": one}}
    headers = {"Authorization": f"Bearer {secret}"}
    reply = httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body, trust_env=False)
    assert not reply.json()["ok"] and "panel" in reply.json()["error"]
    assert lab.assistant.proposals.open() == []


@pytest.mark.parametrize(("table", "asked"), [("another", 0), (None, 1)])
def test_no_training_on_episodes_of_another_table(lab, place, table, asked):
    folder = place / "pens"
    folder.mkdir()
    sim = {"scene": "desk", "scene_id": table, "gripper_turn": 0}
    write_sidecar(folder, {"source": "sim", "sim": sim})
    lab.worker.dataset_path = lambda dataset_id: folder
    lab.todo([TRAIN])
    one = lab.going()
    lab.until(lambda: lab.seen("reply") if lab.woken() else None)
    [reply] = lab.seen("reply")
    assert len(lab.lab.get(one).steps) == asked
    assert reply["ok"] or "scene" in reply["error"]


# ------------------------------------------------------------------ what a review found


def test_a_card_cannot_be_paid_for_before_it_is_a_step(lab, paid, monkeypatch):
    """It is on the disk for a moment before the experiment has put a training aside for it."""
    import threading

    begin, reached, goes = lab.lab.begin, threading.Event(), threading.Event()

    def slow(*args, **fields):
        reached.set()
        assert goes.wait(5)
        return begin(*args, **fields)

    monkeypatch.setattr(lab.lab, "begin", slow)
    lab.todo([TRAIN])
    one = lab.going(trainings=0)
    assert reached.wait(5)
    [row] = lab.get("/api/chat/list").json()["chats"]
    chat = lab.get(f"/api/chat/{row['id']}").json()
    [card] = chat["cards"].values()
    reply = test_web_chat_cards.pay(lab, chat, card)
    goes.set()
    assert reply.status_code == 409 and paid == []
    lab.until_done()
    assert lab.lab.get(one).steps == []


def test_a_card_of_a_paused_experiment_can_be_paid_for_after_it_goes_on(lab, paid):
    one, chat, card = asks_for_a_training(lab)
    lab.lab.pause(one, "stopped")
    reply = test_web_chat_cards.pay(lab, chat, card)
    assert reply.status_code == 409 and "paused" in reply.json()["error"] and paid == []
    lab.lab.go_on(one)
    assert test_web_chat_cards.pay(lab, chat, card).status_code == 202 and len(paid) == 1


def test_a_training_that_surely_did_not_begin_can_be_tried_again(lab, paid, monkeypatch):
    one, chat, card = asks_for_a_training(lab)
    from armlab import trainruns

    start = trainruns.start

    def refuse(*args, **fields):
        raise ValueError("The price changed.")

    monkeypatch.setattr(trainruns, "start", refuse)
    assert test_web_chat_cards.pay(lab, chat, card).status_code == 400
    assert lab.lab.get(one).steps[0].state == "asked"
    monkeypatch.setattr(trainruns, "start", start)
    assert test_web_chat_cards.pay(lab, chat, card).status_code == 202


@pytest.mark.parametrize(
    ("path", "why"), [("/api/chat/stop", "stopped"), ("/api/estop", "estop"), ("/api/stop", None)]
)
def test_a_stop_while_the_experiment_sleeps(lab, path, why):
    """The Stop of the arm also ends Teleop: a job in the background has nothing to do with it."""
    lab.todo([MAKE], [["episodes_generate", {**MAKE[1], "name": "made-2"}]])
    one = lab.going()
    lab.until(lab.jobs)
    lab.until_done()
    assert lab.post(path).status_code == 200
    if why:
        lab.until(lambda: lab.lab.get(one).paused)
    time.sleep(0.1)
    lab.ends(episodes=40)
    if why is None:
        lab.until(lambda: len(lab.jobs()) == 2)
        return
    time.sleep(0.2)
    assert (lab.lab.get(one).paused, len(lab.jobs()), len(lab.woken())) == (why, 1, 1)


def test_the_stop_of_a_chat_of_a_person_does_not_pause_the_experiment(lab):
    lab.todo([MAKE])
    one = lab.going()
    lab.until(lab.jobs)
    lab.until_done()
    lab.say("WAIT")
    lab.post("/api/chat/stop")
    lab.until_done()
    assert lab.lab.get(one).paused is None


def test_money_for_a_request_that_never_went_is_given_back(lab, monkeypatch):
    import threading

    allow, reached, goes = lab.lab.allow, threading.Event(), threading.Event()

    def slow(*args):
        found = allow(*args)
        reached.set()
        assert goes.wait(5)
        return found

    monkeypatch.setattr(lab.lab, "allow", slow)
    lab.todo([MAKE])
    one = lab.going()
    assert reached.wait(5)
    lab.post("/api/chat/stop")
    goes.set()
    lab.until_done()
    now = lab.lab.get(one)
    assert (now.held, now.paid, lab.now()["month"]["used"]) == ({}, 0, 0)


def test_two_panels_on_one_computer_pay_for_a_card_once(lab, place, paid, monkeypatch):
    """They share the files. Who comes second must not give back what the first one paid for."""
    import threading

    from armlab import trainruns

    one, chat, card = asks_for_a_training(lab)
    other = Lab(place)  # its answers are not needed: it only presses
    try:
        start, reached, goes = trainruns.start, threading.Event(), threading.Event()

        def slow(*args, **fields):
            reached.set()
            assert goes.wait(10)
            return start(*args, **fields)

        monkeypatch.setattr(trainruns, "start", slow)
        replies = []
        first = threading.Thread(
            target=lambda: replies.append(test_web_chat_cards.pay(lab, chat, card))
        )
        first.start()
        assert reached.wait(5)
        second = test_web_chat_cards.pay(other, chat, card)
        assert second.status_code == 409
        time.sleep(0.2)  # both of them look at the step meanwhile
        assert lab.lab.get(one).steps[0].state == "running"
        goes.set()
        first.join()
        assert replies[0].status_code == 202 and len(paid) == 1
        lab.until(lambda: lab.lab.get(one).steps[0].training)
        assert lab.lab.get(one).left()["trainings"] == 2
    finally:
        other.close()

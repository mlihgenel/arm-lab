"""What the assistant of the panel may not begin by itself: a card asks the person first."""

import asyncio
import contextlib
import copy
import dataclasses
import json
import threading
import time

import httpx
import pytest

from armlab import config, paths, trainruns
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import room as rooms
from armlab.assistant.chats import Chats
from armlab.assistant.registry import Answer, NoArgs, Outcome, Registry, Tool
from armlab.assistant.scenes import EXAMPLE
from armlab.jobs import sim_exam, sim_generate
from armlab.jobs.manager import JobManager, Refused, ReviewAgain
from armlab.protocol import AssistantStatus, State, StatusSnapshot
from armlab.sim import scenefile
from armlab.sim.scenestore import SceneConflict, SceneStore
from tests import test_web_chat
from tests.test_assistant_exams import M1, install_model
from tests.training_fixture import make_training

place = test_web_chat.place
OWN = scenefile.validate(EXAMPLE)
MAKE = {"scene": "desk", "name": "made", "episodes": 5}
RUN = "aaaaaaaaaaaa"


class Lab(test_web_chat.Lab):
    def __init__(self, folder):
        super().__init__(folder)
        entry = paths.resolve_device("sim")
        self.worker.device = config.selected_device(entry.path, sim=True)
        self.worker.safety = config.SafetyConfig()
        self.worker.datasets = lambda: self.datasets
        self.worker.dataset_path = self.no_folder
        self.datasets = [
            {
                "name": "pens",
                "dataset_id": "id-pens",
                "episodes": 30,
                "frames": 900,
                "linked": False,
            }
        ]
        self.store = SceneStore()
        with contextlib.suppress(SceneConflict):  # an agent that starts again
            self.store.save("desk", OWN, None)

    def no_folder(self, dataset_id):
        raise FileNotFoundError(dataset_id)

    def call(self, tool, arguments, chat=None):
        """What the model asks for, and the chat with it."""
        return self.ask(f"CALL {tool} {json.dumps(arguments)}", chat)

    def card(self, tool, arguments):
        chat = self.call(tool, arguments)
        step = chat["turns"][-1]["items"][1]
        assert step["ok"], step
        return chat, chat["cards"][step["card"]]

    def decide(self, chat, card, outcome="started", tab=None, **more):
        path = f"/api/chat/{chat['id']}/cards/{card['id']}"
        return self.post(path, tab=tab, outcome=outcome, **more)

    def again(self, chat, card):
        return self.get(f"/api/chat/{chat['id']}").json()["cards"][card["id"]]

    def jobs(self):
        return [row["kind"] for row in self.manager.store.list()]


@pytest.fixture
def lab(place, monkeypatch):
    monkeypatch.setattr(sim_generate, "unavailable", lambda: None)
    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    monkeypatch.setattr(JobManager, "_spawn", lambda *_: None)
    made = Lab(place)
    yield made
    made.close()


def other_scene(title="Another title"):
    changed = copy.deepcopy(EXAMPLE)
    changed["title"] = title
    return changed


# ------------------------------------------------------------------ the kinds


def test_episodes_begin_when_the_person_starts_them(lab):
    chat, card = lab.card("episodes_generate", MAKE)
    assert lab.jobs() == [], "nothing has begun"
    assert (card["kind"], card["outcome"], card["changed"]) == ("episodes", None, False)
    assert card["body"].items() >= {**MAKE, "variation": "all", "area": None}.items()
    [reply] = lab.seen("reply")
    assert reply["result"]["begun"] is False and "job" not in reply["result"]

    done = lab.decide(chat, card)
    assert done.status_code == 200, done.text
    [record] = lab.manager.store.list()
    assert done.json()["card"]["job"] == record["id"]
    assert (record["params"]["name"], record["params"]["episodes"]) == ("made", 5)
    assert lab.decide(chat, card).status_code == 409
    assert len(lab.jobs()) == 1
    assert (lab.again(chat, card)["outcome"], lab.again(chat, card)["job"]) == (
        "started",
        record["id"],
    )


def test_an_exam_begins_when_the_person_starts_it(lab):
    install_model(M1)
    chat, card = lab.card("model_exam", {"models": [M1], "scene": "desk", "places": 15})
    assert lab.jobs() == [] and card["kind"] == "exam"
    assert (card["body"]["models"], card["body"]["places"]) == ([M1], 15)
    assert lab.decide(chat, card).status_code == 200
    assert lab.jobs() == ["sim_exam"]


def test_a_scene_that_is_there_is_replaced_only_by_the_person(lab):
    arguments = {"name": "desk", "scene": other_scene(), "expected": scenefile.revision(OWN)}
    chat, card = lab.card("scene_save", arguments)
    assert lab.store.get("desk") == OWN, "the file is as it was"
    assert (card["kind"], card["body"]["name"]) == ("scene_change", "desk")
    assert card["body"]["scene"]["title"] == "Another title"
    assert lab.decide(chat, card).status_code == 200
    assert lab.store.get("desk").title == "Another title"


def test_a_new_scene_needs_no_card(lab):
    chat = lab.call("scene_save", {"name": "desk-2", "scene": other_scene()})
    assert chat["cards"] == {} and lab.store.get("desk-2").title == "Another title"


APPROVED = {"dataset": "pens", "dataset_id": "id-pens", "options": {"steps": 40000}}
APPROVED |= {"approval": "b" * 64}


@pytest.fixture
def paid(lab, monkeypatch):
    """What was paid for. ``paid.fails``: what a start raises."""

    class Paid(list):
        fails = None

    made = Paid()
    made.cards = []

    def start(path, options, approval, parent=None, card=None):
        made.append(parent or path.name)
        made.cards.append(card)
        if made.fails is not None:
            raise made.fails
        return make_training(f"{len(made):012x}")

    lab.worker.job_params = lambda kind, name, params: {"path": f"/data/{name}"}
    monkeypatch.setattr(trainruns, "start", start)
    return made


def pay(lab, chat, card, over=None, panel=None):
    body = {**APPROVED, "card": {"chat": chat["id"], "id": card["id"]}, **(over or {})}
    return (panel or lab.panel).post("/api/training/start", headers=lab.tab, json=body)


def of_pens(lab):
    return lab.card("propose_training", {"dataset": "pens", "steps": 40000, "reason": "Ready."})


def test_a_card_is_paid_for_once(lab, paid):
    chat, card = of_pens(lab)
    first = pay(lab, chat, card)
    assert first.status_code == 202, first.text
    now = lab.again(chat, card)
    assert (now["outcome"], now["job"]) == ("started", first.json()["run"]["id"])
    second = pay(lab, chat, card)
    assert (second.status_code, second.json()["code"]) == (409, "decided")
    assert len(paid) == 1
    assert lab.now()["changes"][chat["id"]], "other tabs hear of it"


def test_two_approvals_at_once_pay_once(lab, paid, monkeypatch):
    chat, card = of_pens(lab)
    began, go_on, start = threading.Event(), threading.Event(), trainruns.start

    def slow(*args, **fields):
        began.set()
        go_on.wait(8)
        return start(*args, **fields)

    monkeypatch.setattr(trainruns, "start", slow)
    codes = []
    one = threading.Thread(target=lambda: codes.append(pay(lab, chat, card).status_code))
    one.start()
    assert began.wait(5)
    with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as panel:
        other = pay(lab, chat, card, panel=panel)
    go_on.set()
    one.join(10)
    assert (other.status_code, codes, len(paid)) == (409, [202], 1)


@pytest.mark.parametrize(
    ("error", "status", "outcome"),
    [
        (Refused("over the limit"), 409, None),
        (ReviewAgain("the price changed"), 409, None),
        (trainruns.MaybeStarted("it may be running"), 500, "starting"),
        (AssertionError("a bug"), 500, "starting"),
    ],
)
def test_a_card_is_open_again_only_when_surely_nothing_was_paid(lab, paid, error, status, outcome):
    chat, card = of_pens(lab)
    paid.fails = error
    assert pay(lab, chat, card).status_code == status
    assert lab.again(chat, card)["outcome"] == outcome
    paid.fails = None
    assert pay(lab, chat, card).status_code == (202 if outcome is None else 409)


def test_another_agent_with_the_same_files_cannot_pay_for_the_card_too(lab, paid, monkeypatch):
    """Its own lock does not hold the first one back. The file does."""
    chat, card = of_pens(lab)
    first, other = lab.assistant.room.chats, Chats(lab.assistant.room.chats.folder)
    read, both, came = Chats._read, threading.Barrier(2), []

    def together(self, name):
        found = read(self, name)
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(0.3)  # both have read it before one of them writes
        return found

    monkeypatch.setattr(Chats, "_read", together)
    press = lambda chats: came.append(chats.decided(chat["id"], card["id"], "starting"))  # noqa: E731
    threads = [threading.Thread(target=press, args=(one,)) for one in (first, other)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(came) == [False, True]


def test_a_card_that_is_being_looked_at_is_not_shown_as_open(lab, paid, monkeypatch):
    """So that what the panel reads is always what is true."""
    chat, card = of_pens(lab)
    began, go_on = threading.Event(), threading.Event()
    compared = rooms.Room._has_changed

    async def slow(self, found):
        if not began.is_set():
            began.set()
            while not go_on.is_set():
                await asyncio.sleep(0.01)
            return "The datasets cannot be read now."
        return await compared(self, found)

    monkeypatch.setattr(rooms.Room, "_has_changed", slow)
    replies = []
    one = threading.Thread(target=lambda: replies.append(pay(lab, chat, card).status_code))
    one.start()
    assert began.wait(5)
    with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as panel:
        read = panel.get(f"/api/chat/{chat['id']}", headers=lab.tab).json()
    assert read["cards"][card["id"]]["outcome"] == "starting"
    go_on.set()
    one.join(10)
    assert replies == [409] and paid == []
    assert lab.again(chat, card)["outcome"] is None
    told = lab.now()["changes"][chat["id"]]
    monkeypatch.setattr(rooms.Room, "_has_changed", lambda self, found: asyncio.sleep(0, "No."))
    assert pay(lab, chat, card).status_code == 409
    assert lab.now()["changes"][chat["id"]] > told, "the same refusal again is told again"


def test_nothing_is_paid_when_the_press_cannot_be_noted(lab, paid, monkeypatch):
    chat, card = of_pens(lab)
    monkeypatch.setattr(lab.assistant.room.chats, "decided", full)
    assert pay(lab, chat, card).status_code == 500
    assert paid == []


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"dataset_id": "id-cups"}, 400),
        ({"parent": RUN}, 400),
        ({"card": {"chat": "nothere", "id": "k"}}, 404),
        ({"card": "k"}, 400),
    ],
)
def test_a_card_pays_only_for_what_stands_on_it(lab, paid, over, status):
    chat, card = of_pens(lab)
    assert pay(lab, chat, card, over).status_code == status
    assert paid == [] and lab.again(chat, card)["outcome"] is None


def test_not_now_and_what_changed_are_not_paid_for(lab, paid):
    chat, card = of_pens(lab)
    lab.datasets[0]["episodes"] = 31
    assert pay(lab, chat, card).json()["code"] == "changed"
    chat, card = of_pens(lab)
    assert lab.decide(chat, card, "declined").status_code == 200
    assert pay(lab, chat, card).json()["code"] == "decided"
    assert paid == []


def test_a_training_begins_only_where_its_price_is_approved(lab):
    asked = {"dataset": "pens", "steps": 40000, "reason": "30 episodes are ready."}
    chat, card = lab.card("propose_training", asked)
    assert card["kind"] == "training" and lab.assistant.proposals.open() == []
    assert card["body"].items() >= {**asked, "dataset_id": "id-pens", "size": [30, 900]}.items()
    make_training(RUN)
    for job in (None, RUN):
        assert lab.decide(chat, card, job=job).status_code == 400, job
    assert lab.again(chat, card)["outcome"] is None


def test_an_ai_app_with_its_own_key_begins_as_before(lab):
    _, secret = lab.assistant.keys.make("Claude", "act")
    body = {"name": "episodes_generate", "arguments": MAKE}
    headers = {"Authorization": f"Bearer {secret}"}
    reply = httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body, trust_env=False)
    assert reply.json()["result"]["job"] and lab.jobs() == ["sim_generate"]


@pytest.mark.parametrize(
    "wrong", [{"scene": "nowhere"}, {"name": "A b"}, {"episodes": 0}, {"approved": True}]
)
def test_what_could_not_begin_gets_no_card(lab, wrong):
    chat = lab.call("episodes_generate", MAKE | wrong)
    step = chat["turns"][0]["items"][1]
    assert step["ok"] is False and "card" not in step and chat["cards"] == {}


# ------------------------------------------------------------------ the decision


def test_not_now_begins_nothing_and_stays(lab):
    chat, card = lab.card("episodes_generate", MAKE)
    assert lab.decide(chat, card, "declined").status_code == 200
    assert lab.decide(chat, card).status_code == 409
    assert lab.jobs() == [] and lab.again(chat, card)["outcome"] == "declined"


def test_the_model_hears_of_it_once_with_the_next_message(lab):
    chat, card = lab.card("episodes_generate", MAKE)
    lab.decide(chat, card)
    time.sleep(0.2)
    assert len(lab.turns()) == 1, "a decision costs nothing"
    lab.ask("and now?", chat["id"])
    after = lab.ask("fine", chat["id"])
    _, second, third = (row["text"] for row in lab.turns())
    [record] = lab.manager.store.list()
    assert "started" in second.split("\n")[0] and record["id"] in second.split("\n")[0]
    assert second.endswith("\nand now?") and third == "fine"
    assert [turn["text"] for turn in after["turns"][1:]] == ["and now?", "fine"]


def test_what_a_broken_turn_did_not_pass_on_is_told_with_the_one_after(lab):
    chat, card = lab.card("episodes_generate", MAKE)
    lab.decide(chat, card, "declined")
    lab.ask("DIE", chat["id"])
    lab.ask("Hello", chat["id"])
    assert "not now" in lab.turns()[-1]["text"]


@pytest.mark.parametrize("tool", ["episodes_generate", "scene_save"])
def test_what_changed_meanwhile_does_not_begin(lab, tool):
    revision = scenefile.revision(OWN)
    arguments = {"name": "desk", "scene": other_scene(), "expected": revision}
    chat, card = lab.card(tool, MAKE if tool == "episodes_generate" else arguments)
    mine = scenefile.validate(other_scene("By a person"))
    lab.store.save("desk", mine, revision)
    assert lab.again(chat, card)["changed"] is True
    reply = lab.decide(chat, card)
    assert (reply.status_code, reply.json()["code"]) == (409, "changed")
    assert lab.jobs() == [] and lab.store.get("desk") == mine
    assert lab.again(chat, card)["outcome"] == "changed"


def test_a_dataset_that_changed_is_seen_on_the_card_of_a_training(lab):
    chat, card = lab.card("propose_training", {"dataset": "pens", "steps": 10, "reason": "x"})
    assert lab.again(chat, card)["changed"] is False
    lab.datasets[0]["episodes"] = 29
    assert lab.again(chat, card)["changed"] is True


def test_a_card_shows_what_is_good_to_know_now(lab, tmp_path):
    """A model that worked when the card was made may have failed in a larger test since."""
    lab.datasets[0] |= {"source": "sim", "episodes": 50, "path": str(tmp_path)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("armlab.assistant.advice.few_episodes", lambda *a, **k: None)
        chat, card = lab.card("propose_training", {"dataset": "pens", "steps": 10, "reason": "x"})
        assert lab.again(chat, card)["warnings"] == []
    (warning,) = lab.again(chat, card)["warnings"]
    assert "50 episodes" in warning and lab.again(chat, card)["changed"] is False


def test_what_cannot_begin_now_can_be_started_later(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    submit = JobManager.submit

    def refuse(*args, **kwargs):
        raise ValueError("Not while an episode is recorded.")

    monkeypatch.setattr(JobManager, "submit", refuse)
    reply = lab.decide(chat, card)
    assert (reply.status_code, reply.json()["code"]) == (409, "refused")
    assert "recorded" in reply.json()["error"] and lab.again(chat, card)["outcome"] is None
    monkeypatch.setattr(JobManager, "submit", submit)
    assert lab.decide(chat, card).status_code == 200


def test_a_card_that_breaks_does_not_close_the_chat(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)

    def broken(*args, **kwargs):
        raise RuntimeError("a fault")

    monkeypatch.setattr("armlab.web.simepisodes.start", broken)
    assert lab.again(chat, card)["changed"] is False
    assert lab.decide(chat, card).json()["code"] == "refused"
    assert lab.again(chat, card)["outcome"] is None


def test_two_presses_at_once_begin_one(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    submit, codes = JobManager.submit, []

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return submit(*args, **kwargs)

    monkeypatch.setattr(JobManager, "submit", slow)
    monkeypatch.setattr("armlab.assistant.episodes.ACTIVE", ())  # nothing else holds it back

    def press():
        with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as client:
            path = f"/api/chat/{chat['id']}/cards/{card['id']}"
            codes.append(
                client.post(path, headers=lab.tab, json={"outcome": "started"}).status_code
            )

    threads = [threading.Thread(target=press) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(codes) == [200, 409, 409] and len(lab.jobs()) == 1


def full(*args, **kwargs):
    raise OSError(28, "No space left on device")


def test_a_press_that_cannot_be_noted_begins_nothing(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    with monkeypatch.context() as patch:
        patch.setattr(lab.assistant.room.chats, "decided", full)
        assert lab.decide(chat, card).status_code == 500
    assert lab.jobs() == []
    assert lab.decide(chat, card).status_code == 200


def test_what_began_just_before_the_agent_ended_does_not_begin_again(lab, monkeypatch):
    """Which job it was did not reach the disk; that it was pressed did, before anything began."""
    chat, card = lab.card("episodes_generate", MAKE)
    monkeypatch.setattr("armlab.assistant.episodes.ACTIVE", ())  # nothing else holds it back
    decided = lab.assistant.room.chats.decided

    def once(*args, **kwargs):
        monkeypatch.setattr(lab.assistant.room.chats, "decided", full)
        return decided(*args, **kwargs)

    monkeypatch.setattr(lab.assistant.room.chats, "decided", once)
    done = lab.decide(chat, card)
    assert done.status_code == 200 and done.json()["card"]["job"], "the person sees that it began"
    monkeypatch.setattr(lab.assistant.room.chats, "decided", decided)
    assert lab.again(chat, card)["outcome"] == "starting"
    assert lab.decide(chat, card).status_code == 409 and len(lab.jobs()) == 1
    lab.ask("Hello", chat["id"])
    assert "arm-lab:" not in lab.turns()[-1]["text"], "nobody knows how it went"


def test_a_card_that_another_agent_decided_meanwhile_is_not_decided_again(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    chats = lab.assistant.room.chats
    ours, theirs = chats.decided, Chats(chats.folder)

    def later(*args, **kwargs):
        theirs.decided(chat["id"], card["id"], "starting")
        return ours(*args, **kwargs)

    monkeypatch.setattr(chats, "decided", later)
    assert lab.decide(chat, card, "declined").json()["code"] == "decided"
    assert lab.again(chat, card)["outcome"] == "starting"


def test_a_card_that_surely_did_not_begin_is_open_in_the_answer_that_goes_on(lab, monkeypatch):
    asked = f"THEN episodes_generate {json.dumps(MAKE)}"
    chat = {"id": lab.say(asked).json()["chat"]}
    until = time.monotonic() + 5
    while not (cards := lab.now()["turn"]["cards"]) and time.monotonic() < until:
        time.sleep(0.02)
    [card] = cards.values()

    async def refused(self, card, name):
        return Outcome({"ok": False, "error": "An arm is connected."}, "")

    monkeypatch.setattr(Registry, "approved", refused)
    assert lab.decide(chat, card).json()["code"] == "refused"
    assert lab.now()["turn"]["cards"][card["id"]]["outcome"] is None
    lab.post("/api/chat/stop")
    lab.until_done()


def test_a_card_that_is_taken_back_while_it_is_pressed_begins_nothing(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    compared = rooms.Room._has_changed

    async def then_gone(self, found):
        answer = await compared(self, found)
        self.chats.taken_back(chat["id"], card["id"])
        return answer

    monkeypatch.setattr(rooms.Room, "_has_changed", then_gone)
    assert lab.decide(chat, card).status_code == 409
    assert lab.jobs() == []


def test_a_job_that_was_written_before_it_failed_is_not_begun_again(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    monkeypatch.setattr("armlab.assistant.episodes.ACTIVE", ())
    monkeypatch.setattr(JobManager, "_spawn", full)
    reply = lab.decide(chat, card)
    assert (reply.status_code, reply.json()["code"]) == (409, "unsure")
    assert "Activity" in reply.json()["error"] and len(lab.jobs()) == 1
    assert lab.again(chat, card)["outcome"] == "starting"
    assert lab.decide(chat, card).json()["code"] == "decided" and len(lab.jobs()) == 1


@pytest.mark.parametrize("tool", ["episodes_generate", "model_exam", "scene_save"])
def test_what_changes_in_the_last_moment_does_not_begin(lab, tool, monkeypatch):
    """After the card was compared with how things are, and before the job has its scene."""
    install_model(M1)
    revision = scenefile.revision(OWN)
    arguments = {
        "episodes_generate": MAKE,
        "model_exam": {"models": [M1], "scene": "desk", "places": 15},
        "scene_save": {"name": "desk", "scene": other_scene(), "expected": revision},
    }[tool]
    chat, card = lab.card(tool, arguments)
    mine, compared = scenefile.validate(other_scene("By a person")), rooms.Room._has_changed

    async def then_changed(self, found):
        answer = await compared(self, found)
        if lab.store.get("desk") == OWN:
            lab.store.save("desk", mine, revision)
        return answer

    monkeypatch.setattr(rooms.Room, "_has_changed", then_changed)
    reply = lab.decide(chat, card)
    assert (reply.status_code, reply.json()["code"]) == (409, "changed")
    assert lab.jobs() == [] and lab.store.get("desk") == mine
    assert lab.again(chat, card)["outcome"] == "changed"


@pytest.mark.parametrize("tool", ["episodes_generate", "model_exam"])
def test_a_gripper_that_was_turned_is_another_job(lab, tool, monkeypatch):
    install_model(M1)
    exam = {"models": [M1], "scene": "desk", "places": 15}
    chat, card = lab.card(tool, MAKE if tool == "episodes_generate" else exam)
    assert lab.again(chat, card)["changed"] is False
    monkeypatch.setattr("armlab.sim.settings.load", lambda *_: {"gripper_turn": 90})
    assert lab.again(chat, card)["changed"] is True
    assert lab.decide(chat, card).json()["code"] == "changed" and lab.jobs() == []


def test_a_chat_is_not_deleted_while_its_card_begins(lab, monkeypatch):
    chat, card = lab.card("episodes_generate", MAKE)
    submit, began, go_on, codes = JobManager.submit, threading.Event(), threading.Event(), []

    def slow(*args, **kwargs):
        began.set()
        go_on.wait(5)
        return submit(*args, **kwargs)

    monkeypatch.setattr(JobManager, "submit", slow)

    def press():
        with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as client:
            path = f"/api/chat/{chat['id']}/cards/{card['id']}"
            codes.append(client.post(path, headers=lab.tab, json={"outcome": "started"}))

    thread = threading.Thread(target=press)
    thread.start()
    assert began.wait(5)
    refused = lab.post(f"/api/chat/{chat['id']}/delete")
    go_on.set()
    thread.join(10)
    assert refused.status_code == 409 and codes[0].status_code == 200, codes[0].text
    assert lab.again(chat, card)["outcome"] == "started"
    assert lab.post(f"/api/chat/{chat['id']}/delete").status_code == 200


def test_only_the_tab_in_control_decides_and_never_the_assistant(lab):
    chat, card = lab.card("episodes_generate", MAKE)
    assert lab.decide(chat, card, tab=lab._tab()).status_code == 403
    [start] = lab.seen("start")
    path = f"{lab.url}/api/chat/{chat['id']}/cards/{card['id']}"
    headers = {"Authorization": f"Bearer {start['agent_key']}"}
    reply = httpx.post(path, headers=headers, json={"outcome": "started"}, trust_env=False)
    assert reply.status_code in (401, 403) and lab.jobs() == []


@pytest.mark.parametrize("outcome", ["changed", "", None, 1])
def test_only_two_answers_are_known(lab, outcome):
    chat, card = lab.card("episodes_generate", MAKE)
    assert lab.decide(chat, card, outcome).status_code == 400
    assert lab.decide(chat, {"id": "000000000000"}).status_code == 404
    assert lab.decide({"id": "000000000000"}, card).status_code == 404


def test_a_card_can_be_started_while_the_assistant_still_talks(lab):
    asked = f"THEN episodes_generate {json.dumps(MAKE)}"
    chat = {"id": lab.say(asked).json()["chat"]}
    until = time.monotonic() + 5
    while not (cards := lab.now()["turn"]["cards"]) and time.monotonic() < until:
        time.sleep(0.02)
    [card] = cards.values()
    assert lab.decide(chat, card).status_code == 200
    now = lab.now()
    assert now["turn"]["cards"][card["id"]]["outcome"] == "started"
    assert now["changes"][chat["id"]] == 1
    lab.post("/api/chat/stop")
    lab.until_done()
    assert lab.again(chat, card)["outcome"] == "started"
    lab.ask("Hello", chat["id"])
    assert "started" in lab.turns()[-1]["text"]


def test_a_stopped_turn_leaves_no_card(lab, monkeypatch):
    began, go_on = threading.Event(), threading.Event()
    real = lab.assistant.registry.tools["episodes_generate"].card

    def slow(args):
        began.set()
        go_on.wait(5)
        return real(args)

    tool = lab.assistant.registry.tools["episodes_generate"]
    object.__setattr__(tool, "card", slow)
    chat = lab.say(f"CALL episodes_generate {json.dumps(MAKE)}").json()["chat"]
    assert began.wait(5)
    lab.post("/api/chat/stop")
    go_on.set()
    lab.until_done()
    assert lab.get(f"/api/chat/{chat}").json()["cards"] == {}


def test_a_card_that_is_written_while_the_person_stops_is_taken_back(lab, monkeypatch):
    chats, began, go_on = lab.assistant.room.chats, threading.Event(), threading.Event()
    asked = chats.asked

    def slow(*args):
        asked(*args)
        began.set()
        go_on.wait(5)

    monkeypatch.setattr(chats, "asked", slow)
    chat = lab.say(f"CALL episodes_generate {json.dumps(MAKE)}").json()["chat"]
    assert began.wait(5)
    lab.post("/api/chat/stop")
    go_on.set()
    lab.until_done()
    assert lab.get(f"/api/chat/{chat}").json()["cards"] == {}


# ------------------------------------------------------------------ may the arm move?


class Arm:
    """What the snapshot says of the simulated arm, and a tool that moves it."""

    def __init__(self, lab):
        self.lab, self.allowed, self.moved = lab, False, 0
        self.sim, self.state = True, State.IDLE
        lab.worker.snapshot = self.snapshot

        async def wave(args):
            self.moved += 1
            return Answer({"waved": True})

        lab.assistant.registry.tools["wave"] = Tool("wave", "", NoArgs, "act", wave, moves=True)

    def snapshot(self):
        allowed = AssistantStatus(allowed=self.allowed)
        return StatusSnapshot(state=self.state, hz=60.0, assistant=allowed)

    def until_asked(self):
        until = time.monotonic() + 5
        while (now := self.lab.now())["turn"] and not now["turn"]["question"]:
            assert time.monotonic() < until
            time.sleep(0.02)
        return now["turn"]["question"]


@pytest.fixture
def arm(lab, monkeypatch):
    made = Arm(lab)
    monkeypatch.setattr(
        AgentRuntime, "sim", property(lambda _: made.sim, lambda *_: None), raising=False
    )
    return made


def test_the_panel_asks_before_the_arm_moves_and_goes_on(lab, arm):
    chat = lab.say("CALL wave {}").json()["chat"]
    assert arm.until_asked() == {"kind": "move", "tool": "wave"}
    assert arm.moved == 0
    arm.allowed = True
    lab.until_done()
    assert arm.moved == 1
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["items"][1]["ok"] is True


@pytest.mark.parametrize(
    ("ended", "stops", "how"),
    [("estop", 0, "cancelled"), ("stop", 1, "cancelled"), ("problem", 0, "done")],
)
def test_a_movement_that_did_not_end_well_is_not_shown_as_done(
    lab, arm, monkeypatch, ended, stops, how
):
    """And when a person ended it, the assistant does not go on: not even with one more sentence."""
    monkeypatch.setattr(rooms, "LOOK_S", 0.5)  # nobody looks in between

    async def wave(args):
        if stops:
            lab.person_stops()
        return Answer({"ended": ended, "why": "It was ended.", "next": "Ask."})

    lab.assistant.registry.tools["wave"] = Tool("wave", "", NoArgs, "act", wave)
    chat = lab.say("CALL wave {}").json()["chat"]
    lab.until_done(3)
    [turn] = lab.get(f"/api/chat/{chat}").json()["turns"]
    [step] = [item for item in turn["items"] if item["kind"] == "step"]
    assert turn["how"] == how
    assert step["ok"] is False and step["came"] == "It was ended."


def test_not_now_ends_the_tool_and_not_the_turn(lab, arm):
    chat = lab.say("CALL wave {}").json()["chat"]
    arm.until_asked()
    assert lab.post("/api/chat/answer", answer="yes").status_code == 400
    assert lab.post("/api/chat/answer", tab=lab._tab(), answer="not_now").status_code == 403
    assert lab.post("/api/chat/answer", answer="not_now").status_code == 200
    lab.until_done()
    [turn] = lab.get(f"/api/chat/{chat}").json()["turns"]
    assert turn["how"] == "done" and turn["items"][1]["ok"] is False and arm.moved == 0
    assert lab.post("/api/chat/answer", answer="not_now").status_code == 409


def test_stop_ends_the_question(lab, arm):
    lab.say("CALL wave {}")
    arm.until_asked()
    lab.post("/api/chat/stop")
    lab.until_done(8)
    arm.allowed = True
    time.sleep(0.3)
    assert arm.moved == 0


def test_a_question_does_not_wait_for_ever(lab, arm, monkeypatch):
    monkeypatch.setattr(rooms, "ANSWER_S", 0.3)
    [turn] = lab.ask("CALL wave {}")["turns"]
    assert turn["how"] == "done" and turn["items"][1]["ok"] is False and arm.moved == 0


@pytest.mark.parametrize("why", ["real", "off", "locked", "allowed"])
def test_nobody_is_asked_when_it_would_not_help(lab, arm, why):
    arm.sim = why != "real"
    arm.state = {"off": State.DISCONNECTED, "locked": State.ESTOP}.get(why, State.IDLE)
    arm.allowed = why == "allowed"
    lab.ask("CALL wave {}")
    assert arm.moved == 1, "the tool itself says why it cannot"


def test_what_can_connect_the_arm_is_asked_about_before_it_is_connected(lab, arm):
    tools = lab.assistant.registry.tools
    tools["wave"] = dataclasses.replace(tools["wave"], connects=True)
    arm.state = State.DISCONNECTED
    lab.say("CALL wave {}")
    assert arm.until_asked() == {"kind": "move", "tool": "wave"}
    arm.allowed = True
    lab.until_done()
    assert arm.moved == 1


def test_temporary_scene_tools_can_begin_disconnected(lab, arm):
    tools = lab.assistant.registry.tools
    assert tools["sim_try_scene"].connects and tools["sim_put_back"].connects
    arm.state = State.DISCONNECTED
    for name in ("sim_try_scene", "sim_put_back"):
        assert lab.assistant._permission_is_missing(tools[name])


def test_an_ai_app_is_not_made_to_wait(lab, arm):
    _, secret = lab.assistant.keys.make("Claude", "act")
    headers, body = {"Authorization": f"Bearer {secret}"}, {"name": "wave", "arguments": {}}
    began = time.monotonic()
    httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body, trust_env=False)
    assert time.monotonic() - began < 2 and arm.moved == 1


def test_the_training_says_which_card_it_is_of(lab, paid):
    """So that it is found again when the agent ends before the card says so."""
    chat, card = of_pens(lab)
    assert pay(lab, chat, card).status_code == 202
    assert paid.cards == [card["id"]]

"""The chat of the panel, through its addresses, with a process that stands in for the assistant."""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from armlab import jobs, oscompat
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import room as rooms
from armlab.assistant import setup, status
from armlab.assistant.process import Process
from armlab.assistant.registry import Answer, NoArgs, Tool, ToolError
from armlab.jobs.manager import JobManager
from armlab.protocol import State, StatusSnapshot
from armlab.web.app import create_app
from armlab.web.sessions import BROWSER_HEADER, SUBPROTOCOL, TAB_HEADER, PanelSessions
from tests.test_web_app import FakeWorker

FAKE = Path(__file__).parent / "fake_assistant.py"
KEY = "sk-ant-api03-secret"


class Worker(FakeWorker):
    stops = 0

    def snapshot(self):
        return StatusSnapshot(state=State.IDLE, hz=60.0, stops=self.stops)

    def request_stop(self, cmd_id, *, person=True):
        self.stops += 1
        return super().request_stop(cmd_id, person=person)


class Lab:
    """An agent on a real port, because the assistant is another process."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.worker, self.sessions = Worker(), PanelSessions()
        self.manager = JobManager()
        self.runtime = AgentRuntime(self.worker)
        self.app = create_app(self.runtime, sessions=self.sessions, jobs=self.manager)
        self.assistant = self.app.state.assistant
        self.server = uvicorn.Server(uvicorn.Config(self.app, port=0, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.panel = httpx.Client(base_url=self.url, timeout=20, trust_env=False)
        self.tab = self._tab()
        # Control needs a socket that is open; which one it is was tested elsewhere.
        tab = next(iter(self.sessions.tabs.values()))
        tab.sockets, self.sessions.operator = 1, tab

    def _tab(self) -> dict[str, str]:
        host = self.url.removeprefix("http://")
        proof = getattr(self, "proof", "")
        ticket = None if proof else self.sessions.issue(host)
        headers = {"Origin": self.url, BROWSER_HEADER: proof}
        made = self.panel.post("/api/session", json={"ticket": ticket}, headers=headers)
        assert made.status_code == 200, made.text
        self.proof = made.json()["proof"]
        return {TAB_HEADER: made.json()["tab"], "Origin": self.url}

    def get(self, path, **more):
        return self.panel.get(path, headers=self.tab, **more)

    def post(self, path, tab=None, **body):
        return self.panel.post(path, headers=tab or self.tab, json=body)

    def say(self, text, chat=None):
        return self.post("/api/chat/message", text=text, chat=chat)

    def now(self):
        return self.get("/api/chat").json()

    def person_stops(self):
        """As the Stop of the panel does. Also from inside of a tool."""
        self.runtime.request_stop("person")

    def until_done(self, seconds=10):
        until = time.monotonic() + seconds
        while (now := self.now())["turn"] is not None:
            assert time.monotonic() < until, now
            time.sleep(0.02)
        return now

    def ask(self, text, chat=None):
        said = self.say(text, chat)
        assert said.status_code == 200, said.text
        self.until_done()
        return self.get(f"/api/chat/{said.json()['chat']}").json()

    def seen(self, what):
        lines = (self.folder / "seen.jsonl").read_text().splitlines()
        return [row[what] for row in map(json.loads, lines) if what in row]

    def turns(self):
        return [line for line in self.seen("got") if line["type"] == "turn"]

    def close(self):
        self.panel.close()
        self.server.should_exit = True
        self.thread.join(10)
        assert not self.thread.is_alive()


@pytest.fixture
def place(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("HF_TOKEN", "hf_secret")
    command = [sys.executable, str(FAKE), str(tmp_path / "x")]
    monkeypatch.setattr(setup, "command", lambda: command)
    return tmp_path


@pytest.fixture
def lab(place):
    made = Lab(place)
    yield made
    made.close()


def test_a_message_is_answered_and_kept(lab):
    chat = lab.ask("Hello there")
    [turn] = chat["turns"]
    assert (turn["text"], turn["how"]) == ("Hello there", "done")
    assert turn["items"] == [{"kind": "text", "text": "Hello ğ."}]
    assert "messages" not in chat and "system" not in chat
    assert [row["title"] for row in lab.get("/api/chat/list").json()["chats"]] == ["Hello there"]
    # 1000 in, 100,000 read from the cache, 1000 kept, 1000 out, with the prices of Opus 5.6.
    assert lab.now()["month"]["used"] == pytest.approx(0.004 + 0.02 + 0.005 + 0.02)


def test_the_next_message_brings_the_whole_chat_with_its_first_rules(lab):
    first = lab.ask("one")
    lab.ask("two", first["id"])
    before, after = lab.turns()
    assert before["messages"] == [] and [len(m["content"]) for m in after["messages"]] == [1, 1]
    assert (before["system"], before["tools"]) == (after["system"], after["tools"])
    assert before["tools"][0].keys() == {"name", "description", "input_schema"}
    assert before["limits"] == {"steps": 12}
    assert len(lab.seen("start")) == 1, "one process serves them all"


def test_the_process_gets_the_two_keys_and_nothing_else_that_is_secret(lab):
    lab.ask("Hello")
    [start], [env] = lab.seen("start"), lab.seen("env")
    assert (start["key"], start["agent_url"]) == (KEY, lab.url)
    assert not {"HF_TOKEN", "ANTHROPIC_API_KEY"} & set(env)
    told = lab.panel.get("/api/chat", headers=lab.tab).text + str(lab.get("/api/chat/list").json())
    kept = "".join(f.read_text() for f in (lab.folder / "state").rglob("*") if f.is_file())
    for secret in (KEY, "hf_secret", start["agent_key"]):
        assert secret not in told + kept


def test_a_step_is_noted_by_the_agent_itself(lab):
    [turn] = lab.ask("CALL arm_status {}")["turns"]
    text, step, rest = turn["items"]
    assert (text["text"], rest["text"]) == ("I look. ", "Hello ğ.")
    assert (step["kind"], step["tool"], step["ok"], step["asked"]) == (
        "step",
        "arm_status",
        True,
        "{}",
    )
    assert '"state": "IDLE"' in step["came"] and step["s"] >= 0
    calls = lab.get("/api/assistant/calls").json()["calls"]
    assert (calls[0]["key"], calls[0]["tool"]) == ("Panel assistant", "arm_status")


def test_a_tool_that_refuses_is_a_step_that_failed(lab):
    [turn] = lab.ask("CALL no_such_tool {}")["turns"]
    assert turn["items"][1]["ok"] is False and "no tool" in turn["items"][1]["came"]


def test_its_key_works_only_while_a_turn_goes_on(lab):
    lab.ask("Hello")
    [start] = lab.seen("start")
    headers = {"Authorization": f"Bearer {start['agent_key']}"}
    body = {"name": "arm_status", "arguments": {}, "turn": lab.turns()[0]["id"], "seq": 1}
    reply = httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body)
    assert reply.status_code == 409


def test_only_the_tab_in_control_writes_but_every_tab_stops(lab):
    watching = lab._tab()
    chat = lab.say("WAIT").json()["chat"]
    for path in ("message", "settings", f"{chat}/delete"):
        reply = lab.post(f"/api/chat/{path}", tab=watching, text="hello")
        assert reply.status_code == 403, path
    assert lab.panel.get("/api/chat", headers=watching).json()["turn"]["chat"] == chat
    assert lab.post("/api/chat/stop", tab=watching).status_code == 200
    lab.until_done()
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"
    assert lab.worker.calls == [], "the Stop of the chat is not the Stop of the arm"


def test_one_turn_at_a_time(lab):
    chat = lab.say("WAIT").json()["chat"]
    assert lab.say("and this", chat).status_code == 409
    assert lab.post(f"/api/chat/{chat}/delete").status_code == 409
    lab.post("/api/chat/stop")
    lab.until_done()
    assert len(lab.get(f"/api/chat/{chat}").json()["turns"]) == 1


@pytest.mark.parametrize("word", ["stop", " Dur! ", "DURDUR", "halt."])
def test_the_word_stop_stops_the_arm_and_asks_nobody(lab, word):
    chat = lab.say("WAIT").json()["chat"]
    assert lab.say(word, chat).json() == {"ok": True, "stopped": True, "chat": chat}
    assert [name for name, _ in lab.worker.calls] == ["request_stop"]
    lab.until_done()
    assert [turn["text"] for turn in lab.turns()] == ["WAIT"], "the word went to nobody"


@pytest.mark.parametrize("text", ["eğitim neden durdu?", "stop the training", "dur bakalım"])
def test_a_sentence_about_stopping_is_a_question(lab, text):
    lab.ask(text)
    assert lab.worker.calls == [] and lab.turns()[0]["text"] == text


def test_a_stop_of_the_arm_ends_the_turn_too(lab):
    chat = lab.say("WAIT").json()["chat"]
    time.sleep(0.3)
    assert lab.post("/api/stop").status_code == 200
    lab.until_done(3)
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"


def test_the_assistant_may_stop_the_arm_and_go_on_talking(lab):
    [turn] = lab.ask("CALL arm_stop {}")["turns"]
    assert turn["how"] == "done" and lab.worker.stops == 1


@pytest.mark.parametrize("text", ["DIE", "NOISE"])
def test_a_process_that_breaks_ends_the_turn_and_the_next_one_works(lab, text):
    chat = lab.ask(text)
    assert chat["turns"][0]["how"] == "failed"
    old = lab.seen("start")[0]["agent_key"]
    assert lab.assistant.keys.find(old) is None
    # Nobody knows what the request that was under way cost: it counts at its most.
    assert lab.now()["month"]["used"] == pytest.approx(0.25)
    assert lab.ask("Hello", chat["id"])["turns"][1]["how"] == "done"
    assert lab.seen("start")[1]["agent_key"] != old
    assert lab.turns()[-1]["messages"] == []


def test_a_process_that_does_not_listen_is_ended(lab, monkeypatch):
    monkeypatch.setattr(rooms, "CANCEL_S", 0.3)
    chat = lab.say("DEAF").json()["chat"]
    time.sleep(0.2)
    lab.post("/api/chat/stop")
    lab.until_done(3)
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"


def test_nothing_is_asked_when_the_month_is_used_up(lab):
    assert lab.post("/api/chat/settings", monthly_usd=1).status_code == 200
    lab.assistant.room.ledger.allow("earlier", 1.0, 1.0)
    reply = lab.say("Hello")
    assert (reply.status_code, reply.json()["code"]) == (409, "month")
    assert not (lab.folder / "seen.jsonl").exists()
    assert lab.post("/api/chat/settings", monthly_usd=2).status_code == 200
    lab.ask("Hello")


def test_settings_are_checked_and_kept(lab, place):
    wrong = ({"monthly_usd": 0}, {"monthly_usd": 501}, {"model": "gpt-5"}, {"pictures": 1})
    for body in (*wrong, {"monthly_usd": True}, {"key": "sk-x"}):
        assert lab.post("/api/chat/settings", **body).status_code == 400, body
    lab.post("/api/chat/settings", model="claude-sonnet-5-6", pictures=True)
    now = lab.now()
    assert (now["model"], now["pictures"], now["month"]["limit"]) == (
        "claude-sonnet-5-6",
        True,
        10,
    )
    lab.ask("Hello")
    assert lab.seen("start")[0]["model"] == "claude-sonnet-5-6"
    other = Lab(place)
    assert other.now()["model"] == "claude-sonnet-5-6"
    other.close()


def test_a_new_setting_for_pictures_makes_a_new_key(lab):
    lab.ask("Hello")
    lab.post("/api/chat/settings", pictures=True)
    lab.ask("Hello")
    first, second = lab.seen("start")
    assert lab.assistant.keys.find(first["agent_key"]) is None
    assert lab.assistant.keys.find(second["agent_key"]).pictures is True


@pytest.mark.parametrize("text", ["", "  \n", "a\0b", "x" * 20_001, 7, None])
def test_a_message_that_cannot_be_kept_is_refused(lab, text):
    reply = lab.say(text)
    assert reply.status_code == 400 and reply.json()["error"]
    assert lab.get("/api/chat/list").json()["chats"] == []


def test_half_a_letter_is_refused(lab):
    headers = lab.tab | {"content-type": "application/json"}
    reply = lab.panel.post("/api/chat/message", headers=headers, content=b'{"text": "\\ud800"}')
    assert reply.status_code == 400 and lab.get("/api/chat/list").json()["chats"] == []


@pytest.mark.parametrize("chat", ["abcdefabcdef", "../keys", 5])
def test_a_chat_that_is_not_there(lab, chat):
    assert lab.say("Hello", chat).status_code == 404
    assert lab.get(f"/api/chat/{chat}").status_code == 404


def test_without_the_assistant_or_a_key_the_panel_says_which(lab, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert lab.now()["setup"] == "no_key"
    assert (lab.say("Hello").status_code, lab.say("Hello").json()["code"]) == (409, "no_key")
    monkeypatch.setattr(setup, "command", lambda: None)
    assert lab.now()["setup"] == "not_installed"
    assert lab.say("Hello").json()["code"] == "not_installed"
    assert lab.say("stop").json()["stopped"] is True, "Stop needs neither"


def test_a_chat_of_another_arm_lab_can_only_be_read(lab):
    chat = lab.ask("Hello")["id"]
    lab.assistant.registry.tools["new"] = Tool("new", "", NoArgs, "look", lambda a: Answer({}))
    reply = lab.say("again", chat)
    assert (reply.status_code, reply.json()["code"]) == (409, "updated")
    lab.ask("Hello")


def test_a_chat_that_is_too_long_can_only_be_read(lab, monkeypatch):
    chat = lab.ask("Hello")["id"]
    monkeypatch.setattr(rooms, "LONGEST_CHAT", 100_000)
    reply = lab.say("again", chat)
    assert (reply.status_code, reply.json()["code"]) == (409, "long")


def test_a_deleted_chat_is_gone(lab):
    chat = lab.ask("Hello")["id"]
    assert lab.post(f"/api/chat/{chat}/delete").status_code == 200
    assert lab.get(f"/api/chat/{chat}").status_code == 404
    assert lab.post(f"/api/chat/{chat}/delete").status_code == 404


def test_the_process_ends_with_the_agent(place):
    lab = Lab(place)
    lab.say("WAIT")
    while not (place / "seen.jsonl").exists() or not lab.seen("got"):
        time.sleep(0.02)
    pid = lab.seen("pid")[0]
    assert oscompat.pid_alive(pid)
    began = time.monotonic()
    lab.close()
    assert time.monotonic() - began < 6
    until = time.monotonic() + 3
    while oscompat.pid_alive(pid) and time.monotonic() < until:
        time.sleep(0.05)
    assert not oscompat.pid_alive(pid)
    again = Lab(place)
    row = again.get("/api/chat/list").json()["chats"][0]
    assert again.get(f"/api/chat/{row['id']}").json()["turns"][0]["how"] in ("cancelled", "failed")
    again.close()


def test_a_key_that_the_provider_refuses_is_told(lab):
    assert lab.ask("KEY")["turns"][0]["how"] == "key"
    assert lab.now()["month"]["used"] == 0


def test_the_socket_sends_the_whole_turn_whenever_it_changes(place):
    """With a client that has no real port: only what the socket says is looked at."""
    worker = Worker()
    app = create_app(worker, sessions=None, jobs=JobManager())
    with TestClient(app, base_url="http://127.0.0.1:8123") as client:
        headers = {"Origin": "http://127.0.0.1:8123"}
        with client.websocket_connect("ws://127.0.0.1:8123/ws/chat", headers=headers) as socket:
            assert socket.receive_json()["turn"] is None
            reply = client.post("/api/chat/message", json={"text": "WAIT"}, headers=headers)
            chat = reply.json()["chat"]
            while not (now := socket.receive_json())["turn"] or not now["turn"]["items"]:
                pass
            turn = now["turn"]
            assert (turn["chat"], turn["text"], turn["stopping"]) == (chat, "WAIT", False)
            assert turn["items"] == [{"kind": "text", "text": "Working"}]
            client.post("/api/chat/stop", headers=headers)
            while (now := socket.receive_json())["turn"] is not None:
                assert now["turn"]["items"] == turn["items"]
            about = {"chat": chat, "turn": turn["id"], "how": "cancelled", "error": None}
            assert now["ended"] == about


@pytest.mark.parametrize("of_the_arm", [False, True])
def test_a_stop_while_the_assistant_still_starts_costs_nothing(lab, monkeypatch, of_the_arm):
    """Also one that comes before the turn has a place in the panel."""
    begin, reading = threading.Event(), threading.Event()
    real = lab.assistant.room.chats.create

    def slow(**about):
        reading.set()
        begin.wait(5)
        return real(**about)

    monkeypatch.setattr(lab.assistant.room.chats, "create", slow)
    said = []
    thread = threading.Thread(target=lambda: said.append(lab.say("Hello")))
    thread.start()
    assert reading.wait(5)
    stopper = httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False)
    stopper.post("/api/stop" if of_the_arm else "/api/chat/stop", headers=lab.tab)
    begin.set()
    thread.join(10)
    lab.until_done()
    [turn] = lab.get(f"/api/chat/{said[0].json()['chat']}").json()["turns"]
    assert turn["how"] == "cancelled" and lab.now()["month"]["used"] == 0
    lines = lab.seen("got") if (lab.folder / "seen.jsonl").exists() else []
    assert "turn" not in [line["type"] for line in lines]


def test_only_an_address_of_this_computer_can_stand_in_for_the_provider(monkeypatch):
    monkeypatch.delenv("ARMLAB_ASSISTANT_URL", raising=False)
    assert setup.provider_url() is None
    monkeypatch.setenv("ARMLAB_ASSISTANT_URL", "http://127.0.0.1:9000")
    assert setup.provider_url() == "http://127.0.0.1:9000"
    for url in ("https://api.example.com", "http://127.0.0.1.example.com", "http://x@[::1]:1", "x"):
        monkeypatch.setenv("ARMLAB_ASSISTANT_URL", url)
        assert setup.provider_url() is None, url


def test_a_stranger_gets_no_socket(lab):
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    with pytest.raises(InvalidStatus):
        connect(lab.url.replace("http", "ws") + "/ws/chat", origin=lab.url)
    host = lab.url.removeprefix("http://")
    cookies = "; ".join(f"{c.name}={c.value}" for c in lab.panel.cookies.jar)
    with connect(
        f"ws://{host}/ws/chat",
        origin=lab.url,
        subprotocols=[SUBPROTOCOL, lab.tab[TAB_HEADER]],
        additional_headers={"Cookie": cookies},
    ) as socket:
        assert json.loads(socket.recv(timeout=5))["setup"] == "ready"
    assert os.environ["ANTHROPIC_API_KEY"] == KEY


# ------------------------------------------------------------------ what it costs


def test_no_request_goes_before_it_is_noted(lab, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("armlab.assistant.spending.append_line", full)
    lab.say("Hello")
    lab.until_done()
    [answer] = lab.seen("allowed")
    assert (answer["ok"], answer["why"]) == (False, "disk")


def test_a_request_that_would_pass_the_month_is_not_allowed(lab):
    lab.post("/api/chat/settings", monthly_usd=1)
    [turn] = lab.ask("PAY 1.5")["turns"]
    assert (turn["how"], turn["error"]) == ("limit", "month")
    assert lab.now()["month"]["used"] == 0


def test_a_limit_that_is_lowered_counts_for_the_turn_that_goes_on(lab, monkeypatch):
    allow, lowered = lab.assistant.room.ledger.allow, []

    def later(name, usd, limit):
        lowered.append(limit)
        return allow(name, usd, limit)

    monkeypatch.setattr(lab.assistant.room.ledger, "allow", later)
    lab.ask("Hello")
    lab.post("/api/chat/settings", monthly_usd=3)
    lab.ask("Hello")
    assert lowered == [10, 3]


@pytest.mark.parametrize("lie", ["again", "huge", "unasked", "secret"])
def test_a_process_that_reports_nonsense_is_ended(lab, lie, caplog):
    [turn] = lab.ask(f"LIE {lie}")["turns"]
    assert turn["how"] == "failed"
    assert lab.now()["month"]["used"] == pytest.approx(0.25), "the most stays"
    assert lab.seen("start")[0]["agent_key"] not in caplog.text
    assert lab.ask("Hello")["turns"][0]["how"] == "done"


def test_a_key_in_a_message_goes_nowhere(lab):
    """Not to the disk, not to the provider and not back into the panel."""
    keys = ["hf_" + "a1" * 17, "sk-ant-api03-" + "b2" * 20, "armlab_" + "c" * 43]
    chat = lab.ask(f"{keys[0]} is my token, also {keys[1]} and {keys[2]}.")
    assert chat["turns"][0]["text"] == "hf_*** is my token, also sk-*** and armlab_***."
    kept = "".join(f.read_text() for f in (lab.folder / "state").rglob("*") if f.is_file())
    everywhere = json.dumps([lab.turns(), chat]) + kept + lab.get("/api/chat/list").text
    assert not [key for key in keys if key in everywhere]


@pytest.mark.parametrize("key", ["armlab_{}", "sk-ant-{}"])
def test_a_key_that_looks_like_another_one_inside_goes_as_a_whole(key):
    inside = "hf_" + "a" * 10 + "-" + "b" * 29
    masked = jobs.mask_keys(f"it is {key.format(inside)}!")
    assert masked == f"it is {key.split('_')[0].split('-')[0]}{'_' if '_' in key else '-'}***!"


def test_a_person_reads_why_a_step_failed_without_the_words_for_the_model(lab):
    """Also when the assistant cannot say it any more."""

    async def full(args):
        raise ToolError("The disk is full. Ask dataset_list for the names. Ask them to make room.")

    lab.assistant.registry.tools["no_room"] = Tool("no_room", "", NoArgs, "act", full)
    steps = [i for i in lab.ask("CALL no_room {}")["turns"][0]["items"] if i["kind"] == "step"]
    assert steps[0]["why"] == "The disk is full."
    steps = [
        i for i in lab.ask('CALL arm_stop {"x": 1}')["turns"][0]["items"] if i["kind"] == "step"
    ]
    assert steps[0]["ok"] is False and steps[0]["why"] == ""


def test_a_person_reads_what_to_do_when_the_arm_may_not_have_stopped(lab, monkeypatch):
    """The words must stand in the panel: the assistant may be gone before it can say them."""
    monkeypatch.setattr(status, "STOP_S", 0.05)
    monkeypatch.setattr(lab.runtime, "request_stop", lambda *a, **k: Future())
    steps = [i for i in lab.ask("CALL arm_stop {}")["turns"][0]["items"] if i["kind"] == "step"]
    assert steps[0]["ok"] is False
    assert "did not confirm the stop" in steps[0]["why"]
    assert "E-STOP" in steps[0]["why"] and "cut the power" in steps[0]["why"]


@pytest.mark.parametrize(
    "text", ["Teach it a basic pick and place", "What does token: mean in the settings?"]
)
def test_a_message_without_a_key_goes_as_it_was_written(lab, text):
    assert lab.ask(text)["turns"][0]["text"] == text


def test_a_provider_that_repeats_the_key_does_not_put_it_into_the_chat(lab):
    [turn] = lab.ask("ECHO")["turns"]
    assert turn["how"] == "provider" and "are wrong" in turn["error"]
    [start] = lab.seen("start")
    kept = "".join(f.read_text() for f in (lab.folder / "state").rglob("*") if f.is_file())
    for secret in (KEY, start["agent_key"]):
        assert secret not in json.dumps(turn) + lab.get("/api/chat").text + kept


# ------------------------------------------------------------------ nobody waits for the disk


def test_stop_does_not_wait_while_the_disk_is_slow(lab, monkeypatch):
    began = threading.Event()

    def slow(*args):
        began.set()
        time.sleep(2)

    monkeypatch.setattr("armlab.assistant.spending.append_line", slow)
    lab.say("Hello")
    assert began.wait(5)
    asked = time.monotonic()
    assert lab.post("/api/estop").status_code == 200
    assert lab.get("/api/chat").status_code == 200
    assert time.monotonic() - asked < 0.5
    lab.until_done()


def test_the_panel_does_not_read_the_key_file_in_the_event_loop(lab, monkeypatch):
    threads, state = [], setup.state

    def noted():
        threads.append(threading.current_thread())
        return state()

    monkeypatch.setattr(setup, "state", noted)
    lab.now()
    lab.ask("Hello")
    assert threads and lab.thread not in threads


# ------------------------------------------------------------------ two things at once


def test_a_message_while_pictures_are_switched_off_does_not_see_them(lab, monkeypatch):
    lab.post("/api/chat/settings", pictures=True)
    lab.ask("Hello")
    writing, go_on = threading.Event(), threading.Event()
    real = oscompat.atomic_write_text

    def slow(*args, **kwargs):
        writing.set()
        go_on.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(oscompat, "atomic_write_text", slow)

    def switch_off():
        with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as client:
            client.post("/api/chat/settings", headers=lab.tab, json={"pictures": False})

    thread = threading.Thread(target=switch_off)
    thread.start()
    assert writing.wait(5)
    said = lab.say("Hello")
    go_on.set()
    thread.join(10)
    lab.until_done()
    assert said.status_code == 409
    lab.ask("Hello")
    newest = lab.seen("start")[-1]["agent_key"]
    assert lab.assistant.keys.find(newest).pictures is False


def test_an_end_that_cannot_be_kept_does_not_block_the_chat(lab, monkeypatch):
    lab.say("HALF")
    now = lab.until_done()
    assert (now["ended"]["how"], now["ended"]["error"]) == ("failed", "unsaved")
    assert lab.ask("Hello")["turns"][0]["how"] == "done"


def test_a_call_of_an_earlier_turn_is_not_carried_out(lab):
    chat = lab.ask("Hello")["id"]
    [first], [start] = lab.turns(), lab.seen("start")
    lab.say("WAIT", chat)
    headers = {"Authorization": f"Bearer {start['agent_key']}"}
    for turn in (first["id"], None):
        body = {"name": "arm_status", "arguments": {}, "turn": turn, "seq": 1}
        reply = httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body)
        assert reply.status_code == 409
    lab.post("/api/chat/stop")
    lab.until_done()


def test_stop_ends_what_moves_even_when_the_process_is_deaf(lab, monkeypatch):
    monkeypatch.setattr(rooms, "CANCEL_S", 3.0)
    began, ended = threading.Event(), []

    async def wave(args):
        began.set()
        try:
            await asyncio.sleep(20)
        finally:
            ended.append(time.monotonic())

    lab.assistant.registry.tools["wave"] = Tool("wave", "", NoArgs, "act", wave, moves=True)
    lab.say("THEN wave {}")
    assert began.wait(5)
    asked = time.monotonic()
    lab.post("/api/chat/stop")
    while not ended and time.monotonic() - asked < 2:
        time.sleep(0.01)
    assert ended and ended[0] - asked < 0.5
    lab.until_done()


def test_a_stop_of_a_person_just_before_the_assistants_own_one_is_done(lab, monkeypatch):
    """Too short for anybody to look in between."""
    monkeypatch.setattr(rooms, "LOOK_S", 0.5)

    async def stop(args):
        lab.person_stops()
        return Answer({})

    tool = Tool("arm_stop", "", NoArgs, "act", stop, unlimited=True)
    lab.assistant.registry.tools["arm_stop"] = tool
    chat = lab.say("THEN arm_stop {}").json()["chat"]
    lab.until_done(3)
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"


def test_a_person_who_stops_together_with_the_assistant_is_heard(lab, monkeypatch):
    """Both stop the arm; only one of the two is the assistant's own."""
    began, go_on = threading.Event(), threading.Event()

    async def stop(args):
        lab.worker.stops += 1
        began.set()
        while not go_on.is_set():
            await asyncio.sleep(0.01)
        return Answer({})

    tool = Tool("arm_stop", "", NoArgs, "act", stop, unlimited=True)
    lab.assistant.registry.tools["arm_stop"] = tool
    chat = lab.say("CALL arm_stop {}").json()["chat"]
    assert began.wait(5)
    lab.person_stops()
    until = time.monotonic() + 2
    while (turn := lab.now()["turn"]) and not turn["stopping"] and time.monotonic() < until:
        time.sleep(0.02)
    go_on.set()
    lab.until_done()
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"


# ------------------------------------------------------------------ what was decided meanwhile


def slow_allow(lab, monkeypatch):
    allow, began, go_on = lab.assistant.room.ledger.allow, threading.Event(), threading.Event()

    def slow(*args):
        began.set()
        go_on.wait(5)
        return allow(*args)

    monkeypatch.setattr(lab.assistant.room.ledger, "allow", slow)
    return began, go_on


def test_a_limit_that_is_lowered_while_a_request_waits_counts_for_it(lab, monkeypatch):
    began, go_on = slow_allow(lab, monkeypatch)
    chat = lab.say("PAY 2").json()["chat"]
    assert began.wait(5)
    assert lab.post("/api/chat/settings", monthly_usd=1).status_code == 200
    go_on.set()
    lab.until_done()
    [turn] = lab.get(f"/api/chat/{chat}").json()["turns"]
    assert (turn["how"], turn["error"]) == ("limit", "month")
    assert lab.now()["month"]["used"] == 0


def test_no_request_is_allowed_after_stop(lab, monkeypatch):
    monkeypatch.setattr(rooms, "CANCEL_S", 1.0)
    began, go_on = slow_allow(lab, monkeypatch)
    lab.say("Hello")
    assert began.wait(5)
    lab.post("/api/chat/stop")
    go_on.set()
    lab.until_done()
    assert lab.seen("allowed") == [] and lab.now()["month"]["used"] == 0


def test_what_still_waits_for_a_thread_does_not_begin_after_stop(lab):
    held, go_on, saved = threading.Event(), threading.Event(), []

    def hold(args):
        held.set()
        go_on.wait(10)
        return Answer({})

    def save(args):
        saved.append(1)
        return Answer({})

    tools = lab.assistant.registry.tools
    tools["hold"] = Tool("hold", "", NoArgs, "act", hold)
    tools["save"] = Tool("save", "", NoArgs, "act", save, read_only=False)
    lab.assistant.registry._threads.total_tokens = 1
    _, secret = lab.assistant.keys.make("App", "act", False)

    def app():
        headers, body = {"Authorization": f"Bearer {secret}"}, {"name": "hold"}
        httpx.post(lab.url + "/api/assistant/call", headers=headers, json=body, timeout=20)

    thread = threading.Thread(target=app)
    thread.start()
    assert held.wait(5)
    lab.say("CALL save {}")
    until = time.monotonic() + 5
    while not any(i["kind"] == "step" for i in lab.now()["turn"]["items"]):
        assert time.monotonic() < until
        time.sleep(0.02)
    time.sleep(0.3)  # it waits for the only thread now
    lab.post("/api/chat/stop")
    time.sleep(0.2)
    go_on.set()
    thread.join(10)
    lab.until_done()
    assert saved == []


def test_a_stop_of_a_person_counts_when_the_assistants_own_one_fails(lab, monkeypatch):
    monkeypatch.setattr(rooms, "LOOK_S", 0.5)

    async def stop(args):
        lab.person_stops()
        raise ToolError("The arm does not answer.")

    tool = Tool("arm_stop", "", NoArgs, "act", stop, unlimited=True)
    lab.assistant.registry.tools["arm_stop"] = tool
    chat = lab.say("THEN arm_stop {}").json()["chat"]
    lab.until_done(3)
    assert lab.get(f"/api/chat/{chat}").json()["turns"][0]["how"] == "cancelled"


def test_the_assistant_goes_on_when_its_own_stop_fails(lab, monkeypatch):
    """It has to say that the arm did not stop. Nobody else stopped anything."""
    monkeypatch.setattr(rooms, "LOOK_S", 0.02)

    async def stop(args):
        lab.worker.stops += 1
        await asyncio.sleep(0.2)
        raise ToolError("The arm does not answer.")

    tool = Tool("arm_stop", "", NoArgs, "act", stop, unlimited=True)
    lab.assistant.registry.tools["arm_stop"] = tool
    assert lab.ask("CALL arm_stop {}")["turns"][0]["how"] == "done"


def test_a_turn_that_is_saved_late_is_told_also_while_another_one_goes_on(lab, monkeypatch):
    monkeypatch.setattr(rooms, "SAVE_S", 0.3)
    chats, go_on = lab.assistant.room.chats, threading.Event()
    ended = chats.ended

    def late(*args, **kwargs):
        go_on.wait(8)
        return ended(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(chats, "ended", late)
        first = lab.say("Hello").json()
        assert lab.until_done(3)["ended"]["error"] == "unsaved"
    assert lab.now()["changes"] == {}
    lab.say("WAIT")
    go_on.set()
    until = time.monotonic() + 5
    while lab.now()["changes"] != {first["chat"]: 1}:
        assert time.monotonic() < until
        time.sleep(0.02)
    lab.post("/api/chat/stop")
    lab.until_done()


def test_the_panel_can_tell_which_turn_is_its_own_message(lab):
    said = lab.post("/api/chat/message", text="WAIT", chat=None, sent="mine-1")
    assert said.status_code == 200 and lab.now()["turn"]["sent"] == "mine-1"
    lab.post("/api/chat/stop")
    lab.until_done()
    for wrong in (5, "x" * 41):
        reply = lab.post("/api/chat/message", text="Hello", chat=None, sent=wrong)
        assert reply.status_code == 400


@pytest.mark.parametrize("what", ["chats.ended", "ledger.settle"])
def test_a_disk_that_hangs_does_not_block_the_chat(lab, monkeypatch, what):
    monkeypatch.setattr(rooms, "SAVE_S", 0.3, raising=False)
    go_on = threading.Event()
    place, name = what.split(".")
    monkeypatch.setattr(
        getattr(lab.assistant.room, place), name, lambda *a, **k: go_on.wait(8) and None
    )
    try:
        lab.say("Hello")
        now = lab.until_done(3)
    finally:
        go_on.set()
    assert (now["ended"]["how"], now["ended"]["error"]) == ("failed", "unsaved")


def test_a_turn_that_is_saved_late_comes_before_the_next_one(lab, monkeypatch):
    """The model's history must be the same each time that it is read."""
    monkeypatch.setattr(rooms, "SAVE_S", 0.3)
    chats, go_on = lab.assistant.room.chats, threading.Event()
    ended = chats.ended

    def late(*args, **kwargs):
        go_on.wait(8)
        return ended(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(chats, "ended", late)
        chat = lab.say("Hello").json()["chat"]
        assert lab.until_done(3)["ended"]["error"] == "unsaved"
    try:
        assert lab.say("Hello again", chat).json()["code"] == "busy"
        assert lab.ask("Hello")["turns"][0]["how"] == "done", "another chat goes on"
    finally:
        go_on.set()
    until = time.monotonic() + 5
    while (said := lab.say("Hello again", chat)).status_code != 200:
        assert time.monotonic() < until, said.text
        time.sleep(0.05)
    lab.until_done()
    assert len(lab.turns()[-1]["messages"]) == 2


def test_the_panel_hears_when_a_turn_was_saved_after_all(lab, monkeypatch):
    monkeypatch.setattr(rooms, "SAVE_S", 0.3)
    chats, go_on = lab.assistant.room.chats, threading.Event()
    ended = chats.ended

    def late(*args, **kwargs):
        go_on.wait(8)
        return ended(*args, **kwargs)

    monkeypatch.setattr(chats, "ended", late)
    chat = lab.say("Hello").json()["chat"]
    assert lab.until_done(3)["ended"]["error"] == "unsaved"
    [turn] = lab.get(f"/api/chat/{chat}").json()["turns"]
    assert turn["over"] is False, "what the panel shows is more than what is here"
    go_on.set()
    until = time.monotonic() + 5
    while lab.now()["ended"]["error"] == "unsaved":
        assert time.monotonic() < until
        time.sleep(0.02)
    [turn] = lab.get(f"/api/chat/{chat}").json()["turns"]
    assert turn["over"] is True and turn["how"] == lab.now()["ended"]["how"] == "done"


def test_a_process_that_nobody_waits_for_any_more_ends(monkeypatch):
    began, go_on, made = threading.Event(), threading.Event(), []
    popen = subprocess.Popen

    def slow(*args, **kwargs):
        began.set()
        go_on.wait(5)
        made.append(popen(*args, **kwargs))
        return made[0]

    monkeypatch.setattr(subprocess, "Popen", slow)

    async def leave():
        command = [sys.executable, "-c", "import time; time.sleep(30)"]
        opening = asyncio.ensure_future(Process(command, {}, print, print).open())
        while not began.is_set():
            await asyncio.sleep(0.01)
        opening.cancel()
        await asyncio.wait({opening})
        go_on.set()

    asyncio.run(leave())
    assert made[0].wait(5) != 0


@pytest.mark.parametrize("path", ["/api/chat/stop", "/api/stop"])
def test_stop_while_resolving_screen_context_costs_nothing(lab, monkeypatch, path):
    entered, resume = threading.Event(), threading.Event()
    real = lab.assistant.room._resolve_about

    def slow(about):
        entered.set()
        assert resume.wait(5)
        return real(about)

    monkeypatch.setattr(lab.assistant.room, "_resolve_about", slow)
    said = []
    thread = threading.Thread(
        target=lambda: said.append(
            lab.post("/api/chat/message", text="Hello", about={"page": "home"})
        )
    )
    thread.start()
    try:
        assert entered.wait(5)
        with httpx.Client(base_url=lab.url, cookies=lab.panel.cookies, trust_env=False) as stopper:
            assert stopper.post(path, headers=lab.tab).status_code == 200
    finally:
        resume.set()
        thread.join(10)
    assert said[0].status_code == 200, said[0].text
    lab.until_done()
    [turn] = lab.get(f"/api/chat/{said[0].json()['chat']}").json()["turns"]
    assert turn["how"] == "cancelled"
    assert lab.now()["month"]["used"] == 0
    lines = lab.seen("got") if (lab.folder / "seen.jsonl").exists() else []
    assert "turn" not in [line["type"] for line in lines]


def test_invalid_screen_context_releases_the_room(lab):
    assert lab.post("/api/chat/message", text="Hello", about={"page": "invalid"}).status_code == 400
    assert lab.ask("Hello")["turns"][0]["how"] == "done"

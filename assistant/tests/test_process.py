"""The whole process as the agent runs it: lines in, lines out, with a provider and an agent that
stand in. Nothing here goes to the internet."""

import base64
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fake_provider
import pytest

TOOLS = [
    {
        "name": name,
        "description": f"About {name}.",
        "input_schema": {
            "additionalProperties": False,
            "properties": {"b": {"type": "string"}, "a": {"default": None, "type": "null"}},
            "type": "object",
        },
    }
    for name in ("scene_list", "arm_status", "slow", "picture", "photo", "refused")
]
PRICES = {"input": 4.0, "cache_read": 0.2, "cache_write": 5.0, "output": 20.0}
PIXEL = base64.b64encode(b"\xff\xd8 a picture").decode()


class Agent(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.calls.append({**body, "key": self.headers["authorization"], "at": self.path})
        name = body["name"]
        if name == "slow":
            self.connection.settimeout(20)
            try:
                if self.connection.recv(1) == b"":  # the assistant closed the connection
                    self.server.left.set()
            except OSError:
                pass
            return
        reply = {"ok": True, "result": {"tool": name, "text": "ğ"}, "link": None, "images": []}
        if name == "picture":
            reply["images"] = [{"mime": "image/jpeg", "data": PIXEL, "label": "First"}]
        if name == "photo":
            data = base64.b64encode(self.server.photo).decode()
            reply["images"] = [{"mime": "image/jpeg", "data": data, "label": "x"}] * 8
        if name == "refused":
            reply = {"ok": False, "error": "Ask the person first."}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Assistant:
    def __init__(self, provider, agent, **start):
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "SYSTEMROOT", "TMPDIR")}
        self.process = subprocess.Popen(
            [sys.executable, "-m", "arm_lab_assistant"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self.lines, self.log = queue.Queue(), []
        self.refuse = None  # why the next request is not paid for; "" leaves it without an answer
        for stream, take in ((self.process.stdout, self._line), (self.process.stderr, self._note)):
            threading.Thread(target=lambda s=stream, t=take: [t(x) for x in s], daemon=True).start()
        self.messages, self.turns = [], 0
        about = {"provider": "anthropic", "model": "claude-opus-5-6", "key": "sk-ant-test"}
        urls = {"base_url": f"http://127.0.0.1:{provider.server_port}"}
        urls["agent_url"] = f"http://127.0.0.1:{agent.server_port}"
        self.send(type="start", **{**about, **urls, "agent_key": "armlab_x", **start})
        assert self.next()["type"] == "ready"

    def _line(self, raw):
        line = json.loads(raw)  # what is not JSON ends the test
        self.lines.put(line)
        if line["type"] == "reserve" and self.refuse != "":
            about = {"id": line["id"], "n": line["n"], "ok": self.refuse is None}
            self.send(type="allow", why=self.refuse, **about)

    def _note(self, raw):
        self.log.append(raw.decode("utf-8", "replace"))

    def send(self, **message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def next(self, timeout=20):
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("".join(self.log)[-3000:]) from None

    def begin(self, text, **limits):
        self.turns += 1
        self.id = f"t{self.turns}"
        limits = {"steps": 12, **limits}
        about = {"system": "You are ğ.", "tools": TOOLS, "messages": self.messages}
        self.send(type="turn", id=self.id, text=text, limits=limits, prices=PRICES, **about)

    def rest(self, until="end"):
        seen = []
        while not seen or seen[-1]["type"] != until:
            seen.append(self.next())
            assert seen[-1]["id"] == self.id
        return seen

    def ask(self, text, **limits):
        self.begin(text, **limits)
        seen = self.rest()
        self.messages = self.messages + seen[-1]["messages"]
        return seen

    def close(self):
        self.process.stdin.close()
        try:
            return self.process.wait(5)
        finally:
            self.process.kill()


def said(seen):
    return "".join(line["delta"] for line in seen if line["type"] == "text")


@pytest.fixture
def provider():
    server = fake_provider.serve()
    yield server
    server.shutdown()


@pytest.fixture
def agent():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
    server.daemon_threads = True
    server.calls, server.left = [], threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def assistant(provider, agent):
    made = Assistant(provider, agent)
    yield made
    made.process.kill()


def test_a_question_uses_tools_and_is_answered(assistant, provider, agent):
    seen = assistant.ask("LOOK")
    assert seen[-1]["how"] == "done"
    assert said(seen) == "I look first.Done: ğüşıöç."
    assert {call["name"] for call in agent.calls} == {"arm_status", "scene_list"}
    assert all(call["key"] == "Bearer armlab_x" for call in agent.calls)
    assert all(call["at"] == "/api/assistant/call" for call in agent.calls)
    assert all(call["turn"] == assistant.id for call in agent.calls)
    results = provider.requests[1]["messages"][-1]["content"]
    assert '"text": "ğ"' in results[0]["content"][0]["text"]


def test_the_order_of_text_and_steps_is_told(assistant, agent):
    seen = assistant.ask("TOOL arm_status")
    order = [line["seq"] for line in seen if line["type"] == "text"]
    assert order == sorted(order)
    step = agent.calls[0]["seq"]
    before = [line["seq"] for line in seen if line["type"] == "text" and "look" in line["delta"]]
    after = [line["seq"] for line in seen if line["type"] == "text" and "Done" in line["delta"]]
    assert before[0] < step < after[0]


def test_the_tools_go_to_the_model_exactly_as_the_agent_gave_them(assistant, provider):
    assistant.ask("hello")
    sent = fake_provider.clean(provider.requests[0])
    assert json.dumps(sent["tools"]) == json.dumps(
        [{k: tool[k] for k in ("name", "description", "input_schema")} for tool in TOOLS]
    )
    assert sent["system"][0]["text"] == "You are ğ."
    assert not {"temperature", "top_p", "top_k", "tool_choice"} & sent.keys()


def test_history_comes_back_letter_by_letter_even_in_a_new_process(provider, agent):
    """The provider that stands in refuses a history in which one letter differs."""
    messages = []
    for text in ("LOOK", "TOOL picture", "TOOL refused", "and now?"):
        one = Assistant(provider, agent)
        one.messages = json.loads(json.dumps(messages, ensure_ascii=False))
        assert one.ask(text)[-1]["how"] == "done", "".join(one.log)
        messages = one.messages
        one.process.kill()
    sent = [fake_provider.clean(request["messages"]) for request in provider.requests]
    for before, after in zip(sent, sent[1:], strict=False):
        assert json.dumps(after[: len(before)]) == json.dumps(before)
    kinds = [b["type"] for m in sent[-1] for b in fake_provider.blocks(m)]
    assert kinds.count("thinking") == 6


def test_a_picture_reaches_the_model_with_its_label(assistant, provider):
    assistant.ask("TOOL picture")
    [result] = provider.requests[1]["messages"][-1]["content"]
    text, label, picture = result["content"]
    assert label["text"] == "First"
    assert (picture["source"]["media_type"], picture["source"]["data"]) == ("image/jpeg", PIXEL)


def test_a_refusal_of_a_tool_is_an_error_that_the_model_reads(assistant, provider):
    assistant.ask("TOOL refused")
    [result] = provider.requests[1]["messages"][-1]["content"]
    assert result["is_error"] and result["content"][0]["text"] == "Ask the person first."


def test_each_request_is_paid_for_before_it_is_sent(assistant):
    seen = [line for line in assistant.ask("LOOK") if line["type"] in ("reserve", "usage")]
    assert [(line["type"], line["n"]) for line in seen] == [
        ("reserve", 1),
        ("usage", 1),
        ("reserve", 2),
        ("usage", 2),
    ]
    for reserve, usage in zip(seen[::2], seen[1::2], strict=True):
        true = sum(PRICES[kind] * usage[kind] for kind in PRICES) / 1e6
        assert 0 < true <= reserve["usd"] < 1


def test_a_request_that_is_not_allowed_does_not_go(assistant, provider):
    assistant.refuse = "month"
    seen = assistant.ask("hello")
    assert (seen[-1]["how"], seen[-1]["error"]) == ("limit", "month")
    assert provider.requests == [] and seen[-1]["messages"] == []
    assistant.refuse = None
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_a_request_waits_for_its_answer_and_stop_does_not(assistant, provider):
    assistant.refuse = ""
    assistant.begin("hello")
    assistant.rest("reserve")
    time.sleep(0.5)
    assert provider.requests == []
    asked = time.monotonic()
    assistant.send(type="cancel", id=assistant.id)
    seen = assistant.rest()
    assert seen[-1]["how"] == "cancelled" and time.monotonic() - asked < 1
    assert [line["output"] for line in seen if line["type"] == "usage"] == [0], "it never went"
    assert provider.requests == []


def test_each_new_try_is_paid_for_and_a_refused_one_costs_nothing(assistant, provider):
    seen = assistant.ask("ONCE429")
    assert seen[-1]["how"] == "done" and len(provider.requests) == 2
    paid = [(line["type"], line["n"]) for line in seen if line["type"] in ("reserve", "usage")]
    assert paid == [("reserve", 1), ("usage", 1), ("reserve", 2), ("usage", 2)]
    assert next(line for line in seen if line["type"] == "usage")["output"] == 0


@pytest.mark.parametrize("text, returned", [("500", 3), ("GATEWAY 502", 0), ("GATEWAY 504", 0)])
def test_only_what_the_provider_itself_refused_costs_nothing(assistant, text, returned):
    seen = assistant.ask(text)
    assert seen[-1]["how"] == "provider"
    kinds = [line["type"] for line in seen]
    assert (kinds.count("reserve"), kinds.count("usage")) == (3, returned)


@pytest.mark.parametrize(
    ("text", "why"),
    [("CREDIT", "money"), ("402", "money"), ("CAP", "money"), ("429", "busy"), ("529", "busy")]
    + [("500", "down"), ("GATEWAY 502", "down"), ("413", "other")],
)
def test_why_the_provider_did_not_answer_is_one_of_a_few_words(assistant, text, why):
    """The panel has a sentence for each. What the provider wrote is for the log."""
    end = assistant.ask(text)[-1]
    assert (end["how"], end["error"]) == ("provider", why)


def test_a_provider_that_is_not_reached_costs_nothing(provider, agent):
    assistant = Assistant(provider, agent, base_url="http://127.0.0.1:9")
    seen = assistant.ask("hello")
    assert (seen[-1]["how"], seen[-1]["error"]) == ("provider", "unreachable")
    paid = [line["type"] for line in seen if line["type"] in ("reserve", "usage")]
    assert paid == ["reserve", "usage"] * 3
    assistant.process.kill()


def test_an_answer_that_breaks_off_stays_paid(assistant, provider):
    seen = assistant.ask("BREAK")
    assert seen[-1]["how"] == "provider"
    assert not [line for line in seen if line["type"] == "usage"]


def test_a_provider_that_sends_elsewhere_is_not_followed(assistant, provider, agent):
    provider.elsewhere = f"http://127.0.0.1:{agent.server_port}/v1/messages"
    end = assistant.ask("MOVED")[-1]
    assert end["how"] == "provider" and agent.calls == []


def test_an_unknown_fault_ends_the_turn_and_not_the_process(provider, agent, tmp_path):
    """A line that is no turn: nothing of it can be known before."""
    assistant = Assistant(provider, agent)
    about = {"system": "x", "tools": TOOLS, "messages": 5, "text": "x", "prices": PRICES}
    assistant.id = "t0"
    assistant.send(type="turn", id="t0", limits={"steps": 3}, **about)
    assert assistant.rest()[-1]["how"] == "failed"
    assert assistant.ask("hello")[-1]["how"] == "done"
    assistant.process.stdin.write(b"no json\n")
    assistant.process.stdin.flush()
    assert assistant.process.wait(5) == 0


def test_too_many_steps_end_the_turn_and_the_chat_goes_on(assistant, provider):
    seen = assistant.ask("LOOP", steps=3)
    assert (seen[-1]["how"], seen[-1]["error"]) == ("limit", "steps")
    assert len(provider.requests) == 3
    assert assistant.ask("hello")[-1]["how"] == "done"


@pytest.mark.parametrize("text", ["LONG", "SILENT"])
def test_stop_while_the_model_answers(assistant, provider, text):
    assistant.begin(text)
    assistant.rest("reserve")
    if text == "LONG":
        assistant.rest("text")
    else:
        time.sleep(0.5)
    asked = time.monotonic()
    assistant.send(type="cancel", id=assistant.id)
    seen = assistant.rest()
    assert seen[-1]["how"] == "cancelled" and time.monotonic() - asked < 1
    assert not [line for line in seen if line["type"] == "usage"]  # what it cost is not known
    assert provider.left.wait(3)
    assistant.messages += seen[-1]["messages"]
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_stop_while_a_tool_works_closes_its_call(assistant, agent):
    assistant.begin("TOOL slow")
    while not agent.calls:
        time.sleep(0.02)
    asked = time.monotonic()
    assistant.send(type="cancel", id=assistant.id)
    seen = assistant.rest()
    assert seen[-1]["how"] == "cancelled" and time.monotonic() - asked < 1
    assert agent.left.wait(1), "the arm goes on until the connection is closed"
    assistant.messages += seen[-1]["messages"]
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_a_cancel_for_an_earlier_turn_does_nothing(assistant):
    assistant.ask("hello")
    assistant.begin("LOOK")
    assistant.send(type="cancel", id="t1")
    assert assistant.rest()[-1]["how"] == "done"


@pytest.mark.parametrize(
    ("text", "how"),
    [("401", "key"), ("REFUSE", "refused"), ("429", "provider"), ("500", "provider")],
)
def test_what_goes_wrong_is_told_apart_and_the_chat_goes_on(assistant, text, how):
    end = assistant.ask(text)[-1]
    assert (end["how"], end["messages"]) == (how, [])
    assert "sk-ant" not in json.dumps(end)
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_a_failure_after_a_step_keeps_what_was_done(assistant, agent):
    end = assistant.ask("LATER500")[-1]
    assert end["how"] == "provider" and len(agent.calls) == 1 and len(end["messages"]) == 3
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_an_answer_that_is_too_long_is_told_and_the_chat_goes_on(assistant):
    end = assistant.ask("CUT")[-1]
    assert (end["how"], end["error"]) == ("limit", "length")
    assert assistant.ask("hello")[-1]["how"] == "done"


def test_a_changed_history_is_an_error_and_never_hidden(assistant, provider):
    assistant.ask("hello")
    assistant.messages[0]["content"][0]["text"] += "!"
    assert assistant.ask("again")[-1]["how"] == "history"
    assert "drop_block" not in json.dumps(provider.requests[-1].get("thinking") or {})


def test_it_ends_with_the_agent_also_in_the_middle_of_an_answer(assistant):
    assistant.begin("LONG")
    assistant.rest("text")
    began = time.monotonic()
    assert assistant.close() == 0 and time.monotonic() - began < 3


@pytest.mark.skipif(sys.platform == "win32", reason="there it has no console that sends Ctrl-C")
def test_a_ctrl_c_in_the_terminal_of_the_agent_leaves_the_end_to_the_agent(assistant):
    """The terminal sends it to both. The agent parks the arm first and then ends this one."""
    assistant.process.send_signal(signal.SIGINT)
    assert assistant.ask("hi")[-1]["how"] == "done"
    assert assistant.close() == 0
    assert assistant.log == []


def test_when_the_agent_does_not_answer_the_model_is_told(provider, agent):
    assistant = Assistant(provider, agent, agent_url="http://127.0.0.1:9")
    assert assistant.ask("TOOL arm_status")[-1]["how"] == "done"
    [result] = provider.requests[1]["messages"][-1]["content"]
    assert result["is_error"] and "did not answer" in result["content"][0]["text"]
    assistant.process.kill()


def test_it_connects_only_to_the_provider_and_the_agent(provider, agent, tmp_path):
    seen = tmp_path / "seen"
    code = (
        "import sys\n"
        f"out = open({str(seen)!r}, 'a', buffering=1)\n"
        "def look(event, args):\n"
        "    if event == 'socket.getaddrinfo': out.write(f'name {args[0]}\\n')\n"
        "    if event == 'socket.connect' and isinstance(args[1], tuple):\n"
        # Windows makes a pair of sockets out of a connection to itself
        "        if 'socketpair' not in sys._getframe(1).f_code.co_name: place(args[1])\n"
        "def place(address): out.write(f'{address[0]}:{address[1]}\\n')\n"
        "sys.addaudithook(look)\n"
        "if sys.platform == 'win32':\n"  # there asyncio connects without that event
        "    from asyncio.windows_events import IocpProactor\n"
        "    connect = IocpProactor.connect\n"
        "    def noted(self, conn, address): place(address); return connect(self, conn, address)\n"
        "    IocpProactor.connect = noted\n"
    )
    (tmp_path / "sitecustomize.py").write_text(code)
    old = os.environ.get("PYTHONPATH")
    import unittest.mock

    real = subprocess.Popen

    def popen(command, **options):
        options["env"] = {**options["env"], "PYTHONPATH": str(tmp_path)}
        return real(command, **options)

    with unittest.mock.patch("subprocess.Popen", popen):
        assistant = Assistant(provider, agent)
    assert os.environ.get("PYTHONPATH") == old
    assert assistant.ask("LOOK")[-1]["how"] == "done"
    assistant.close()
    places = set(seen.read_text().split("\n")) - {"", "name 127.0.0.1", "name b'127.0.0.1'"}
    ports = (provider.server_port, agent.server_port)
    assert places == {f"127.0.0.1:{port}" for port in ports}


def jpeg(width, height, size=20_000):
    """Its head, with a thumbnail of another size before it, and something to fill it up."""
    frame = b"\x08" + height.to_bytes(2) + width.to_bytes(2) + bytes(10)
    small = b"\xff\xd8\xff\xc0" + b"\x00\x11\x08\xff\xff\xff\xff" + bytes(10)
    parts = [(0xE1, small), (0xDB, bytes(65)), (0xC4, bytes(65)), (0xC2, frame)]
    head = b"".join(
        b"\xff" + bytes([kind]) + (len(part) + 2).to_bytes(2) + part for kind, part in parts
    )
    return (b"\xff\xd8" + head).ljust(size, b"\0")


def png(width, height, size=20_000):
    head = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + width.to_bytes(4) + height.to_bytes(4)
    return head.ljust(size, b"\0")


@pytest.mark.parametrize(
    ("photo", "tokens"),
    [
        (jpeg(512, 384), 19 * 14),
        (jpeg(513, 28), 19 * 1),
        (png(512, 384), 19 * 14),
        (jpeg(8000, 8000), 4784),
        (b"\xff\xd8 broken".ljust(20_000, b"x"), 4784),
        (b"\xff\xd8\xff\xe1\x00\x00".ljust(20_000, b"\0"), 4784),
        (b"GIF89a".ljust(20_000, b"x"), 4784),
    ],
)
def test_pictures_are_paid_for_by_their_size_and_not_by_their_bytes(
    assistant, agent, photo, tokens
):
    """Eight small ones cost half a cent: as text they would put more than 30 cents aside."""
    agent.photo = photo
    seen = [line for line in assistant.ask("TOOL photo") if line["type"] == "reserve"]
    before, after = (line["usd"] for line in seen)
    pictures = 8 * tokens * PRICES["cache_write"] / 1e6
    assert pictures <= after - before < pictures + 0.01


def test_what_only_looks_like_a_picture_is_paid_for_as_text(assistant, agent):
    """The model writes the arguments of a tool: nothing that it writes makes a request cheaper."""
    asked = {"source": {"type": "base64", "data": "A" * 20_000}, "type": "image"}
    lines = assistant.ask(f"TOOL look {json.dumps({'x': asked, 'content': [asked]})}")
    before, after = (line["usd"] for line in lines if line["type"] == "reserve")
    assert after - before >= 40_000 / 2 * PRICES["cache_write"] / 1e6

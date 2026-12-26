"""The two addresses that the key of an AI app opens, and that it opens nothing else."""

import asyncio
import http.client
import json
import re
import threading
import time

import pytest
import uvicorn
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from armlab.assistant.keys import KeyStore
from armlab.assistant.registry import Answer, NoArgs, Tool
from armlab.jobs.manager import JobManager
from armlab.web import assistant
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_web_app import FakeWorker

TOOLS, CALL = "/api/assistant/tools", "/api/assistant/call"


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))


@pytest.fixture
def lab():
    """An agent, the tab that controls it, and an AI app that is a program of its own."""
    worker, sessions = FakeWorker(), PanelSessions()
    app = create_app(worker, sessions=sessions, jobs=JobManager())
    with (
        TestClient(app, base_url=ORIGIN) as panel,
        TestClient(app, base_url=ORIGIN) as outside,
    ):
        panel.headers.update(headers := tab(panel, issue(panel, sessions)))
        with socket_for(panel, headers) as socket:
            assert panel.post("/api/session/take").status_code == 200
            wait_role(socket, True)
            yield panel, outside, worker


def key(panel, name="Claude", access="look") -> dict:
    made = panel.post("/api/assistant/keys", json={"name": name, "access": access})
    assert made.status_code == 200, made.text
    return {"Authorization": f"Bearer {made.json()['key']}"}


def call(client, headers, name, arguments=None):
    body = {"name": name, "arguments": arguments or {}}
    return client.post(CALL, headers=headers, json=body)


def test_an_app_with_a_key_sees_the_tools_and_uses_one(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    listed = outside.get(TOOLS, headers=with_key).json()
    assert "arm_status" in [row["name"] for row in listed["tools"]] and listed["instructions"]
    answer = call(outside, with_key, "arm_status").json()
    assert answer["ok"] is True and answer["result"]["state"] == "IDLE"


def test_the_key_opens_no_other_route(lab):
    """Read from the app, so a route that is added later is tried too."""
    panel, outside, worker = lab
    with_key = key(panel, access="act")
    before, tried = list(worker.calls), 0
    for route in outside.app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        if route.path in (TOOLS, CALL, "/api/health"):  # health says nothing to anyone
            continue
        path = re.sub(r"\{[^}]*\}", "x", route.path)
        for method in route.methods:
            reply = outside.request(method, path, headers=with_key, json={})
            assert reply.status_code in (401, 403), (method, path, reply.status_code)
            tried += 1
    assert tried > 80 and worker.calls == before


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer armlab_x"},
        {"Authorization": "x"},
    ],
)
def test_without_a_good_key_nothing_is_said(lab, headers):
    _, outside, _ = lab
    for reply in (outside.get(TOOLS, headers=headers), call(outside, headers, "arm_stop")):
        assert reply.status_code == 401 and reply.json()["ok"] is False


def test_a_browser_cannot_use_it(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    assert call(panel, {}, "arm_status").status_code == 403  # the panel's own origin
    for header in ({"Origin": ORIGIN}, {"Sec-Fetch-Site": "same-origin"}):
        assert call(outside, with_key | header, "arm_status").status_code == 403
    assert call(outside, with_key | {"Host": "evil.example"}, "arm_status").status_code == 403
    cookies = {"Cookie": "; ".join(f"{c.name}={c.value}" for c in panel.cookies.jar)}
    assert outside.get(TOOLS, headers=cookies).status_code == 401


def test_only_the_tab_in_control_makes_and_deletes_keys(lab):
    panel, _, _ = lab
    key(panel)
    row = panel.get("/api/assistant/keys").json()["keys"][0]
    watching = tab(panel)
    for path in ("/api/assistant/keys", f"/api/assistant/keys/{row['id']}/delete"):
        reply = panel.post(path, headers=watching, json={"name": "x", "access": "act"})
        assert reply.status_code == 403
    assert len(panel.get("/api/assistant/keys", headers=watching).json()["keys"]) == 1


def test_a_deleted_key_ends_at_once(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    row = panel.get("/api/assistant/keys").json()["keys"][0]
    assert row["name"] == "Claude" and row["access"] == "look" and row["last_used"] is None
    assert call(outside, with_key, "arm_status").status_code == 200
    assert panel.get("/api/assistant/keys").json()["keys"][0]["last_used"] is not None
    assert panel.post(f"/api/assistant/keys/{row['id']}/delete").status_code == 200
    assert call(outside, with_key, "arm_status").status_code == 401
    assert panel.post(f"/api/assistant/keys/{row['id']}/delete").status_code == 404


@pytest.mark.parametrize(
    "body", [[], {}, {"name": 3, "access": "look"}, {"name": "x", "access": "admin"}]
)
def test_a_wrong_request_for_a_key(lab, body):
    panel, _, _ = lab
    assert panel.post("/api/assistant/keys", json=body).status_code == 400


@pytest.mark.parametrize("raw", ["{", "[]", '{"name": 3, "arguments": {}}', '{"arguments": {}}'])
def test_a_wrong_call(lab, raw):
    panel, outside, _ = lab
    reply = outside.post(CALL, headers=key(panel), content=raw)
    assert reply.status_code == 400 and reply.json()["ok"] is False


def test_every_call_is_noted_and_only_the_panel_reads_the_list(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    call(outside, with_key, "arm_status")
    call(outside, with_key, "no_such_tool")
    rows = panel.get("/api/assistant/calls").json()["calls"]
    assert [(row["key"], row["tool"], row["ok"]) for row in rows] == [
        ("Claude", "unknown tool", False),
        ("Claude", "arm_status", True),
    ]
    assert "no_such_tool" not in str(rows)  # an app can write anything there


def test_too_many_calls_are_noted_once(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    limits = outside.app.state.assistant.limits
    limits._begun[outside.app.state.assistant.keys.list()[0].id].extend([time.monotonic()] * 60)
    for _ in range(3):
        assert call(outside, with_key, "arm_status").status_code == 429
    rows = panel.get("/api/assistant/calls").json()["calls"]
    assert [(row["tool"], row["ok"]) for row in rows] == [("arm_status", False)]
    assert "Too many calls" in rows[0]["note"]


def test_a_key_that_another_agent_deleted_does_nothing_more(lab):
    panel, outside, _ = lab
    with_key = key(panel)
    here = outside.app.state.assistant.keys
    KeyStore(here.file).delete(here.list()[0].id)
    assert call(outside, with_key, "arm_status").status_code == 401


def test_a_key_that_another_agent_made_works_after_one_refusal(lab):
    _, outside, _ = lab
    _, secret = KeyStore(outside.app.state.assistant.keys.file).make("Codex", "look")
    secret = {"Authorization": f"Bearer {secret}"}
    assert call(outside, secret, "arm_status").status_code == 401  # and the file is read again
    assert call(outside, secret, "arm_status").status_code == 200


def test_stop_works_with_every_key(lab):
    panel, outside, worker = lab
    reply = call(outside, key(panel, access="look"), "arm_stop").json()
    assert reply["ok"] is True and reply["result"]["stopped"] is True
    assert [method for method, _ in worker.calls] == ["assistant_stop"]


def test_stop_answers_while_other_calls_hang(monkeypatch):
    go_on, waiting = threading.Event(), threading.Semaphore(0)

    def hang(args):
        waiting.release()
        go_on.wait(10)
        return Answer({})

    made = assistant.make_tools
    slow = Tool("slow", "Waits.", NoArgs, "look", hang)
    monkeypatch.setattr(assistant, "make_tools", lambda *args: [*made(*args), slow])
    worker, sessions = FakeWorker(), PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        store = client.app.state.assistant.keys
        with_key = {"Authorization": f"Bearer {store.make('Claude', 'look')[1]}"}
        threads = [threading.Thread(target=call, args=(client, with_key, "slow")) for _ in range(4)]
        for thread in threads:
            thread.start()
        try:
            for _ in threads:
                assert waiting.acquire(timeout=5)
            begun = time.monotonic()
            assert call(client, with_key, "arm_stop").json()["ok"] is True
            assert time.monotonic() - begun < 1
            fifth = call(client, with_key, "arm_status")
            assert fifth.status_code == 429 and "still running" in fifth.json()["error"]
        finally:
            go_on.set()
            for thread in threads:
                thread.join()
        assert call(client, with_key, "arm_status").status_code == 200


@pytest.mark.parametrize("moves", [True, False])
def test_only_what_moves_the_arm_ends_when_the_app_goes_away(moves):
    """Over a real connection: the test client of FastAPI cannot leave in the middle."""
    began, ended = threading.Event(), threading.Event()

    async def run(args):
        began.set()
        try:
            await asyncio.sleep(1.5)
        except asyncio.CancelledError:
            ended.set()
            raise
        return Answer({})

    app = create_app(FakeWorker(), sessions=PanelSessions(), jobs=JobManager())
    here = app.state.assistant
    here.registry.tools["slow"] = Tool("slow", "", NoArgs, "act", run, moves=moves)
    _, secret = here.keys.make("Claude", "act")
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
        conn.request("POST", CALL, json.dumps({"name": "slow", "arguments": {}}), headers)
        assert began.wait(5)
        conn.close()
        assert ended.wait(1.0) is moves
        # The next one is answered as usual: the place of the first is free again.
        began.clear()
        conn.request("POST", CALL, json.dumps({"name": "slow", "arguments": {}}), headers)
        assert json.loads(conn.getresponse().read())["ok"] is True
    finally:
        server.should_exit = True
        thread.join(5)


# ------------------------------------------------------------------ suggestions


def suggested(lab):
    panel, outside, worker = lab
    row = {"name": "pens", "dataset_id": "d1", "episodes": 30, "frames": 900}
    worker.datasets = lambda: [row]
    with_key = key(panel, access="act")
    arguments = {"dataset": "pens", "steps": 60_000, "reason": "The loss is flat."}
    assert call(outside, with_key, "propose_training", arguments).json()["ok"] is True
    (found,) = panel.get("/api/assistant/proposals").json()["proposals"]
    return found, with_key


def test_a_person_sees_a_suggestion_and_dismisses_it(lab):
    panel, _, _ = lab
    found, _ = suggested(lab)
    assert (found["by"], found["dataset"], found["steps"]) == ("Claude", "pens", 60_000)
    path = f"/api/assistant/proposals/{found['id']}/dismiss"
    assert panel.post(path, headers=tab(panel), json={}).status_code == 403  # only watching
    assert panel.post(path, json={}).status_code == 200
    assert panel.get("/api/assistant/proposals").json() == {"proposals": []}
    assert panel.post(path, json={}).status_code == 404


def test_a_suggestion_does_not_open_the_way_to_a_training(lab, monkeypatch):
    """Neither the app that left it nor a panel without the approval of the shown price."""
    from armlab import trainruns

    monkeypatch.setattr(trainruns, "start", lambda *a, **k: pytest.fail("it began"))
    panel, outside, _ = lab
    found, with_key = suggested(lab)
    body = {"dataset": "pens", "dataset_id": "d1", "options": {"steps": found["steps"]}}
    for path in ("/api/training/start", "/api/training/preview", "/api/assistant/proposals"):
        for headers in (with_key, {}):
            assert outside.post(path, headers=headers, json=body).status_code in (401, 403, 405)
    assert panel.post("/api/training/start", json=body).status_code == 400
    assert (
        panel.post("/api/training/start", json={**body, "approval": found["id"]}).status_code == 400
    )

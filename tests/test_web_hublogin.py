"""The panel's Hugging Face sign-in over HTTP: who may use it, and what a tab gets to see."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("huggingface_hub")

from armlab import hublogin, training  # noqa: E402
from armlab.jobs import Store  # noqa: E402
from armlab.jobs.manager import JobManager  # noqa: E402
from armlab.web import app as webapp  # noqa: E402
from armlab.web.sessions import PanelSessions  # noqa: E402
from tests.test_hublogin import SECRETS, hf_home, saved_logins, server, write_logins  # noqa: E402
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role  # noqa: E402
from tests.test_web_app import FakeWorker  # noqa: E402

__all__ = ["hf_home", "server"]  # fixtures
LOGIN, CANCEL, LOGOUT = "/api/hub/login", "/api/hub/login/cancel", "/api/hub/logout"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    jobs = JobManager(Store(tmp_path / "jobs"))
    sessions = PanelSessions()
    built = webapp.create_app(FakeWorker(), sessions=sessions, jobs=jobs)
    with TestClient(built, base_url=ORIGIN) as client:
        yield SimpleNamespace(client=client, sessions=sessions, jobs=jobs, app=built)


@pytest.fixture
def tabs(app):
    """An operator and a viewer in the same browser."""
    first = tab(app.client, issue(app.client, app.sessions))
    second = tab(app.client)
    with socket_for(app.client, first) as one, socket_for(app.client, second) as two:
        wait_role(two, False)
        assert app.client.post("/api/session/take", headers=first).status_code == 200
        wait_role(one, True)
        yield SimpleNamespace(operator=first, viewer=second)


def until(client, headers, *states):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        body = client.get(LOGIN, headers=headers).json()
        if body["state"] in states:
            return body
        time.sleep(0.01)
    pytest.fail(f"still {body['state']}")


def test_viewer_cannot_sign_in(app, tabs, server):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    for path in (LOGIN, CANCEL, LOGOUT):
        assert app.client.post(path, headers=tabs.viewer).status_code == 403
        assert app.client.post(path, headers={"Origin": ORIGIN}).status_code == 403
        assert app.client.post(path, headers={**tabs.operator, "Origin": "http://evil"}).is_error
    assert not server.requested and saved_logins() == ["mine"]


def test_viewer_does_not_see_the_code(app, tabs, server):
    """Whoever approves the code chooses the account: only the tab in control may see it."""
    shown = app.client.post(LOGIN, headers=tabs.operator)
    assert shown.status_code == 200 and shown.json()["user_code"] == "ABCD-1234"
    assert shown.headers["cache-control"] == "no-store"
    seen = app.client.get(LOGIN, headers=tabs.viewer).json()
    assert seen["state"] == "waiting" and seen["user_code"] is None and seen["url"] is None
    assert app.client.get(LOGIN, headers=tabs.operator).json()["user_code"] == "ABCD-1234"
    assert app.client.get(LOGIN).status_code == 403


def test_the_account_is_asked_again_after_signing_in_and_out(app, tabs, server, monkeypatch):
    monkeypatch.setattr(webapp.hub, "account", lambda: {"user": (saved_logins() or [None])[0]})
    user = lambda: app.client.get("/api/hub", headers=tabs.viewer).json()["user"]  # noqa: E731
    assert user() is None
    app.client.post(LOGIN, headers=tabs.operator)
    server.approved.set()
    done = until(app.client, tabs.operator, "done", "failed")
    assert done["user"] == "me" and not [s for s in SECRETS if s in str(done)]
    assert user() == "oauth-me", "not the answer kept for 30 seconds"
    assert app.client.post(LOGOUT, headers=tabs.operator).json()["ok"] is True
    assert user() is None


def test_cancel_over_http(app, tabs, server):
    app.client.post(LOGIN, headers=tabs.operator)
    assert app.client.post(CANCEL, headers=tabs.operator).json()["state"] == "idle"
    assert app.client.get(LOGIN, headers=tabs.operator).json()["state"] == "idle"


def test_a_refusal_says_why(app, tabs, monkeypatch):
    monkeypatch.setattr(hublogin, "_client", lambda: None)
    refused = app.client.post(LOGIN, headers=tabs.operator)
    assert refused.status_code == 409 and "hf auth login" in refused.json()["error"]
    refused = app.client.post(LOGOUT, headers=tabs.operator)
    assert refused.status_code == 409 and refused.json()["error"] == "Not signed in."


@pytest.mark.parametrize("kind", ["hub_push", "import_hub", "pull_model"])
def test_a_queued_transfer_keeps_the_login(app, tabs, server, kind):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    record = app.jobs.store.new(kind, "demo", {})
    app.jobs.store.write(record)
    for path in (LOGIN, LOGOUT):
        refused = app.client.post(path, headers=tabs.operator)
        assert refused.status_code == 409 and "finish" in refused.json()["error"]
    record["state"] = "done"
    app.jobs.store.write(record)
    assert app.client.post(LOGOUT, headers=tabs.operator).status_code == 200


def test_other_work_and_dead_jobs_do_not_keep_the_login(app, tabs):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    app.jobs.store.write(app.jobs.store.new("ssh_send", "demo", {}))
    dead = app.jobs.store.new("hub_push", "gone", {})
    app.jobs.store.write({**dead, "state": "running", "pid": None})
    assert app.client.post(LOGOUT, headers=tabs.operator).status_code == 200


def test_a_training_that_is_being_started_keeps_the_login(app, tabs):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    with training.RunStore().lock() as free:
        assert free
        assert app.client.post(LOGOUT, headers=tabs.operator).status_code == 409
    assert app.client.post(LOGOUT, headers=tabs.operator).status_code == 200


def test_stopping_the_agent_ends_a_waiting_sign_in(server, tmp_path):
    server.ignores_cancel = True
    built = webapp.create_app(FakeWorker(), sessions=None, jobs=JobManager(Store(tmp_path / "j")))
    with TestClient(built, base_url="http://localhost") as client:
        assert client.post(LOGIN).json()["state"] == "waiting"
    server.approved.set()
    time.sleep(0.1)
    assert not server.saved

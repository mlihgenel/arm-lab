"""The /api/training routes; nothing here reaches the network."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab import hfjobs, trainruns
from armlab.jobs.manager import Refused, ReviewAgain
from armlab.web import app as webapp
from tests.test_web_app import FakeWorker

RUN = {
    "id": "0123456789ab",
    "dataset": "demo",
    "account": "me",
    "spec": {
        "steps": 2000,
        "output": "me/demo-act-0123456789ab",
        "revision": "a" * 40,
        "start": "scratch",
        "parent": None,
        "base_step": 0,
    },
    "flavor": "t4-small",
    "minutes": 60,
    "max_usd": "0.41",
    "state": "running",
    "message": None,
    "job_id": "6" * 24,
    "url": "https://huggingface.co/jobs/me/" + "6" * 24,
    "step": 920,
    "output_state": "pending",
    "output_revision": None,
    "created_at": "2026-12-22T14:00:00",
    "checked_at": "2026-12-22T14:05:00",
    "check_error": None,
    "finished_at": None,
    "price": "0.006667",
    "started_unix": None,
    "ended_unix": None,
    "loss": 1.5,
    "loss_step": 900,
    "seconds_left": None,
    "measured_unix": None,
    "history_open": False,
    "read_to": 0,
    "finished_unix": 0.0,  # long ago, where it ended
}
BODY = {"dataset": "demo", "dataset_id": "d1", "options": {"steps": 2000}}
APPROVAL = "b" * 64


@pytest.fixture
def worker():
    w = FakeWorker()
    w.asked = []

    def job_params(kind, dataset, params):
        w.asked.append((kind, dataset, params))
        return {"path": "/data/demo", "dataset_id": "d1"}

    w.job_params = job_params
    return w


@pytest.fixture
def jobs():
    return SimpleNamespace(store=SimpleNamespace(folder=Path("/jobs")), ensure_ready=lambda: None)


@pytest.fixture
def client(worker, jobs):
    app = webapp.create_app(worker, sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as c:
        yield c


def raises(error):
    def call(*args, **kwargs):
        raise error

    return call


def test_preview_and_start_use_the_dataset_from_the_list(client, worker, monkeypatch):
    seen = []
    monkeypatch.setattr(trainruns, "preview", lambda *a: seen.append(a) or {"max_usd": "0.41"})
    monkeypatch.setattr(trainruns, "start", lambda *a: seen.append(a) or dict(RUN))
    assert client.post("/api/training/preview", json=BODY).json()["plan"] == {"max_usd": "0.41"}
    r = client.post("/api/training/start", json={**BODY, "approval": APPROVAL})
    assert r.status_code == 202 and r.json()["run"]["id"] == RUN["id"]
    assert seen == [
        (Path("/data/demo"), {"steps": 2000}, None),
        (Path("/data/demo"), {"steps": 2000}, APPROVAL, None),
    ]
    assert worker.asked[0] == ("train", "demo", {"dataset_id": "d1"})


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"dataset": "demo"},
        {**BODY, "path": "/x"},
        {**BODY, "hf_token": "hf_secret123456789"},
        {**BODY, "options": []},
        {**BODY, "dataset_id": 1},
        {"options": {}},
        {"options": {}, "dataset_id": "d1", "parent": "0123456789ab"},
        {"options": {}, "parent": "../x"},
        {"options": {}, "parent": None},
    ],
)
def test_other_bodies_are_refused(client, monkeypatch, body):
    monkeypatch.setattr(trainruns, "preview", raises(AssertionError("asked")))
    assert client.post("/api/training/preview", json=body).status_code == 400


def test_a_training_goes_on_with_or_without_other_data(client, worker, monkeypatch):
    seen = []
    monkeypatch.setattr(trainruns, "preview", lambda *a: seen.append(a) or {})
    monkeypatch.setattr(trainruns, "start", lambda *a: seen.append(a) or dict(RUN))
    again = {"parent": RUN["id"], "options": {"steps": 4000}}
    assert client.post("/api/training/preview", json=again).status_code == 200
    assert not worker.asked  # the local copy may be gone
    start = {**again, "approval": APPROVAL}
    assert client.post("/api/training/start", json=start).status_code == 202
    other = {**BODY, "parent": RUN["id"]}
    assert client.post("/api/training/preview", json=other).status_code == 200
    assert seen == [
        (None, {"steps": 4000}, RUN["id"]),
        (None, {"steps": 4000}, APPROVAL, RUN["id"]),
        (Path("/data/demo"), {"steps": 2000}, RUN["id"]),
    ]


def test_no_training_is_prepared_while_a_recording_runs(client, jobs, monkeypatch):
    monkeypatch.setattr(trainruns, "preview", raises(AssertionError("asked")))
    jobs.ensure_ready = raises(Refused("recording"))
    again = {"parent": RUN["id"], "options": {}}
    assert client.post("/api/training/preview", json=again).status_code == 409


def test_what_the_hub_holds_of_a_model(client, monkeypatch):
    monkeypatch.setattr(trainruns, "model", lambda i: {"id": i, "checkpoint_step": 50})
    answer = client.get(f"/api/training/{RUN['id']}/model")
    assert answer.json()["model"] == {"id": RUN["id"], "checkpoint_step": 50}
    monkeypatch.setattr(trainruns, "model", raises(hfjobs.Rejected("not found")))
    assert client.get(f"/api/training/{RUN['id']}/model").status_code == 409
    monkeypatch.setattr(trainruns, "model", raises(KeyError("x")))
    assert client.get("/api/training/x/model").status_code == 404


def test_an_old_model_stays_in_the_list(client, monkeypatch):
    runs = [
        {**RUN, "id": f"{n:012x}", "state": "failed", "output_state": "missing"} for n in range(60)
    ]
    runs[55] = {**runs[55], "state": "done", "output_state": "verified"}
    runs[57] = {**runs[57], "checkpoint_step": 1000}
    monkeypatch.setattr(webapp.training, "RunStore", lambda: SimpleNamespace(list=lambda: runs))
    ids = [r["id"] for r in client.get("/api/training").json()["runs"]]
    assert ids[50:] == [runs[55]["id"], runs[57]["id"]]


def test_a_start_needs_an_approval(client, monkeypatch):
    monkeypatch.setattr(trainruns, "start", raises(AssertionError("started")))
    for approval in (None, "", "x", 1):
        r = client.post("/api/training/start", json={**BODY, "approval": approval})
        assert r.status_code == 400
    assert client.post("/api/training/start", json=BODY).status_code == 400


@pytest.mark.parametrize(
    ("error", "status", "review"),
    [
        (ReviewAgain("changed"), 409, True),
        (Refused("over the limit"), 409, None),
        (hfjobs.Rejected("not enough credit"), 409, None),
        (hfjobs.NoAnswer("no clear answer"), 409, None),
        (ValueError("bad steps"), 400, None),
        (OSError("disk full hf_secret123456789"), 409, None),
    ],
)
def test_failures_are_told(client, monkeypatch, error, status, review):
    monkeypatch.setattr(trainruns, "start", raises(error))
    r = client.post("/api/training/start", json={**BODY, "approval": APPROVAL})
    assert r.status_code == status and r.json().get("review") is review
    assert "hf_secret" not in r.text


def test_nothing_is_asked_while_a_recording_runs(client, jobs, monkeypatch):
    jobs.ensure_ready = raises(Refused("finish the recording first"))
    monkeypatch.setattr(trainruns, "preview", raises(AssertionError("asked")))
    monkeypatch.setattr(trainruns, "start", raises(AssertionError("asked")))
    for path in ("preview", "start"):
        body = {**BODY, "approval": APPROVAL} if path == "start" else BODY
        assert client.post(f"/api/training/{path}", json=body).status_code == 409


def test_the_list_is_local_and_refresh_asks(client, monkeypatch):
    done = {**RUN, "id": "f" * 12, "state": "done", "output_state": "verified"}
    runs = [dict(RUN), done]
    store = SimpleNamespace(list=lambda: runs, get=lambda i: runs[0])
    monkeypatch.setattr(webapp.training, "RunStore", lambda: store)
    asked = []
    monkeypatch.setattr(trainruns, "refresh", lambda i: asked.append(i) or dict(RUN, step=1000))
    shown = client.get("/api/training").json()["runs"]
    assert asked == [] and shown[0]["step"] == 920 and shown[0]["steps"] == 2000
    assert shown[0]["output_url"] == "https://huggingface.co/me/demo-act-0123456789ab"
    assert "job_id" not in shown[0] and "spec" not in shown[0]
    assert client.post("/api/training/refresh").status_code == 200
    assert asked == [RUN["id"]]  # the finished one is not asked about again


def test_trainings_of_other_computers_are_looked_for_now_and_then(client, monkeypatch):
    monkeypatch.setattr(webapp.training, "RunStore", lambda: SimpleNamespace(list=lambda: []))
    asked = []
    monkeypatch.setattr(trainruns, "discover", lambda: asked.append(1) or 2)
    assert client.get("/api/training").json()["look"] is True and not asked
    answer = client.post("/api/training/refresh").json()
    assert answer["unknown"] == 2 and answer["look"] is False
    client.post("/api/training/refresh")
    assert len(asked) == 1 and client.get("/api/training").json()["unknown"] == 2
    monkeypatch.setattr(webapp, "TRAINING_LOOK_S", -1)
    offline = hfjobs.NoAnswer("offline")
    monkeypatch.setattr(trainruns, "discover", lambda: (_ for _ in ()).throw(offline))
    answer = client.post("/api/training/refresh")
    assert answer.status_code == 200 and answer.json()["unknown"] == 2  # as last known


def test_a_page_that_only_follows_its_trainings_looks_for_no_others(client, monkeypatch):
    monkeypatch.setattr(
        webapp.training, "RunStore", lambda: SimpleNamespace(list=lambda: [dict(RUN)])
    )
    monkeypatch.setattr(trainruns, "discover", raises(AssertionError("looked")))
    monkeypatch.setattr(trainruns, "refresh", lambda i: dict(RUN, step=1000))
    answer = client.post("/api/training/refresh", json={"look": False})
    assert answer.status_code == 200 and answer.json()["runs"][0]["step"] == 1000
    assert answer.json()["look"] is True  # still to be done, by a page that needs it
    for bad in ({"look": "no"}, {"more": 1}, []):
        assert client.post("/api/training/refresh", json=bad).status_code == 400


def test_one_broken_run_does_not_hide_the_others(client, monkeypatch):
    runs = [dict(RUN), dict(RUN, id="e" * 12)]
    monkeypatch.setattr(webapp.training, "RunStore", lambda: SimpleNamespace(list=lambda: runs))

    def refresh(run_id):
        if run_id == RUN["id"]:
            raise OSError("disk full")
        return dict(runs[1], step=1500)

    monkeypatch.setattr(trainruns, "refresh", refresh)
    shown = client.post("/api/training/refresh").json()["runs"]
    assert [r["step"] for r in shown] == [920, 1500]
    assert shown[0]["open"] is True


def test_a_start_that_could_not_be_saved_is_not_called_not_started(client, monkeypatch):
    monkeypatch.setattr(trainruns, "start", raises(trainruns.MaybeStarted("it may be running")))
    answer = client.post("/api/training/start", json={**BODY, "approval": APPROVAL})
    assert answer.status_code == 500 and answer.json()["error"] == "it may be running"


def test_every_open_training_gets_its_turn(client, monkeypatch):
    """Slow answers must not keep the older ones from being asked, nor 50 newer ones hide them."""
    ended = dict(RUN, state="done", output_state="missing")
    runs = [dict(RUN, id=f"{n:012x}") for n in range(2)]
    runs += [dict(ended, id=f"{n:012x}") for n in range(2, 62)] + [dict(RUN, id="e" * 12)]
    monkeypatch.setattr(webapp.training, "RunStore", lambda: SimpleNamespace(list=lambda: runs))
    monkeypatch.setattr(webapp, "TRAINING_REFRESH_S", -1)  # each question uses up all the time
    asked = []

    def refresh(run_id):
        asked.append(run_id)
        return next(r for r in runs if r["id"] == run_id)

    monkeypatch.setattr(trainruns, "refresh", refresh)
    for _ in range(3):
        shown = client.post("/api/training/refresh").json()["runs"]
    assert sorted(asked) == sorted([runs[0]["id"], runs[1]["id"], "e" * 12])
    assert len(shown) == 51 and shown[-1]["id"] == "e" * 12
    assert client.get("/api/training").json()["runs"][-1]["id"] == "e" * 12


def test_log_and_cancel(client, monkeypatch):
    monkeypatch.setattr(trainruns, "log_tail", lambda i, n: f"{i} {n}")
    monkeypatch.setattr(trainruns, "cancel", lambda i: dict(RUN, state="cancelled"))
    url = f"/api/training/{RUN['id']}"
    assert client.get(url + "/log?tail=5").json()["log"] == f"{RUN['id']} 5"
    assert client.post(url + "/cancel").json()["run"]["state"] == "cancelled"
    monkeypatch.setattr(trainruns, "cancel", raises(Refused("this training is over")))
    assert client.post(url + "/cancel").status_code == 409
    monkeypatch.setattr(trainruns, "cancel", raises(KeyError("x")))
    assert client.post(url + "/cancel").status_code == 404


def test_the_losses_for_a_chart(client, monkeypatch):
    more = [
        {
            "step": 50,
            "grad": 12.5,
            "epoch": 0.1,
            "rate": 30.0,
            "data_s": 0.01,
            "step_s": 0.25,
            "mem_gb": None,
        }
    ]
    chart = {
        "points": [],
        "spacing": 50,
        "first": 0,
        "steps": 2000,
        "bad": 0,
        "more": more,
        "has": ["grad", "epoch", "rate", "data_s", "step_s"],
    }
    monkeypatch.setattr(trainruns, "metrics", lambda i: {**chart, "id": i})
    answer = client.get(f"/api/training/{RUN['id']}/metrics")
    assert answer.status_code == 200 and answer.json()["spacing"] == 50
    assert answer.json()["id"] == RUN["id"]
    assert answer.json()["more"] == more
    assert answer.json()["has"] == ["grad", "epoch", "rate", "data_s", "step_s"]
    monkeypatch.setattr(trainruns, "metrics", raises(KeyError("x")))
    assert client.get("/api/training/x/metrics").status_code == 404


def test_hardware_has_prices_the_limit_and_defaults(client, monkeypatch, tmp_path):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path))
    row = hfjobs.Flavor("t4-small", "Nvidia T4 - small", "T4", "16 GB", Decimal("0.006667"), True)
    monkeypatch.setattr(hfjobs, "hardware", lambda: [row])
    body = client.get("/api/training/hardware").json()
    assert body["hardware"][0] == {
        "name": "t4-small", "title": "Nvidia T4 - small", "vram": "16 GB",
        "usd_per_hour": "0.40", "available": True,
    }  # fmt: skip
    assert body["max_job_usd"] == "5"
    assert body["defaults"]["flavor"] == "t4-small" and body["defaults"]["steps"] > 0
    monkeypatch.setattr(hfjobs, "hardware", raises(hfjobs.NoAnswer("no price list")))
    assert client.get("/api/training/hardware").status_code == 409


def test_a_viewer_can_look_but_not_start_ask_or_cancel(worker, jobs, monkeypatch, tmp_path):
    from tests.test_panel_sessions import ORIGIN, PanelSessions, issue, socket_for, tab

    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    for name in ("preview", "start", "refresh", "cancel"):
        monkeypatch.setattr(trainruns, name, raises(AssertionError(name)))
    sessions = PanelSessions()
    with TestClient(webapp.create_app(worker, sessions=sessions, jobs=jobs), base_url=ORIGIN) as c:
        owner = tab(c, issue(c, sessions))
        with socket_for(c, owner):
            viewer = tab(c)
            assert c.get("/api/training", headers=viewer).status_code == 200
            for path in ("preview", "start", "refresh", f"{RUN['id']}/cancel"):
                r = c.post(f"/api/training/{path}", json=BODY, headers=viewer)
                assert r.status_code == 403, path

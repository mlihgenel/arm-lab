"""The /api/training routes and the panel script behind them; nothing here reaches the network."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab import hfjobs, trainruns
from armlab.jobs.manager import Refused, ReviewAgain
from armlab.web import app as webapp
from tests import panel_page
from tests.test_web_app import FakeWorker
from tests.test_web_static import _run_panel_script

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
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap),
      "/start": respond({ error: "it may be running" }, 500) };
    await openForm();
    await view.reviewTraining();
    await view.approveTraining();
    assert.equal(view.trainFormError, "it may be running");
    """
    )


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


# ---------------------------------------------------------------- the panel

SETUP = """
    const calls = [];
    let answer = {};
    const respond = (body, status = 200) => ({ ok: status < 300, status, json: async () => body });
    fetch = async (url, options = {}) => {
      const sent = options.body ? JSON.parse(options.body) : null;
      calls.push([String(url), options.method || "GET", sent]);
      const key = Object.keys(answer).find((k) => String(url).endsWith(k));
      if (key) return answer[key];
      return respond(String(url).endsWith("/api/datasets") ? { datasets: view.datasets } : {});
    };
    const settle = async () => { for (let i = 0; i < 60; i++) await null; };
    const go = async (hash) => { location.hash = hash; view.route(); await settle(); };
    const openForm = () => go("#/training/new/dataset/d1");
    globalThis.location = { hash: "" };
    view.operator = true;
    view.datasets = [{ dataset_id: "d1", name: "demo", hub_revision: "a".repeat(40) }];
    view.$refs = {};
    const hardware = { hardware: [{ name: "t4-small", title: "T4", usd_per_hour: "0.40" }],
      max_job_usd: "5",
      defaults: { steps: 50000, batch_size: 8, flavor: "t4-small", minutes: 300 } };
    const cheap = { plan: { max_usd: "1.00", approval: "b" } };
"""


def test_the_panel_reviews_before_it_starts_and_starts_once():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware),
      "/preview": respond({ plan: { max_usd: "2.01", approval: "b".repeat(64) } }),
      "/start": respond({ run: { id: "1" } }, 202) };
    await openForm();
    assert.equal(view.trainForm.steps, 50000);
    view.trainForm.steps = "2000"; // number inputs may hand over text
    await view.reviewTraining();
    assert.equal(view.trainReview.plan.max_usd, "2.01");
    assert.equal(view.confirmKey(), "train");
    assert.ok(!calls.some(([url]) => url.endsWith("/start")));
    await Promise.all([view.approveTraining(), view.approveTraining()]);
    const starts = calls.filter(([url]) => url.endsWith("/start"));
    assert.equal(starts.length, 1);
    const options = { steps: 2000, batch_size: 8, flavor: "t4-small", minutes: 300 };
    assert.equal(JSON.stringify(starts[0][2]), JSON.stringify(
      { dataset: "demo", dataset_id: "d1", options, approval: "b".repeat(64) }));
    assert.equal(location.hash, "#/training/run/1");
    """
    )


def test_a_changed_price_is_shown_again_instead_of_started():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap),
      "/start": respond({ error: "changed", review: true }, 409) };
    await openForm();
    await view.reviewTraining();
    answer["/preview"] = respond({ plan: { max_usd: "3.00", approval: "c" } });
    await view.approveTraining();
    assert.equal(view.trainReview.plan.max_usd, "3.00");
    assert.ok(view.trainFormError);
    assert.equal(location.hash, "#/training/new/dataset/d1");
    """
    )


def test_editing_leaving_or_losing_control_drops_the_review():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await openForm();
    await view.reviewTraining();
    view.closeConfirms();
    assert.equal(view.trainReview, null);
    await view.reviewTraining();
    view.operator = false;
    await view.approveTraining();
    assert.ok(!calls.some(([url]) => url.endsWith("/start")));
    answer["/preview"] = respond({ error: "over the limit" }, 409);
    view.operator = true;
    await view.reviewTraining();
    assert.equal(view.trainReview, null);
    assert.ok(view.trainFormError.includes("over the limit"));
    """
    )


def test_an_answer_after_control_was_lost_opens_no_question():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await openForm();
    const waiting = view.reviewTraining();
    view.operator = false;
    await waiting;
    assert.equal(view.confirmKey(), "");
    view.operator = true;
    await view.reviewTraining();
    view.askCancelTraining("1");
    view.lostControl();
    assert.equal(view.confirmKey(), "");
    """
    )


def test_leaving_the_training_page_stops_asking():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", dataset: "demo", state: "running", steps: 2000, open: true };
    view.page = "training";
    answer = { "/api/training": respond({ runs: [run] }), "/refresh": respond({ runs: [run] }) };
    const waiting = view.loadTraining();
    view.page = "control";
    await waiting;
    assert.ok(!calls.some(([url]) => url.endsWith("/refresh")));
    """
    )


def test_the_question_to_stop_a_training_closes_when_it_ends():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", dataset: "demo", state: "done", steps: 2000, open: false };
    view.page = "training";
    view.askCancelTraining("1");
    answer = { "/api/training": respond({ runs: [run] }) };
    await view.loadTraining();
    assert.equal(view.confirmKey(), "");
    """
    )


def test_the_training_list_says_what_is_known_and_when():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", dataset: "demo", state: "running", step: 920, steps: 2000, open: true,
      output_state: "pending", created_at: "2026-12-22T14:00:00",
      checked_at: "2026-12-22T14:05:00", check_error: null, message: null };
    view.page = "training";
    answer = { "/api/training": respond({ runs: [run] }),
      "/refresh": respond({ runs: [{ ...run, step: 1000 }] }) };
    await view.loadTraining();
    assert.equal(view.training[0].step, 1000);
    assert.equal(timers.filter((t) => t.ms === 5000).length, 1);
    const row1 = view.trainingRows()[0];
    assert.ok(row1.active && row1.progress.text.includes("1000 / 2000"));
    view.training = [{ ...run, check_error: "offline" }];
    assert.ok(view.trainingRows()[0].problem.includes("offline"));
    view.training = [{ ...run, state: "done", output_state: "missing" }];
    assert.ok(view.trainingRows()[0].bad);
    view.training = [{ ...run, state: "done", output_state: "pending" }];
    assert.equal(view.trainingRows()[0].progress.text, "Waiting for the model on Hugging Face");
    view.training = [{ ...run, state: "submission_unknown" }];
    assert.ok(view.trainingRows()[0].bad && !view.trainingRows()[0].canCancel);
    view.operator = false; // a viewer sees the list but asks nothing
    calls.length = 0;
    await view.loadTraining();
    assert.ok(!calls.some(([url]) => url.endsWith("/refresh")));
    // When no training is open, polling slows back down to 30 seconds.
    timers.length = 0;
    view.operator = true;
    answer = { "/api/training": respond({ runs: [{ ...run, state: "done", open: false }] }) };
    await view.loadTraining();
    assert.equal(timers.filter((t) => t.ms === 30000).length, 1);
    """
    )


def test_a_failed_check_slows_the_questions_until_hugging_face_answers():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", dataset: "demo", state: "running", steps: 2000, open: true,
      check_error: null };
    const refused = { ...run, check_error: "Hugging Face asks to wait: too many requests" };
    const waits = async (...runs) => {
      timers.length = 0;
      answer = { "/api/training": respond({ runs }), "/refresh": respond({ runs }) };
      await view.loadTraining();
      return timers.map((t) => t.ms).join();
    };
    view.page = "training";
    assert.equal(await waits(run), "5000");
    assert.equal(await waits(refused), "30000");
    // the limit is one for the whole account: another training does not keep the pace up
    assert.equal(await waits({ ...run, id: "2" }, refused), "30000");
    // an old error of an ended training says nothing about now
    assert.equal(await waits(run, { ...refused, id: "2", open: false }), "5000");
    assert.equal(await waits(run), "5000");
    """
    )


RUNNING = """
    const run = { id: "1", dataset: "demo", state: "running", step: 920, steps: 2000, open: true,
      output_state: "pending", created_at: "2026-12-22T14:00:00", checked_at: null,
      check_error: null, message: null, max_usd: "0.41", minutes: 60,
      elapsed_s: 3960, left_s: 4830, late: false, cost: "0.07",
      loss: 1.5, loss_step: 900, loss_broken: false };
    const points = [{ step: 900, loss: 1.5 }];
    const chart = { ok: true, points, spacing: 50, first: 0, steps: 2000, bad: 0 };
    view.page = "training";
    view.runId = "1";
    const list = (r) => { answer["/api/training"] = answer["/refresh"] = respond({ runs: [r] }); };
    answer["/1/metrics"] = respond(chart);
    const asked = () => calls.filter(([url]) => url.endsWith("/metrics")).length;
    list(run);
"""


def test_a_running_training_shows_its_time_cost_and_loss():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    await view.loadTraining();
    let shown = view.trainingRows()[0];
    assert.ok(shown.progress.text.includes("920 / 2000 (46%)"));
    for (const part of ["1 h 6 min so far", "about 1 h 21 min left (estimate)",
      "about $0.07 of at most $0.41"]) assert.ok(shown.note.includes(part), shown.note);
    assert.equal(shown.problem, "");
    const { points: drawn, spacing, first, last, bad } = view.runCharts("1")[0];
    assert.equal(JSON.stringify([drawn, spacing, first, last, bad]),
      JSON.stringify([chart.points, 50, 0, 2000, 0]));
    // what is not known is left out, and never written as a number
    view.training = [{ ...run, elapsed_s: null, left_s: null, cost: null }];
    shown = view.trainingRows()[0];
    assert.ok(!/left|so far|null|NaN/.test(shown.note) && shown.note.includes("at most $0.41"));
    view.training = [{ ...run, late: true }];
    shown = view.trainingRows()[0];
    assert.ok(shown.problem.includes("60 minutes") && shown.late && !shown.bad);
    view.training = [{ ...run, loss: null, loss_step: 950, loss_broken: true }];
    shown = view.trainingRows()[0];
    assert.ok(shown.bad && shown.problem.includes("950") && shown.problem.includes("not a number"));
    view.training = [{ ...run, left_s: 20 }];
    assert.ok(view.trainingRows()[0].note.includes("less than a minute left"));
    """
    )


def test_charts_load_only_for_the_open_run():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    await view.loadTraining();
    await view.loadTraining();
    assert.equal(asked(), 1); // nothing new
    list({ ...run, loss_step: 950 });
    await view.loadTraining();
    assert.equal(asked(), 2);
    await go("#/training"); // the list draws none: no more questions
    list({ ...run, loss_step: 1000 });
    await view.loadTraining();
    assert.equal(asked(), 2);
    await go("#/training/run/1"); // at once, not at the next look
    assert.equal(asked(), 3);
    // it stays when the training ends, and one that ended before is drawn too
    list({ ...run, loss_step: 1000, state: "done", output_state: "verified", open: false });
    await view.loadTraining();
    assert.equal(view.runCharts("1").length, 1);
    view.trainCharts = {};
    await go("#/training");
    await go("#/training/run/1");
    assert.equal(view.runCharts("1")[0].points.length, 1);
    assert.ok(calls.every(([url]) => !url.endsWith("/metrics") || url.includes("/1/")));
    """
    )


def test_a_chart_that_cannot_be_read_is_said_and_asked_for_again():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    answer["/1/metrics"] = respond({ error: "x" }, 409);
    await view.loadTraining();
    assert.equal(view.trainingError, false);
    assert.ok(view.trainingRows()[0].problem.includes(T.lossFailed));
    answer["/1/metrics"] = respond(chart);
    await view.loadTraining();
    assert.equal(view.trainingRows()[0].problem, "");
    assert.equal(view.runCharts("1")[0].points.length, 1);
    """
    )


def test_the_panel_looks_for_trainings_of_other_computers():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    answer["/api/training"] = respond({ runs: [], look: true, unknown: 0 });
    const cost = { max_usd: null, cost: null, minutes: 60 };
    const found = { ...run, ...cost, imported: true };
    answer["/refresh"] = respond({ runs: [found], look: false, unknown: 1 });
    await view.loadTraining();
    assert.equal(view.training.length, 1);
    assert.equal(view.trainUnknown, 1);
    const { note } = view.trainingRows()[0];
    assert.ok(note.includes(T.trainElsewhere) && !note.includes("null") && !note.includes("$"));
    const posts = () => calls.filter(([, method]) => method === "POST").length;
    const before = posts();
    answer["/api/training"] = respond({ runs: [{ ...run, open: false }], look: false, unknown: 1 });
    await view.loadTraining();
    assert.equal(posts(), before); // nothing open and nothing to look for
    """
    )


def test_a_history_that_was_repaired_is_drawn_again():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    answer["/1/metrics"] = respond({ ...chart, points: [] }); // the disk was full
    await view.loadTraining();
    assert.ok(view.trainingRows()[0].problem.includes(T.lossFailed));
    answer["/1/metrics"] = respond(chart); // the same last loss, but now it could be kept
    await view.loadTraining();
    assert.equal(view.trainingRows()[0].problem, "");
    assert.equal(view.runCharts("1")[0].points.length, 1);
    const before = asked();
    list({ ...run, read_to: 900 }); // an older hole was filled
    await view.loadTraining();
    list({ ...run, read_to: 900, history_open: false });
    await view.loadTraining();
    await view.loadTraining();
    assert.equal(asked(), before + 2);
    """
    )


def test_a_slow_chart_does_not_replace_a_newer_one():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    await view.loadTraining();
    const waiting = [];
    fetch = () => new Promise((done) => waiting.push(done));
    const reply = (step) => respond({ ...chart, points: [{ step, loss: 1 }] });
    view.training = [{ ...run, loss_step: 950 }];
    const slow = view.loadCharts();
    view.training = [{ ...run, loss_step: 1000 }];
    const fast = view.loadCharts();
    waiting[1](reply(1000));
    await fast;
    waiting[0](reply(950));
    await slow;
    assert.equal(view.runCharts("1")[0].points[0].step, 1000);
    """
    )


def test_a_training_without_a_loss_says_so():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    list({ ...run, loss: null, loss_step: null });
    answer["/1/metrics"] = respond({ ...chart, points: [] });
    await view.loadTraining();
    assert.equal(asked(), 0); // nothing to draw yet
    assert.equal(view.trainingRows()[0].noLoss, T.lossNone);
    list({ ...run, state: "done", output_state: "verified", loss: null, loss_step: null });
    await view.loadTraining();
    assert.equal(view.trainingRows()[0].noLoss, T.lossNever);
    // no loss was a number: the row says so, and there is no empty chart
    view.trainCharts = {};
    list({ ...run, loss: null, loss_step: 100, loss_broken: true });
    answer["/1/metrics"] = respond({ ...chart, points: [{ step: 100, loss: null }], bad: 1 });
    await view.loadTraining();
    assert.equal(view.runCharts("1").length, 0);
    assert.ok(!view.trainingRows()[0].problem.includes(T.lossFailed));
    // a history that could not be kept is not passed over in silence
    list({ ...run, loss_step: 150 });
    answer["/1/metrics"] = respond({ ...chart, points: [] });
    await view.loadTraining();
    assert.ok(view.trainingRows()[0].problem.includes(T.lossFailed));
    """
    )


CHART = """
    const points = [50, 100, 150, 200].map((step) => ({ step, loss: 1000 / step, l1: 1 }));
    const c = lossChart(() => ({ id: "1", points, spacing: 50, first: 0, last: 400 }));
    c.redraw();
    const press = (key) => {
      const seen = { prevented: 0, stopped: 0 };
      c.key({ key, preventDefault: () => seen.prevented++, stopPropagation: () => seen.stopped++ });
      return seen;
    };
"""


def test_the_keys_of_the_chart_never_reach_the_recording_or_hold_back_the_stop():
    _run_panel_script(
        CHART
        + """
    assert.ok(c.readout().includes("200"));
    const moves = [["ArrowLeft", 150], ["Home", 50], ["ArrowLeft", 50], ["End", 200]];
    for (const [key, step] of moves) {
      const seen = press(key);
      assert.equal(seen.prevented, 1, key);
      assert.ok(c.readout().startsWith("step " + step + ":"), key);
    }
    for (const key of [" ", "Tab", "Escape", "e"]) { // Space is the emergency stop
      const seen = press(key);
      assert.equal(seen.prevented + seen.stopped, 0, key);
    }
    for (const held of ["altKey", "ctrlKey", "metaKey"]) { // Alt+Left goes back in the browser
      let prevented = 0;
      c.key({ key: "ArrowLeft", [held]: true, preventDefault: () => prevented++ });
      assert.equal(prevented, 0, held);
    }
    """
    )


def test_chart_keys_do_not_control_the_recording():
    _run_panel_script("""
    const seen = [];
    Object.assign(view, { estop: () => seen.push("STOP"), recordNext: () => seen.push("NEXT"),
      askRerecord: () => seen.push("REDO"), askStop: () => seen.push("END"),
      setupMode: () => false, recordingActive: () => true });
    for (const tagName of ["DIV", "BUTTON"]) { // the plot, and the buttons of a training
      const closest = (list) => (list.split(", ").includes(".training-page") ? {} : null);
      const target = { tagName, closest };
      for (const key of ["ArrowLeft", "ArrowRight", "Enter", "Escape"]) {
        view.onKey({ key, code: key, target, preventDefault() {} });
      }
      assert.equal(seen.join(), "");
      view.onKey({ key: " ", code: "Space", target, preventDefault() {} });
      assert.equal(seen.splice(0).join(), "STOP");
    }
    """)


def test_every_part_of_the_training_page_is_left_alone_by_the_recording():
    html = panel_page.html()
    block = html[html.index('class="pagebody training-page"') :]
    block = block[: block.index("page === 'activity'")]
    for part in ("toggleTrainingLog", 'class="loss"', "askCancelTraining", "reviewTraining()"):
        assert part in block and html.count(part) == 1, part


def test_a_chosen_point_stays_chosen_when_there_is_news():
    _run_panel_script("""
    let points = [50, 100, 150].map((step) => ({ step, loss: 1000 / step, l1: 1 }));
    const c = lossChart(() => ({ id: "1", points, spacing: 50, first: 0, last: 400 }));
    c.redraw();
    const press = (key) => c.key({ key, preventDefault() {} });
    press("ArrowLeft");
    points = [...points, { step: 200, loss: 30, l1: 1 }]; // another range: it is drawn elsewhere
    const before = c.hit.y;
    c.redraw();
    assert.ok(c.readout().startsWith("step 100:") && c.hit.y !== before);
    points = points.filter((p) => p.step !== 100);
    c.redraw();
    assert.ok(c.readout().startsWith("step 200:"));
    """)


def test_the_scale_that_is_drawn_is_the_one_that_is_marked():
    _run_panel_script("""
    let points = [{ step: 50, loss: 1 }, { step: 100, loss: 0 }];
    const c = lossChart(() => ({ id: "1", points, spacing: 50, first: 0, last: 400 }));
    c.redraw();
    assert.ok(c.noLog() && c.chart.scale === "linear");
    points = [{ step: 50, loss: 1 }, { step: 100, loss: 2 }];
    c.redraw();
    assert.ok(!c.noLog() && c.chart.scale === "log");
    assert.equal([0, 0.05, 20, 1000, 2e9, -5e37, 1e-12].map(c.lossLabel).join(),
      "0,0.05,20,1000,2e9,-5e37,1e-12"); // room for six characters
    """)
    html = panel_page.html()
    assert "chart?.scale === key" in html and "noLog()" in html


def test_the_summary_of_the_chart_says_what_a_loss_is_not():
    _run_panel_script(
        CHART
        + """
    assert.ok(/20 .*5/.test(c.summary()) && c.summary().includes("arm"));
    c.scale = "linear";
    c.redraw();
    assert.equal(c.chart.scale, "linear");
    const empty = lossChart(() => ({ id: "1", points: [], spacing: 50, first: 0, last: 400 }));
    empty.redraw();
    assert.equal(empty.summary() + empty.readout() + empty.grid(), "");
    """
    )


def test_a_training_is_cancelled_only_after_a_second_look():
    _run_panel_script(
        SETUP
        + """
    view.page = "training";
    view.askCancelTraining("1");
    assert.equal(view.confirmKey(), "train-cancel:1");
    assert.equal(calls.length, 0);
    view.closeConfirms();
    assert.equal(view.confirmKey(), "");
    view.askCancelTraining("1");
    await view.cancelTraining("1");
    assert.equal(calls.filter(([url]) => url.endsWith("/1/cancel")).length, 1);
    assert.equal(view.confirmKey(), "");
    """
    )


def test_the_training_form_and_its_review_are_in_the_page():
    html = panel_page.html()
    for part in ("#/training/new/dataset/", "reviewTraining()", "approveTraining()"):
        assert part in html
    for field in (
        "max_usd",
        "local_changes",
        "maybe_running",
        "minutes",
    ):
        assert f"trainReview.plan.{field}" in html
    assert html.count("f in trainingFacts(trainReview.plan)") == 1  # one form for every start


def test_the_review_names_the_account_the_data_and_the_models():
    _run_panel_script(
        SETUP
        + """
    const plan = { account: "me", dataset: "me/demo", revision: "abcdef0".padEnd(40, "0"),
      episodes: 2, frames: 500, steps: 4000, batch_size: 8, base_step: 0, hardware: "T4",
      start: "scratch", parent_model: null, parent_revision: null, output: "me/demo-act-…" };
    const shown = (more) => view.trainingFacts({ ...plan, ...more })
      .map(({ label, value }) => label + ": " + value).join(" | ");
    for (const word of ["me/demo ", "abcdef0", "2 episodes", "4000 steps", "T4", "me/demo-act-…"]) {
      assert.ok(shown().includes(word), word);
    }
    const old = { parent_model: "me/old", parent_revision: "1234567".padEnd(40, "0") };
    const more = shown({ ...old, start: "resume", base_step: 2000 });
    assert.ok(more.includes("step 2000 of: me/old (1234567)") && more.includes("2000 done"), more);
    assert.ok(shown({ ...old, start: "finetune" }).includes("me/old (1234567)"));
    """
    )


MODELS = (
    SETUP
    + """
    const made = (id, changes) => ({ id, dataset: "demo", dataset_repo: "me/demo",
      state: "done", steps: 2000, step: 2000, batch_size: 4, revision: "a".repeat(40),
      output: "me/demo-act-" + id, output_url: "u", output_state: "verified",
      output_revision: "c".repeat(40), checkpoint_step: 2000, loss: 0.25, loss_step: 2000,
      created_at: "2026-12-22T14:00:00", start: "scratch", parent_model: null, base_step: 0,
      ...changes });
    const holds = (id, checkpoint_step) =>
      respond({ model: { id, commit: "c".repeat(40), finished: true, checkpoint_step } });
    const list = (...runs) => respond({ runs, look: false, unknown: 0 });
    const model = () => view.selectedModel();
    """
)


def test_the_models_page_lists_what_can_be_used_again():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(
      made("1"),
      made("2", { state: "failed", output_state: "missing", checkpoint_step: 1000, steps: 4000 }),
      made("3", { state: "failed", output_state: "missing", checkpoint_step: null }),
      made("4", { state: "running", output_state: "pending", checkpoint_step: null }),
      made("5", { start: "finetune", parent_model: "me/demo-act-1" })) };
    await go("#/training/models");
    const rows = view.modelRows();
    assert.equal(rows.map((r) => r.id).join(), "1,2,5");
    assert.equal(rows[0].steps, "2000");
    assert.ok(rows[1].state.includes("1000"));
    assert.equal(rows[2].parentHref, "#/training/model/1");
    assert.equal(rows[0].parentHref, "");
    """
    )


def test_a_training_is_continued_from_the_models_page():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1")), "/hardware": respond(hardware),
      "/1/model": holds("1", 2000),
      "/preview": respond({ plan: { max_usd: "1.00", approval: "b" } }),
      "/start": respond({ run: { id: "9" } }, 202) };
    await go("#/training/model/1");
    assert.equal(model().id, "1");
    assert.ok(view.canResume(model()) && view.canFinetune(model()));
    await go("#/training/new/resume/1");
    assert.equal(view.trainForm.batch_size, 4);
    assert.ok(view.trainForm.steps > 2000);
    view.trainForm.steps = 4000;
    await view.reviewTraining();
    assert.equal(view.confirmKey(), "train");
    await view.approveTraining();
    const sent = calls.filter(([, method]) => method === "POST")
      .map(([url, , body]) => [url.split("/").pop(), body]);
    assert.equal(sent.map(([url]) => url).join(), "preview,start");
    const options = { steps: 4000, flavor: "t4-small", minutes: 300 };
    assert.equal(JSON.stringify(sent[0][1]), JSON.stringify({ parent: "1", options }));
    assert.equal(location.hash, "#/training/run/9");
    """
    )


def test_a_model_is_trained_on_other_data():
    _run_panel_script(
        MODELS
        + """
    view.datasets = [{ dataset_id: "d1", name: "demo", hub_revision: "a".repeat(40) },
      { dataset_id: "d2", name: "local" }];
    answer = { "/api/training": list(made("1")), "/hardware": respond(hardware),
      "/api/datasets": respond({ datasets: view.datasets }),
      "/1/model": holds("1", null),
      "/preview": respond({ error: "the dataset has 1280x720" }, 409) };
    await go("#/training/model/1");
    assert.ok(!view.canResume(model()) && view.canFinetune(model()));
    assert.equal(view.trainableDatasets().map((d) => d.id).join(), "d1"); // only what is on the Hub
    await go("#/training/new/finetune/1");
    view.trainForm.dataset_id = "d1";
    await view.reviewTraining();
    const [, , body] = calls.find(([url]) => url.endsWith("/preview"));
    assert.equal([body.dataset_id, body.dataset, body.parent].join(), "d1,demo,1");
    assert.equal(body.options.batch_size, 8);
    assert.ok(view.trainFormError.includes("1280x720"));
    assert.equal(view.trainReview, null);
    """
    )


def test_a_model_that_is_gone_offers_nothing():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1")), "/1/model": respond({ error: "not found" }, 409) };
    await go("#/training/model/1");
    assert.ok(!view.canResume(model()) && !view.canFinetune(model()));
    assert.ok(view.modelLacks(model(), "resume").includes("not found"));
    await go("#/training/new/resume/1"); // nor does the address of its form
    assert.equal(view.trainForm, null);
    assert.ok(view.trainSource().problem.includes("not found"));
    assert.ok(!calls.some(([url]) => url.endsWith("/hardware")));
    """
    )


def test_leaving_a_form_drops_it_and_a_late_answer():
    _run_panel_script(
        MODELS
        + """
    let late;
    answer = { "/api/training": list(made("1"), made("2", { batch_size: 16 })),
      "/hardware": new Promise((done) => { late = done; }),
      "/1/model": holds("1", 2000), "/2/model": holds("2", 2000), "/preview": respond(cheap) };
    await go("#/training/new/resume/1");
    answer["/hardware"] = respond(hardware);
    await go("#/training/new/resume/2"); // opens although the first is still asked for
    late(respond(hardware));
    await settle();
    assert.equal(view.trainForm.batch_size, 16);
    await view.reviewTraining();
    assert.ok(view.trainReview);
    view.onKey({ key: "Escape", target: {}, preventDefault() {} });
    assert.equal(view.trainReview, null);
    assert.ok(view.trainForm); // Escape answers the question, the form stays
    await go("#/training/models");
    assert.equal(view.selectedModel(), null);
    assert.equal(view.trainForm, null);
    """
    )


def test_a_link_to_a_model_that_is_found_later_works():
    """Opened on a new computer: the list learns of the model only from Hugging Face."""
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(), "/1/model": respond({ error: "no training" }, 404) };
    await go("#/training/model/1");
    assert.ok(view.modelInfo.error);
    answer = { "/api/training": list(made("1")), "/1/model": holds("1", 2000) };
    await view.loadTraining();
    await settle();
    assert.ok(view.canResume(view.selectedModel()));
    const asked = () => calls.filter(([url]) => url.endsWith("/1/model")).length;
    const before = asked();
    await view.loadTraining();
    await settle();
    assert.equal(asked(), before); // not at every look
    """
    )


def test_an_older_answer_about_a_model_does_not_replace_a_newer_one():
    _run_panel_script(
        MODELS
        + """
    let late;
    answer = { "/api/training": list(made("1"), made("2")), "/2/model": holds("2", 5),
      "/1/model": new Promise((done) => { late = done; }) };
    await go("#/training/model/1");
    await go("#/training/model/2");
    answer["/1/model"] = holds("1", 3000);
    await go("#/training/model/1");
    late(holds("1", 2000));
    await settle();
    assert.equal(view.modelInfo.checkpoint_step, 3000);
    """
    )


def test_keys_in_a_list_are_not_for_the_recording_but_space_stops():
    html = panel_page.html()
    assert html.count('<table class="datasets">') == 2  # of the datasets, and of the models
    _run_panel_script(
        SETUP
        + """
    const done = [];
    for (const name of ["recordNext", "askRerecord", "askStop", "estop"]) {
      view[name] = () => done.push(name);
    }
    view.recordingActive = () => true;
    const closest = (list) => (list.split(", ").includes("table.datasets") ? {} : null);
    const target = { tagName: "A", closest };
    for (const key of ["ArrowLeft", "ArrowRight", "Enter", "Escape"]) {
      view.onKey({ key, target, preventDefault() {} });
    }
    assert.equal(done.join(), "");
    view.onKey({ key: " ", code: "Space", target, preventDefault() {} });
    assert.equal(done.join(), "estop");
    """
    )


# ---------------------------------------------------------------- the Training page


def test_old_job_and_model_links_lead_to_their_new_pages():
    _run_panel_script(
        SETUP
        + """
    // in place of the old entry: Back must not lead into the same address again
    const moves = [];
    globalThis.history = { replaceState: (a, b, url) => { location.hash = url; moves.push(url); } };
    for (const [old, page, now] of [["#/jobs", "activity", "#/activity"],
      ["#/models", "training", "#/training/models"], ["#/models/", "training", "#/training/models"],
      ["#/models/0123456789ab", "training", "#/training/model/0123456789ab"]]) {
      await go(old);
      assert.equal(location.hash, now);
      assert.equal(moves.pop(), now);
      assert.equal(view.page, page);
    }
    assert.equal(view.modelId, "0123456789ab");
    for (const [hash, shown] of [["", "runs"], ["/models", "models"], ["/run/1", "run"],
      ["/model/1", "model"], ["/new", "new"], ["/new/dataset/d1", "new"], ["/new/odd/1", "new"],
      ["/run", "runs"], ["/odd", "runs"]]) {
      await go("#/training" + hash);
      assert.equal(view.trainView, shown, hash);
    }
    assert.ok(calls.every(([url, method]) => method === "GET" || url.endsWith("/refresh")));
    """
    )


def test_run_page_opens_after_a_reload():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    view.page = "control";
    view.runId = null;
    await go("#/training/run/1");
    assert.equal(view.selectedRun().id, "1");
    assert.equal(view.runCharts("1").length, 1);
    assert.equal(asked(), 1);
    """
    )


def test_unknown_run_says_so():
    _run_panel_script(
        SETUP
        + """
    answer = { "/api/training": respond({ runs: [] }) };
    location.hash = "#/training/run/0123456789ab";
    view.route();
    assert.equal(view.trainingLoaded, false); // not known yet: the page says "Loading"
    await settle();
    assert.equal(view.trainingLoaded, true);
    assert.equal(view.selectedRun(), null);
    """
    )
    html = panel_page.html()
    assert 'x-show="trainingLoaded && !selectedRun()" x-text="T.trainGone"' in html


def test_only_one_training_form_in_the_page():
    html = panel_page.html()
    for part in (
        'id="train-steps"',
        '@submit.prevent="reviewTraining()"',
        '@click="approveTraining()"',
        'data-confirm="train"',
    ):
        assert html.count(part) == 1, part
    # while there is a price to approve, approving is the one main button
    review = r'<div class="buttons" x-show="!trainReview">\s*<button[^>]*T.reviewTraining'
    assert re.search(review, html)


def test_training_progress_for_every_state():
    _run_panel_script("""
    const run = { state: "running", step: 920, steps: 2000, base_step: 0, output_state: "pending" };
    for (const [change, fraction, level, text] of [
      [{ state: "submitting", step: null }, null, "", "Sending"],
      [{ state: "submission_unknown", step: null }, null, "none", T.trainUnknown],
      [{ state: "scheduling", step: null }, null, "", "Waiting for a machine"],
      [{ step: null }, null, "", "Preparing: installing and loading the data"],
      [{}, 0.46, "", "step 920 / 2000 (46%)"],
      [{ late: true }, 0.46, "warn", "step 920 / 2000 (46%)"],
      [{ loss_broken: true, late: true }, 0.46, "bad", "step 920 / 2000 (46%)"],
      [{ state: "done", step: 1950 }, 1, "", "Waiting for the model on Hugging Face"],
      [{ state: "done", output_state: "verified" }, 1, "", "Model ready"],
      [{ state: "done", output_state: "missing" }, 1, "bad", T.trainNoModel],
      [{ state: "failed" }, 0.46, "off", "step 920 / 2000 (46%)"],
      [{ state: "failed", step: null }, 0, "off", "Failed"],
      [{ state: "cancelled", step: 2000 }, 0.99, "off", "step 2000 / 2000 (99%)"],
      [{ state: "paused" }, null, "none", "paused"], // from a newer agent
    ]) {
      const got = trainingProgress({ ...run, ...change });
      assert.equal(JSON.stringify(got), JSON.stringify({ fraction, base: 0, text, level }));
    }
    view.training = [{ ...run, id: "1", late: true, minutes: 60 }];
    assert.equal(view.trainingRows()[0].problem, T.trainLate(60));
    view.training = [{ ...run, id: "1", state: "failed", checkpoint_step: 500, message: "why" }];
    const row = view.trainingRows()[0];
    assert.equal(row.saved, "Saved at step 500");
    assert.equal(row.modelPage, "#/training/model/1");
    assert.equal(row.problem, "why");
    """)


def test_a_running_training_never_shows_100_percent():
    _run_panel_script("""
    for (const step of [1999, 2000, 2010]) {
      const got = trainingProgress({ state: "running", step, steps: 2000, base_step: 0 });
      assert.ok(got.fraction <= 0.99 && got.text.includes("(99%)"), got.text);
    }
    assert.equal(trainingProgress({ state: "done", steps: 2000, step: 2000 }).fraction, 1);
    """)


def test_resumed_training_marks_its_first_step():
    _run_panel_script("""
    const run = { state: "running", step: 2000, steps: 4000, base_step: 1000 };
    assert.equal(trainingProgress(run).base, 0.25);
    assert.equal(trainingProgress(run).fraction, 0.5);
    assert.equal(trainingProgress({ ...run, base_step: 0 }).base, 0);
    """)


def test_progress_is_unknown_without_a_step():
    _run_panel_script("""
    for (const change of [{ step: null }, { step: undefined }, { step: 0 }, { steps: 0 }]) {
      const run = { state: "running", step: 20, steps: 2000, base_step: 0, ...change };
      const got = trainingProgress(run);
      assert.equal(got.fraction, null);
      assert.ok(!/%|NaN|null/.test(got.text), got.text);
    }
    """)
    html = panel_page.html()
    assert ':aria-valuenow="r.progress.fraction === null ? null' in html


METRICS = (
    SETUP
    + RUNNING
    + """
    const draw = async (points, bad = 0) => {
      view.trainCharts = {};
      answer["/1/metrics"] = respond({ ...chart, points, bad });
      await view.loadTraining();
      return view.runCharts("1");
    };
    """
)


def test_l1_chart_skips_missing_values():
    _run_panel_script(
        METRICS
        + """
    const printed = [{ step: 50, loss: 9, l1: 2, lr: null },
      { step: 100, loss: null, l1: null, lr: null },
      { step: 150, loss: 8, l1: 1, lr: null }];
    assert.equal(JSON.stringify(metricPoints(printed, "l1")),
      JSON.stringify([{ step: 50, loss: 2 }, { step: 150, loss: 1 }]));
    const charts = await draw(printed, 1);
    assert.equal(charts.map((c) => [c.name, c.points.length, c.bad]).join("|"), "loss,3,1|l1,2,0");
    assert.equal(asked(), 1); // one answer for every chart
    assert.equal(view.chartNotes("1").join(), "Learning rate: not printed by this training.");
    const l1 = lossChart(() => charts[1], charts[1].scale);
    l1.redraw();
    assert.ok(l1.readout().includes("150") && !l1.summary().includes("arm"));
    // without a single value there is no chart, and it is said
    assert.equal((await draw([{ step: 50, loss: 9, l1: null, lr: 1e-5 }])).length, 1);
    assert.ok(view.chartNotes("1").includes("L1 loss: not printed by this training."));
    """
    )


def test_constant_learning_rate_is_a_line_of_text():
    _run_panel_script(
        METRICS
        + """
    const at = (step, lr) => ({ step, loss: 9, l1: 2, lr });
    let charts = await draw([at(50, 1e-5), at(100, null), at(150, 1e-5)]);
    assert.equal(charts.map((c) => c.name).join(), "loss,l1");
    assert.equal(view.chartNotes("1").join(), "Learning rate 1e-5 (constant)");
    charts = await draw([at(50, 1e-5), at(100, 2e-5)]);
    assert.equal(charts.map((c) => c.name).join(), "loss,l1,lr");
    assert.equal(view.chartNotes("1").length, 0);
    const lr = lossChart(() => charts[2], charts[2].scale);
    lr.redraw();
    assert.equal(lr.chart.scale, "linear");
    assert.ok(lr.readout().includes("2e-5"));
    """
    )


def test_editing_the_form_drops_the_review():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await openForm();
    await view.reviewTraining();
    assert.ok(view.trainReview);
    view.trainForm.steps = 60000;
    view.trainingEdited();
    assert.equal(view.trainReview, null);
    await view.approveTraining();
    assert.ok(!calls.some(([url]) => url.endsWith("/start")));
    """
    )
    form = re.search(r"<form[^>]*reviewTraining\(\)[^>]*>", panel_page.html())[0]
    assert '@input="trainingEdited()"' in form and '@change="trainingEdited()"' in form


def test_reload_keeps_the_form_but_never_the_approval():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1")), "/hardware": respond(hardware),
      "/1/model": holds("1", 2000), "/preview": respond(cheap) };
    const starts = { "dataset/d1": 50000, "resume/1": 52000, "finetune/1": 50000 };
    for (const [hash, steps] of Object.entries(starts)) {
      await go("#/training/new/" + hash);
      if (view.trainForm.kind === "finetune") view.trainForm.dataset_id = "d1";
      await view.reviewTraining();
      assert.ok(view.trainReview, hash);
      const again = panel(); // the page is loaded again at this address
      again.$refs = {};
      again.route();
      await settle();
      assert.equal(again.trainForm.steps, steps, hash);
      assert.equal(again.trainReview, null);
      assert.equal(again.confirmKey(), "");
    }
    """
    )


def test_leaving_the_page_drops_the_review():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    for (const away of ["#/training", "#/control", "#/training/new"]) {
      await openForm();
      await view.reviewTraining();
      assert.ok(view.trainReview);
      await go(away);
      assert.equal(view.trainReview, null, away);
      assert.equal(view.trainForm, null, away);
      await openForm(); // back: the form, and nothing to approve
      assert.ok(view.trainForm && !view.trainReview);
    }
    const waiting = view.reviewTraining(); // the price comes after the page was left
    await go("#/training");
    await waiting;
    assert.equal(view.trainReview, null);
    """
    )


def test_lost_control_closes_the_review():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await openForm();
    await view.reviewTraining();
    view.lostControl();
    assert.equal(view.trainReview, null);
    assert.equal(view.confirmKey(), "");
    assert.ok(view.trainForm); // what was typed stays
    """
    )


def test_double_approve_sends_one_request():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap),
      "/start": respond({ run: { id: "1", state: "submitting", steps: 50000 } }, 202) };
    await openForm();
    await view.reviewTraining();
    await Promise.all([view.approveTraining(), view.approveTraining(), view.approveTraining()]);
    await view.approveTraining();
    assert.equal(calls.filter(([url]) => url.endsWith("/start")).length, 1);
    assert.equal(view.trainForm, null);
    """
    )


def test_a_lost_answer_to_a_start_is_told_wherever_the_user_is():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await openForm();
    await view.reviewTraining();
    let fail;
    answer["/start"] = new Promise((done, no) => { fail = no; });
    const waiting = view.approveTraining();
    await go("#/control");
    fail(new Error("gone"));
    await waiting;
    assert.equal(view.toast, T.trainNoAnswer);
    await openForm();
    assert.equal(view.trainFormError, "");
    await view.reviewTraining();
    answer["/start"] = Promise.reject(new Error("gone"));
    await view.approveTraining();
    assert.equal(view.trainFormError, T.trainNoAnswer);
    assert.equal(view.trainReview, null); // a second start needs a new look
    """
    )


def test_a_dataset_that_is_not_uploaded_gets_no_form():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [{ dataset_id: "d1", name: "demo" }];
    answer = { "/hardware": respond(hardware) };
    await openForm();
    assert.equal(view.trainSource().problem, T.trainNeedsUpload);
    await view.reviewTraining();
    assert.ok(!calls.some(([url]) => url.endsWith("/preview")));
    await go("#/training/new/dataset/gone");
    assert.equal(view.trainSource().problem, T.trainNoDataset);
    """
    )


def test_prices_that_cannot_be_read_are_asked_for_again_only_on_request():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond({ error: "no price list" }, 409) };
    await openForm();
    assert.ok(view.trainFormError.includes("no price list"));
    const asked = () => calls.filter(([url]) => url.endsWith("/hardware")).length;
    await view.loadTraining();
    assert.equal(asked(), 1);
    answer["/hardware"] = respond(hardware);
    await view.openTrainForm(true);
    assert.equal(asked(), 2);
    assert.ok(view.trainForm && !view.trainFormError);
    """
    )


def test_a_viewer_sees_why_a_button_is_off():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1", { state: "failed", output_state: "missing",
      checkpoint_step: null })), "/1/model": holds("1", 2000) };
    answer["/api/training"] = list(made("1"));
    await go("#/training/model/1");
    assert.equal(view.modelWhy(model(), "resume") + view.modelWhy(model(), "finetune"), "");
    view.operator = false;
    assert.equal(view.modelWhy(model(), "resume"), T.viewOnlyWhy);
    view.operator = true;
    view.modelInfo = { id: "1", finished: false, checkpoint_step: null };
    assert.equal(view.modelWhy(model(), "resume"), T.modelNoCheckpoint);
    assert.equal(view.modelWhy(model(), "finetune"), T.modelNotFinished);
    """
    )


def test_when_it_was_checked_is_short_today():
    _run_panel_script("""
    const pad = (n) => String(n).padStart(2, "0"), d = new Date();
    const today = [d.getFullYear(), pad(d.getMonth() + 1), pad(d.getDate())].join("-");
    assert.equal(recentTime(today + "T12:04:09"), "12:04");
    assert.equal(recentTime("2020-01-02T12:04:09"), "2020-01-02 12:04");
    """)

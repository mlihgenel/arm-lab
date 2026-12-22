"""The /api/training routes and the panel script behind them; nothing here reaches the network."""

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
from tests.test_web_static import STATIC, _run_panel_script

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
    await view.prepareTraining(row);
    await view.reviewTraining();
    await view.approveTraining();
    assert.equal(view.datasetError("d1", "train"), "it may be running");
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
    chart = {"points": [], "spacing": 50, "first": 0, "steps": 2000}
    monkeypatch.setattr(trainruns, "metrics", lambda i: {**chart, "id": i})
    answer = client.get(f"/api/training/{RUN['id']}/metrics")
    assert answer.status_code == 200 and answer.json()["spacing"] == 50
    assert answer.json()["id"] == RUN["id"]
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
      return key ? answer[key] : respond({});
    };
    globalThis.location = { hash: "" };
    view.operator = true;
    view.datasets = [{ dataset_id: "d1", name: "demo", hub_revision: "a".repeat(40) }];
    view.page = "datasets";
    view.selected = "id:d1";
    const row = view.datasetRows()[0];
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
    await view.prepareTraining(row);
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
    assert.equal(location.hash, "#/jobs");
    """
    )


def test_a_changed_price_is_shown_again_instead_of_started():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap),
      "/start": respond({ error: "changed", review: true }, 409) };
    await view.prepareTraining(row);
    await view.reviewTraining();
    answer["/preview"] = respond({ plan: { max_usd: "3.00", approval: "c" } });
    await view.approveTraining();
    assert.equal(view.trainReview.plan.max_usd, "3.00");
    assert.ok(view.datasetError("d1", "train"));
    assert.equal(location.hash, "");
    """
    )


def test_editing_leaving_or_losing_control_drops_the_review():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await view.prepareTraining(row);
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
    assert.ok(view.datasetError("d1", "train").includes("over the limit"));
    """
    )


def test_an_answer_after_control_was_lost_opens_no_question():
    _run_panel_script(
        SETUP
        + """
    answer = { "/hardware": respond(hardware), "/preview": respond(cheap) };
    await view.prepareTraining(row);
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


def test_leaving_the_jobs_page_stops_asking():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", dataset: "demo", state: "running", steps: 2000, open: true };
    view.page = "jobs";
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
    view.page = "jobs";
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
    view.page = "jobs";
    answer = { "/api/training": respond({ runs: [run] }),
      "/refresh": respond({ runs: [{ ...run, step: 1000 }] }) };
    await view.loadTraining();
    assert.equal(view.training[0].step, 1000);
    assert.equal(timers.filter((t) => t.ms === 30000).length, 1);
    const row1 = view.trainingRows()[0];
    assert.ok(row1.active && row1.note.includes("1000 / 2000"));
    view.training = [{ ...run, check_error: "offline" }];
    assert.ok(view.trainingRows()[0].problem.includes("offline"));
    view.training = [{ ...run, state: "done", output_state: "missing" }];
    assert.ok(view.trainingRows()[0].bad);
    view.training = [{ ...run, state: "done", output_state: "pending" }];
    assert.ok(view.trainingRows()[0].problem.includes("not confirmed"));
    view.training = [{ ...run, state: "submission_unknown" }];
    assert.ok(view.trainingRows()[0].bad && !view.trainingRows()[0].canCancel);
    view.operator = false; // a viewer sees the list but asks nothing
    calls.length = 0;
    await view.loadTraining();
    assert.ok(!calls.some(([url]) => url.endsWith("/refresh")));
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
    view.page = "jobs";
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
    for (const part of ["920 / 2000 (46%)", "1 h 6 min so far", "about 1 h 21 min left (estimate)",
      "about $0.07 of at most $0.41"]) assert.ok(shown.note.includes(part), shown.note);
    assert.equal(shown.problem, "");
    assert.equal(JSON.stringify(shown.chart),
      JSON.stringify({ id: "1", points: chart.points, spacing: 50, first: 0, last: 2000, bad: 0 }));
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


def test_the_chart_is_asked_for_only_when_it_is_shown_and_has_news():
    _run_panel_script(
        SETUP
        + RUNNING
        + """
    await view.loadTraining();
    await view.loadTraining();
    assert.equal(asked(), 1);
    list({ ...run, loss_step: 950 });
    await view.loadTraining();
    assert.equal(asked(), 2);
    await view.toggleTrainingChart("1"); // closed: no more questions
    list({ ...run, loss_step: 1000 });
    await view.loadTraining();
    assert.equal(asked(), 2);
    assert.equal(view.trainingRows()[0].chart, null);
    // open when it ends: it stays open
    view.trainChartOpen = {};
    await view.loadTraining();
    list({ ...run, state: "done", output_state: "verified", open: false });
    await view.loadTraining();
    assert.ok(view.trainingRows()[0].chart);
    // one that ended before starts closed, and opens when asked to
    view.trainChartOpen = {};
    list({ ...run, state: "done", output_state: "verified", open: false });
    await view.loadTraining();
    assert.equal(view.trainingRows()[0].chart, null);
    await view.toggleTrainingChart("1");
    assert.equal(view.trainingRows()[0].chart.points.length, 1);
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
    assert.equal(view.trainingRows()[0].chart.points.length, 1);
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
    assert.equal(view.trainingRows()[0].chart.points.length, 1);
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
    assert.equal(view.trainingRows()[0].chart.points[0].step, 1000);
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
    assert.equal(view.trainingRows()[0].chart, null);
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


def test_keys_in_a_chart_are_not_for_the_recording_but_space_stops():
    _run_panel_script("""
    const seen = [];
    Object.assign(view, { estop: () => seen.push("STOP"), recordNext: () => seen.push("NEXT"),
      askRerecord: () => seen.push("REDO"), askStop: () => seen.push("END"),
      setupMode: () => false, recordingActive: () => true });
    for (const tagName of ["DIV", "BUTTON"]) { // the plot, and the buttons of a training
      const closest = (list) => (list.split(", ").includes(".trainings") ? {} : null);
      const target = { tagName, closest };
      for (const key of ["ArrowLeft", "ArrowRight", "Enter", "Escape"]) {
        view.onKey({ key, code: key, target, preventDefault() {} });
      }
      assert.equal(seen.join(), "");
      view.onKey({ key: " ", code: "Space", target, preventDefault() {} });
      assert.equal(seen.splice(0).join(), "STOP");
    }
    """)


def test_every_button_of_a_training_is_in_the_list_the_recording_leaves_alone():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    block = html[html.index('<ul class="jobs trainings">') :]
    block = block[: block.index("</ul>")]
    for part in ("toggleTrainingChart", "toggleTrainingLog", 'class="loss"', "askCancelTraining"):
        assert part in block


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
    html = (STATIC / "index.html").read_text(encoding="utf-8")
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
    view.page = "jobs";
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


def test_send_and_train_are_open_steps_of_the_workflow():
    _run_panel_script("""
    const steps = view.flowSteps();
    assert.ok(steps.every((s) => s.state !== "soon"));
    assert.equal(steps[4].href, "#/datasets");
    """)
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for part in ("prepareTraining(", "reviewTraining()", "approveTraining()", "trainingRows()"):
        assert part in html
    for field in (
        "max_usd",
        "local_changes",
        "maybe_running",
        "minutes",
    ):
        assert f"trainReview.plan.{field}" in html
    # in the drawer of a dataset and in the one of a model
    assert html.count("f in trainingFacts(trainReview.plan)") == 2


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
    const go = async (hash) => { location.hash = hash; view.route(); await settle(); };
    const settle = async () => { for (let i = 0; i < 20; i++) await null; };
    view.operator = true;
    view.$refs = {};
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
    await go("#/models");
    const rows = view.modelRows();
    assert.equal(rows.map((r) => r.id).join(), "1,2,5");
    assert.equal(rows[0].steps, "2000");
    assert.ok(rows[1].state.includes("1000"));
    assert.equal(rows[2].parentHref, "#/models/1");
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
    await go("#/models/1");
    const model = view.selectedModel();
    assert.equal(model.id, "1");
    assert.ok(view.canResume(model) && view.canFinetune(model));
    await view.prepareModelTraining(model, "resume");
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
    assert.equal(location.hash, "#/jobs");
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
    await go("#/models/1");
    const model = view.selectedModel();
    assert.ok(!view.canResume(model) && view.canFinetune(model));
    assert.equal(view.trainableDatasets().map((d) => d.id).join(), "d1"); // only what is on the Hub
    await view.prepareModelTraining(model, "finetune");
    view.trainForm.dataset_id = "d1";
    await view.reviewTraining();
    const [, , body] = calls.find(([url]) => url.endsWith("/preview"));
    assert.equal([body.dataset_id, body.dataset, body.parent].join(), "d1,demo,1");
    assert.equal(body.options.batch_size, 8);
    assert.ok(view.datasetError("model:1", "train").includes("1280x720"));
    assert.equal(view.trainReview, null);
    """
    )


def test_a_model_that_is_gone_offers_nothing():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1")), "/1/model": respond({ error: "not found" }, 409) };
    await go("#/models/1");
    const model = view.selectedModel();
    assert.ok(!view.canResume(model) && !view.canFinetune(model));
    assert.ok(view.modelProblem(model).includes("not found"));
    """
    )


def test_leaving_a_model_drops_its_form_and_a_late_answer():
    _run_panel_script(
        MODELS
        + """
    answer = { "/api/training": list(made("1"), made("2")), "/hardware": respond(hardware),
      "/1/model": holds("1", 2000), "/2/model": holds("2", 2000), "/preview": respond(cheap) };
    await go("#/models/1");
    const waiting = view.prepareModelTraining(view.selectedModel(), "resume");
    await go("#/models/2");
    await waiting;
    assert.equal(view.trainForm, null);
    await view.prepareModelTraining(view.selectedModel(), "resume");
    await view.reviewTraining();
    assert.ok(view.trainReview);
    view.onKey({ key: "Escape", target: {}, preventDefault() {} });
    assert.equal(view.trainReview, null);
    view.onKey({ key: "Escape", target: {}, preventDefault() {} });
    assert.equal(location.hash, "#/models");
    view.route();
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
    await go("#/models/1");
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
    await go("#/models/1");
    await go("#/models/2");
    answer["/1/model"] = holds("1", 3000);
    await go("#/models/1");
    late(holds("1", 2000));
    await settle();
    assert.equal(view.modelInfo.checkpoint_step, 3000);
    """
    )


def test_keys_in_the_list_of_models_are_not_for_the_recording_but_space_stops():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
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

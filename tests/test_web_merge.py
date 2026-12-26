"""Compare and merge datasets from the panel."""

import json
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab.jobs import Store
from armlab.jobs.manager import JobManager
from armlab.recording import (
    append_problem,
    dataset_id,
    list_datasets,
    read_sidecar,
    write_sidecar,
)
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from armlab.worker import Worker
from tests import panel_page
from tests.test_dataset_compare import FIXTURE
from tests.test_panel_sessions import ORIGIN, issue, tab
from tests.test_web_app import FakeWorker
from tests.test_web_static import _run_panel_script

CHECK = "/api/datasets/merge/check"
REAL = {"source": "real", "calibration": {"follower": "a" * 64}}
SIM = {"source": "sim", "sim": {"scene_id": "s"}, "calibration": {"follower": "s"}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    return tmp_path


@pytest.fixture
def state():
    return SimpleNamespace(recording=None, model=False)


@pytest.fixture
def jobs(home, state):
    return JobManager(
        Store(home / "jobs"), recording=lambda: state.recording, model_running=lambda: state.model
    )


@pytest.fixture
def worker(home):
    worker = FakeWorker()
    root, other = home / "sets", home / "other"
    worker.device = SimpleNamespace(
        datasets=SimpleNamespace(write_root=str(root), read_roots=[str(other)])
    )
    worker.datasets = lambda: list_datasets(root, [str(other)])
    for name in ("job_params", "_merge_params"):
        setattr(worker, name, getattr(Worker, name).__get__(worker))
    return worker


@pytest.fixture
def api(worker, jobs, monkeypatch):
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    with TestClient(create_app(worker, sessions=None, jobs=jobs), base_url=ORIGIN) as client:
        yield client


@pytest.fixture
def make(home):
    def make(name, side=REAL, *, shift=0.0, root="sets"):
        """A dataset of two episodes; ``shift`` gives it joint values of its own."""
        path = home / root / name
        shutil.copytree(FIXTURE, path)
        if shift:
            pa, pq = pytest.importorskip("pyarrow"), pytest.importorskip("pyarrow.parquet")
            for file in path.glob("data/*/*.parquet"):
                table = pq.ParquetFile(file).read()
                place = table.column_names.index("observation.state")
                field = table.schema.field(place)
                moved = [[v + shift for v in row] for row in table.column(place).to_pylist()]
                pq.write_table(table.set_column(place, field, pa.array(moved, field.type)), file)
        write_sidecar(path, {"recording_status": "complete", "episodes_saved": 2, **side})
        return {"name": name, "dataset_id": dataset_id(path)}

    return make


def submit(api, name, *datasets, **body):
    params = {"datasets": list(datasets)}
    return api.post(
        "/api/jobs", json={"kind": "merge_datasets", "dataset": name, "params": params, **body}
    )


# ---------------------------------------------------------------- the check


def test_check_says_what_a_merge_would_give(api, make, home):
    pytest.importorskip("av")
    a, b = make("a"), make("b", SIM, shift=1)
    before = {p: p.read_bytes() for p in home.glob("sets/**/*") if p.is_file()}
    reply = api.post(CHECK, json={"datasets": [a, b]})
    assert reply.status_code == 200, reply.text
    plan = reply.json()["plan"]
    assert plan["episodes"] == 4 and plan["blockers"] == [] and plan["ask"] == []
    assert set(plan["by_source"]) == {"real", "sim"} and "50% of the frames" in plan["summary"]
    assert str(home) not in reply.text
    assert before == {p: p.read_bytes() for p in home.glob("sets/**/*") if p.is_file()}


def test_check_gives_every_reason(api, make):
    pytest.importorskip("av")
    plan = api.post(CHECK, json={"datasets": [make("a"), make("b")]}).json()["plan"]
    assert not plan["ok"] and any("same 2 episodes" in text for text in plan["blockers"])


def test_check_asks_where_a_dataset_was_recorded(api, make):
    pytest.importorskip("av")
    unknown = {k: v for k, v in REAL.items() if k != "source"}
    a, b = make("a", unknown), make("b", SIM, shift=1)
    plan = api.post(CHECK, json={"datasets": [a, b]}).json()["plan"]
    assert plan["ask"] == [a["dataset_id"]] and not plan["ok"]
    assert plan["blockers"] == [] and plan["summary"] is None
    assert not any("not recorded" in text for text in plan["warnings"])  # it is asked instead
    plan = api.post(CHECK, json={"datasets": [{**a, "source": "real"}, b]}).json()["plan"]
    assert plan["ask"] == [] and "2 real + 2 simulated" in plan["summary"]


def test_datasets_of_one_name_are_told_apart(api, make):
    pytest.importorskip("av")
    unknown = {k: v for k, v in REAL.items() if k != "source"}
    a, b = make("a", SIM), make("a", unknown, shift=1, root="other")
    assert a["dataset_id"] != b["dataset_id"]
    plan = api.post(CHECK, json={"datasets": [a, b]}).json()["plan"]
    assert plan["ask"] == [b["dataset_id"]]


BAD = {
    "a path": lambda a, b: [{**a, "path": "/etc"}, b],
    "an unknown field": lambda a, b: [{**a, "x": 1}, b],
    "no id": lambda a, b: [{"name": "a"}, b],
    "one": lambda a, b: [a],
    "none": lambda a, b: [],
    "twice": lambda a, b: [a, b, a],
    "no list": lambda a, b: "a",
    "no objects": lambda a, b: ["a", "b"],
    "wrong types": lambda a, b: [{"name": 1, "dataset_id": []}, b],
    "an unknown source": lambda a, b: [{**a, "source": "mixed"}, b],
    "a source of another type": lambda a, b: [{**a, "source": ["real"]}, b],
}


@pytest.mark.parametrize("case", BAD)
def test_a_bad_request_is_refused(api, make, case):
    datasets = BAD[case](make("a"), make("b"))
    assert api.post(CHECK, json={"datasets": datasets}).status_code == 400
    assert submit(api, "all", params={"datasets": datasets}).status_code == 400
    assert api.get("/api/jobs").json()["jobs"] == []


def test_paths_and_unknown_options_are_refused(api, make):
    a, b = make("a"), make("b")
    for extra in ({"path": "/etc"}, {"paths": ["/etc"]}, {"write_root": "/etc"}, {"given": []}):
        assert api.post(CHECK, json={"datasets": [a, b], **extra}).status_code == 400
        assert submit(api, "all", params={"datasets": [a, b], **extra}).status_code == 400
    assert submit(api, "all", a, b, dataset_id=a["dataset_id"]).status_code == 400
    assert api.post(CHECK, content=b"[").status_code == 400


def test_a_dataset_that_changed_must_be_selected_again(api, make):
    a, b = make("a"), make("b")
    gone = {**b, "dataset_id": "0" * 64}
    for reply in (api.post(CHECK, json={"datasets": [a, gone]}), submit(api, "all", a, gone)):
        assert reply.status_code == 409 and "select it again" in reply.json()["error"]


def test_nothing_is_checked_or_started_while_the_arm_is_in_use(api, make, state):
    both = [make("a"), make("b")]
    for field, value, why in (("recording", "x", "recording"), ("model", True, "running model")):
        setattr(state, field, value)
        for reply in (api.post(CHECK, json={"datasets": both}), submit(api, "all", *both)):
            assert reply.status_code == 409 and why in reply.json()["error"]
        setattr(state, field, None)


def test_a_dataset_another_job_works_on_is_not_checked(api, make, jobs, home):
    a, b = make("a"), make("b")
    jobs.submit("delete_episodes", "a", {"path": str(home / "sets/a"), "episodes": [0]})
    reply = api.post(CHECK, json={"datasets": [a, b]})
    assert reply.status_code == 409 and "working on 'a'" in reply.json()["error"]


def test_only_the_tab_with_control_may_check(worker, jobs, make):
    sessions = PanelSessions()
    body = {"datasets": [make("a"), make("b")]}
    with TestClient(create_app(worker, sessions=sessions, jobs=jobs), base_url=ORIGIN) as client:
        viewer = tab(client, issue(client, sessions))
        assert client.post(CHECK, headers=viewer, json=body).status_code == 403


@pytest.mark.parametrize(
    ("answer", "status", "text"),
    [
        ({"missing": "No module named 'av'"}, 503, "No module named 'av'"),
        ({"error": "meta/info.json is missing or unreadable in a"}, 409, "unreadable in a"),
        (None, 409, "could not be compared"),  # it died
    ],
)
def test_a_check_that_fails_says_why(api, make, monkeypatch, answer, status, text):
    script = f"print({json.dumps(json.dumps(answer))})" if answer else "raise SystemExit(3)"
    monkeypatch.setattr("armlab.web.mergecheck.MergeCheck.COMMAND", (sys.executable, "-c", script))
    reply = api.post(CHECK, json={"datasets": [make("a"), make("b")]})
    assert reply.status_code == status and text in reply.json()["error"]


def test_a_lerobot_that_does_not_fit_is_named(monkeypatch, make, home):
    pytest.importorskip("av")
    from armlab.hw import lerobot_compat
    from armlab.jobs import merge_datasets

    monkeypatch.setattr(lerobot_compat, "installed_version", lambda: "0.4.4")
    make("a"), make("b", shift=1)
    paths = [str(home / "sets" / name) for name in "ab"]
    plan = merge_datasets.check(
        {"paths": paths, "dataset_ids": ["1", "2"], "write_root": str(home), "given": [None] * 2}
    )
    assert plan["problems"] == [lerobot_compat.problem("0.4.4")] and not plan["ok"]


def test_a_newer_check_ends_the_older_one(monkeypatch):
    from armlab.jobs.manager import Refused
    from armlab.web.mergecheck import MergeCheck

    monkeypatch.setattr(
        "armlab.web.mergecheck.MergeCheck.COMMAND",
        (
            sys.executable,
            "-c",
            "import json,sys,time; d=json.load(sys.stdin); time.sleep(d['s']); "
            "print(json.dumps({'plan': d}))",
        ),
    )
    check, seen = MergeCheck(), []

    def slow():
        try:
            check.run({"s": 60})
        except Refused as exc:
            seen.append(str(exc))

    thread = threading.Thread(target=slow)
    thread.start()
    while check._proc is None:
        time.sleep(0.01)
    started = time.monotonic()
    assert check.run({"s": 0}) == {"s": 0}
    thread.join(10)
    assert seen and "newer" in seen[0] and time.monotonic() - started < 10


# ---------------------------------------------------------------- the job


def test_a_merge_is_queued_with_what_was_selected(api, make, jobs, home):
    a, b = make("a"), make("b", root="other")
    reply = submit(api, "all", {**a, "source": "real"}, b)
    assert reply.status_code == 202, reply.text
    (record,) = jobs.store.list()
    assert record["kind"] == "merge_datasets" and record["dataset"] == "all"
    assert record["params"] == {
        "paths": [str(home / "sets/a"), str(home / "other/b")],
        "dataset_ids": [a["dataset_id"], b["dataset_id"]],
        "names": ["a", "b"],
        "given": ["real", None],
        "write_root": str(home / "sets"),
        "name": "all",
    }
    listed = api.get("/api/jobs")
    assert listed.json()["jobs"][0]["sources"] == ["a", "b"]
    assert str(home) not in listed.text + reply.text
    assert submit(api, "more", a, b).status_code == 409  # in use now


@pytest.mark.parametrize(("name", "status"), [("b", 409), ("Bad", 400), ("", 400), (None, 400)])
def test_the_name_must_be_free_and_valid(api, make, name, status):
    assert submit(api, name, make("a"), make("b")).status_code == status
    assert api.get("/api/jobs").json()["jobs"] == []


def test_the_check_is_not_a_job(api, make):
    a, b = make("a"), make("b")
    for body in (
        {"kind": "merge_check", "dataset": "all", "params": {"datasets": [a, b]}},
        {"kind": "delete_episodes", **a, "params": {"datasets": [a, b]}},
    ):
        body.pop("name", None)
        assert api.post("/api/jobs", json=body).status_code in (400, 409)
    assert api.get("/api/jobs").json()["jobs"] == []


# ---------------------------------------------------------------- mixed datasets


ROWS = [
    {"index": 0, "source": "real", "from": {"digest": "1" * 64, "episode": 0}},
    {
        "index": 1,
        "source": "sim",
        "sim": {"success": True},
        "from": {"digest": "2" * 64, "episode": 4},
    },
]
MIXED = {
    **REAL,
    "source": "mixed",
    "merged": {
        "sources": [
            {"name": "pencil", "digest": "1" * 64, "episodes": 9, "source": "real"},
            {"name": "cube", "digest": "2" * 64, "episodes": 9, "source": "sim"},
            {"name": "gone", "digest": "3" * 64, "episodes": 9, "source": "sim"},
        ]
    },
    "episodes": ROWS,
}


def test_the_list_tells_what_a_merged_dataset_is_made_of(worker, make):
    make("m", MIXED), make("a")
    rows = {row["name"]: row for row in worker.datasets()}
    assert rows["m"]["source"] == "mixed"
    assert rows["m"]["merged"] == {  # as it is now: episodes may have been deleted since
        "sources": [
            {"name": "pencil", "source": "real", "episodes": 1},
            {"name": "cube", "source": "sim", "episodes": 1},
        ],
        "by_source": {"real": 1, "sim": 1},
    }
    assert rows["m"]["successes"] == {"known": 1, "in_bin": 1}
    assert rows["a"]["source"] == "real" and rows["a"]["merged"] is None


@pytest.mark.parametrize(
    "side",
    [
        {"merged": 3},
        {"merged": {"sources": 3}, "episodes": 3},
        {"merged": {"sources": [1, {"digest": []}]}, "episodes": [1, {"index": 0, "from": 1}]},
        {"merged": {}, "episodes": [{"index": 0, "source": [], "from": {"digest": []}}]},
        {"source": ["mixed"]},
    ],
)
def test_a_damaged_record_does_not_break_the_list(worker, make, side):
    make("m", side)
    (row,) = worker.datasets()
    assert row["source"] is None


@pytest.mark.parametrize("source", ["real", "mock", "sim"])
@pytest.mark.parametrize("record", ["merged", "without"])
def test_recording_never_continues_a_mixed_dataset(make, home, source, record):
    """Also one whose record lost that it was merged."""
    side = dict(MIXED)
    if record == "without":
        del side["merged"]
    make("m", side)
    sim = {"scene_id": "s"}
    for now in (source, None):
        if now is None and record == "without":
            continue  # without a source it is not compared
        assert append_problem(home / "sets/m", 30, REAL["calibration"], source=now, sim=sim), (
            "must be refused"
        )


def test_a_model_of_a_mixed_dataset_is_still_checked(make, home):
    from armlab import policymodels

    make("m", {**MIXED, "calibration": {}})
    with pytest.raises(ValueError, match="calibrated"):
        policymodels._calibration(home / "sets/m")
    make("n", {**MIXED, "episodes": ROWS[:1]})
    with pytest.raises(ValueError, match="which of its episodes are real"):
        policymodels._real_episodes(home / "sets/n")


def test_there_is_one_list_of_sources():
    from armlab import recording, transfer_files

    assert recording.SOURCES is transfer_files.SOURCES


def test_an_import_drops_a_source_nobody_knows(home, make):
    from tests.test_dataset_merge import import_folder

    for n, (source, kept) in enumerate(
        [("sim", "sim"), ("mixed", "mixed"), ("made up", None), (["real"], None)]
    ):
        make(f"s{n}", {**MIXED, "source": source})
        side = read_sidecar(import_folder(home / f"sets/s{n}", home / f"in{n}", "back"))
        assert side.get("source") == kept and ("source" in side) == (kept is not None)


# ---------------------------------------------------------------- the panel


PANEL = """
  view.connected = view.operator = true; view.page = "datasets"; view.datasetsLoaded = true;
  const row = (name, more = {}) => ({ name, dataset_id: "id-" + name, path: "/d/" + name,
    root_kind: "write", source: "real", episodes: 2, frames: 60, fps: 30, cameras: ["front"],
    recording_status: "complete", ...more });
  view.datasets = [row("a"), row("b"), row("c", { source: null }),
    row("open", { recording_status: "in_progress" }), row("m", { source: "mixed" })];
  const plan = (more = {}) => ({ ok: true, episodes: 4, frames: 120, blockers: [], warnings: [],
    problems: [], ask: [], by_source: {}, summary: null, bytes: 1000, ...more });
  const answer = (body, ok = true, status = 200) => ({ ok, status, json: async () => body });
  const calls = [];
  let reply = async () => answer({ plan: plan() });
  globalThis.fetch = async (url, options = {}) => {
    if (options.method !== "POST") return answer({ jobs: [], datasets: view.datasets });
    calls.push({ url: String(url), body: JSON.parse(options.body) });
    return reply(calls.length);
  };
  globalThis.location = { hash: "#/datasets/merge" };
  const wait = async () => { timers.at(-1).fn(); for (let i = 0; i < 20; i++) await null; };
  view.enterDatasetMerge();
"""


def panel(script):
    _run_panel_script(PANEL + script)


def test_the_address_opens_and_leaves_the_view():
    panel("""
      view.leaveDatasetMerge();
      view.routeDataset("merge", true);
      assert.equal(view.datasetMerge, true); assert.equal(view.selected, null);
      view.toggleMerge("id-a");
      view.routeDataset(null, true);
      assert.equal(view.datasetMerge, false); assert.equal(view.mergeChosen.length, 0);
      view.routeDataset("merge", true); view.routeDataset("add", true);
      assert.deepEqual([view.datasetMerge, view.datasetAdd], [false, true]);
      view.routeDataset("merge", true);
      assert.deepEqual([view.datasetMerge, view.datasetAdd], [true, false]);
    """)
    html = panel_page.html()
    assert "!selected && !datasetAdd && !datasetMerge" in html
    button = html.split('@click="openDatasetMerge()"')[0].rsplit("<button", 1)[1]
    assert 'x-show="datasets.length >= 2"' in button


def test_two_chosen_datasets_are_checked():
    panel("""
      view.toggleMerge("id-a");
      assert.equal(timers.length, 0); assert.equal(view.mergeWhy(), T.merge.choose);
      view.toggleMerge("id-open");
      assert.deepEqual([...view.mergeChosen], ["id-a"],
        "a dataset being recorded cannot be chosen");
      view.toggleMerge("id-b"); await wait();
      assert.equal(calls[0].url, "/api/datasets/merge/check");
      assert.deepEqual(calls[0].body, { datasets: [{ name: "a", dataset_id: "id-a" },
        { name: "b", dataset_id: "id-b" }] });
      assert.equal(view.mergeStatus(), "These datasets can be merged: 4 episodes, 120 frames.");
      assert(view.mergePlan.ok); assert.equal(view.mergeWhy(), T.merge.needName);
      view.mergeName = "a"; assert.equal(view.mergeWhy(), T.datasetExists);
      view.mergeName = "No"; assert.equal(view.mergeWhy(), T.datasetBad);
      view.mergeName = "all"; assert.equal(view.mergeCanStart(), true);
    """)


def test_an_answer_about_another_choice_is_dropped():
    panel("""
      const waiting = [];
      reply = () => new Promise((resolve) => waiting.push(resolve));
      view.toggleMerge("id-a"); view.toggleMerge("id-b"); await wait();
      view.toggleMerge("id-m"); assert.equal(view.mergePlan, null); await wait();
      waiting[1](answer({ plan: plan({ episodes: 6 }) })); for (let i = 0; i < 20; i++) await null;
      waiting[0](answer({ plan: plan({ episodes: 4 }) })); for (let i = 0; i < 20; i++) await null;
      assert.equal(view.mergePlan.episodes, 6); assert.equal(view.mergeChecking, false);
      view.mergeName = "all";
      view.toggleMerge("id-m");
      assert.equal(view.mergePlan, null, "the old answer goes away at once");
      assert.equal(view.mergeCanStart(), false);
      await wait(); view.leaveDatasetMerge();
      waiting[2](answer({ plan: plan() })); for (let i = 0; i < 20; i++) await null;
      assert.equal(view.mergePlan, null);
    """)


def test_a_reason_against_it_is_shown_and_holds_the_button():
    panel("""
      view.mergeName = "all";
      reply = async () => answer({ plan: plan({ ok: false, blockers: ["Frame rates differ."] }) });
      view.toggleMerge("id-a"); view.toggleMerge("id-b"); await wait();
      assert.equal(view.mergeCanStart(), false); assert.equal(view.mergeWhy(), T.merge.blocked);
      assert(view.mergeFindings().some((f) => f.tone === "bad" && f.text ===
        "Frame rates differ."));
      reply = async () => answer({ plan: plan({ ok: false, problems:
        ["Merging needs LeRobot 0.7."] }) });
      view.checkMergeAgain(); await wait();
      assert.equal(view.mergeCanStart(), false);
      assert(view.mergeFindings().some((f) => f.text === "Merging needs LeRobot 0.7."));
      reply = async () => answer({ error: "finish the recording first" }, false, 409);
      view.checkMergeAgain(); await wait();
      assert.equal(view.mergeError, "finish the recording first");
      assert.equal(view.mergeCanStart(), false); assert(view.mergeWhy());
      reply = async () => { throw new Error("offline"); };
      view.checkMergeAgain(); await wait();
      assert.equal(view.mergeError, T.netError); assert.equal(view.mergeChecking, false);
    """)


def test_an_unknown_source_is_asked_and_never_assumed():
    panel("""
      view.mergeName = "all";
      reply = async (n) => answer({ plan: n === 1 ? plan({ ok: false, ask: ["id-c"] }) : plan() });
      view.toggleMerge("id-a"); view.toggleMerge("id-c"); await wait();
      let [question] = view.mergeQuestions();
      assert.equal(question.text, "Where was c recorded?"); assert.equal(question.source, "");
      assert.equal(view.mergeWhy(), T.merge.answer);
      view.setMergeSource("id-c", "sim");
      assert.equal(view.mergeQuestions().length, 1, "it stays, so that it can be changed");
      assert.equal(view.mergeCanStart(), false, "not before the check with this answer");
      await wait();
      assert.deepEqual(calls[1].body.datasets[1], { name: "c", dataset_id: "id-c", source: "sim" });
      assert.equal(view.mergeQuestions()[0].source, "sim"); assert(view.mergeCanStart());
      await view.startMerge({ detail: 1 });
      assert.equal(calls[2].body.params.datasets[1].source, "sim");
      view.enterDatasetMerge();
      view.toggleMerge("id-a"); view.toggleMerge("id-c"); await wait();
      view.setMergeSource("id-c", "sim"); view.toggleMerge("id-b");
      assert.equal(view.mergeQuestions().length, 0, "another choice asks again");
    """)


def test_a_double_click_starts_one_merge():
    panel("""
      view.toggleMerge("id-a"); view.toggleMerge("id-b"); await wait(); calls.length = 0;
      view.mergeName = " all ";
      let done; reply = () => new Promise((resolve) => { done = resolve; });
      const first = view.startMerge({ detail: 1 });
      await view.startMerge({ detail: 2 }); await view.startMerge({ detail: 1 });
      done(answer({ id: "1" }, true, 202)); await first;
      assert.equal(calls.length, 1);
      assert.deepEqual(calls[0], { url: "/api/jobs", body: { kind: "merge_datasets", dataset: "all",
        params: { datasets: [{ name: "a", dataset_id: "id-a" }, { name: "b", dataset_id: "id-b"
        }] } } });
      assert.equal(location.hash, "#/activity");
    """)


def test_a_refused_start_says_why_and_keeps_the_choice():
    panel("""
      view.toggleMerge("id-a"); view.toggleMerge("id-b"); await wait();
      view.mergeName = "all";
      reply = async () => answer({ error: "A dataset with this name already exists." }, false, 409);
      await view.startMerge({ detail: 1 });
      assert.equal(view.mergeStartError, "A dataset with this name already exists.");
      assert.equal(view.mergeChosen.length, 2); assert.equal(location.hash, "#/datasets/merge");
      view.operator = false;
      assert.equal(view.mergeWhy(), T.viewOnlyWhy); view.toggleMerge("id-a");
      assert.equal(view.mergeChosen.length, 2);
    """)


def test_a_chosen_dataset_that_is_gone_is_not_merged():
    panel("""
      for (const id of ["id-a", "id-b", "id-m"]) view.toggleMerge(id);
      await wait(); view.mergeName = "all"; assert(view.mergeCanStart());
      view.datasets = view.datasets.filter((d) => d.name !== "m");
      view.refreshMerge();
      assert.deepEqual([...view.mergeChosen], ["id-a", "id-b"]);
      assert.equal(view.mergePlan, null); await wait();
      assert.equal(calls.at(-1).body.datasets.length, 2);
    """)


def test_the_search_never_hides_what_is_chosen():
    panel("""
      view.toggleMerge("id-a"); view.mergeQuery = "b";
      assert.deepEqual(view.mergeRows().map((r) => r.name), ["a", "b"]);
      const open = (view.mergeQuery = "", view.mergeRows().find((r) => r.name === "open"));
      assert.equal(open.why, T.whyOpenSession);
    """)


def test_a_mixed_dataset_is_labelled_and_explained():
    panel("""
      view.datasets = [row("m", { source: "mixed", episodes: 20, successes: { known: 4, in_bin: 3 },
        merged: { by_source: { real: 15, sim: 5 }, sources: [
          { name: "pencil", source: "real", episodes: 15 }, { name: null, source: "sim",
        episodes: 5 }] } }),
        row("k", { source: "mixed", merged: { by_source: { real: 1, mock: 1 }, sources: [] } }),
        row("a")];
      const [m, k, a] = view.datasetRows();
      assert.deepEqual([m.sourceTag, k.sourceTag, a.sourceTag], ["Sim + real", "Mixed sources",
        ""]);
      assert.equal(m.canContinue, false); assert.equal(m.canEdit, true);
        assert.equal(a.canContinue, true);
      const fact = (d, label) => view.datasetDetails(d).find((f) => f.label === label)?.value;
      assert.equal(fact(m, T.merge.from), "pencil (15 episodes), unnamed dataset (5 episodes)");
      assert.equal(fact(m, T.recordedWith), "Real arm (15 episodes), Simulated arm (5 episodes)");
      assert.equal(fact(m, T.simResult),
        "3 of 4 episodes ended with the cube in the bin (1 without a result)");
      assert.equal(fact(a, T.merge.from), undefined);
      assert.equal(fact(a, T.recordedWith), undefined);
    """)
    html = panel_page.html()
    assert html.count('x-show="d.sourceTag" x-text="d.sourceTag"') == 2


def test_activity_names_the_datasets():
    panel("""
      view.jobs = [
        { id: "1", kind: "merge_datasets", dataset: "all", sources: ["a", "b"], state: "running" },
        { id: "2", kind: "merge_datasets", dataset: "x", sources: ["a"], state: "done" },
        { id: "3", kind: "merge_datasets", dataset: "y", sources: null, state: "lost" },
        { id: "4", kind: "delete_episodes", dataset: "a", state: "running" }];
      const [run, done, lost, other] = view.jobRows();
      assert.equal(run.kind, "Merge datasets"); assert.equal(run.from, "From a, b");
      assert.equal(done.href, "#/datasets/x"); assert(lost.note.includes(T.jobDataSafe));
      assert.deepEqual([lost.from, other.from], ["", ""]);
    """)
    assert 'x-show="j.from" x-text="j.from"' in panel_page.html()


def test_the_view_can_be_used_without_a_mouse():
    html = panel_page.html()
    view = html.split('<template x-if="datasetMerge">')[1].split("<!-- merge end -->")[0]
    assert "<fieldset" in view and "<legend" in view and 'type="checkbox"' in view
    assert 'role="status"' in view and 'aria-describedby="merge-why"' in view
    assert 'for="merge-name"' in view and 'type="radio"' in view


def test_the_job_of_a_panel_request_runs(home, worker, make):
    """What the panel sends, through the queue, into a new dataset."""
    pytest.importorskip("lerobot.datasets.aggregate")
    from armlab.hw import lerobot_compat
    from armlab.jobs import merge_datasets
    from tests.test_dataset_merge import Context

    if lerobot_compat.problem(lerobot_compat.installed_version()):
        pytest.skip("merging needs LeRobot 0.7")
    a, b = make("a"), make("b", SIM, shift=1)
    params = worker.job_params("merge_datasets", "all", {"datasets": [a, b]})
    merge_datasets.run(params, Context())
    row = next(d for d in worker.datasets() if d["name"] == "all")
    assert row["source"] == "mixed" and row["merged"]["by_source"] == {"real": 2, "sim": 2}
    assert Path(home / "sets/a").is_dir()
    shutil.rmtree(home / "sets/b")
    with pytest.raises(Exception, match="select it again"):
        merge_datasets.run({**params, "name": "again"}, Context())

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
from tests.test_dataset_compare import FIXTURE
from tests.test_panel_sessions import ORIGIN, issue, tab
from tests.test_web_app import FakeWorker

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

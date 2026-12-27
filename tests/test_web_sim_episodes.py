"""Make episodes of a simulated scene: what the panel asks for, and what it is told."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab import config, paths
from armlab.agent.runtime import AgentRuntime
from armlab.assistant.scenes import EXAMPLE
from armlab.jobs import Store, sim_generate
from armlab.jobs.manager import JobManager
from armlab.sim import scenefile, settings
from armlab.sim.scenestore import SceneStore
from armlab.web.app import create_app
from tests.test_panel_sessions import ORIGIN
from tests.test_web_app import FakeWorker

ASK = {"name": "made", "scene": "desk", "episodes": 5, "variation": "all"}
OWN = scenefile.validate(EXAMPLE)


@pytest.fixture
def state():
    return SimpleNamespace(recording=None, model=False)


@pytest.fixture
def jobs(tmp_path, monkeypatch, state):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr(sim_generate, "unavailable", lambda: None)
    SceneStore().save("desk", OWN, None)
    jobs = JobManager(Store(), recording=lambda: state.recording, model_running=lambda: state.model)
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    return jobs


@pytest.fixture
def runtime(jobs):
    worker = FakeWorker()
    entry = paths.resolve_device("sim")
    worker.device = config.selected_device(entry.path, sim=True)
    return AgentRuntime(worker, entry=entry)


@pytest.fixture
def api(runtime, jobs):
    with TestClient(create_app(runtime, sessions=None, jobs=jobs), base_url=ORIGIN) as client:
        yield client


def ask(api, **changes):
    return api.post("/api/sim/episodes", json={**ASK, **changes})


def test_it_starts_a_job_with_the_scene_as_it_is(api, jobs):
    answer = ask(api, seed=7)
    assert answer.status_code == 202 and answer.json()["ok"]
    [record] = jobs.store.list()
    assert record["id"] == answer.json()["id"]
    assert record["kind"] == "sim_generate" and record["dataset"] == "made"
    params = record["params"]
    assert params["file"] == scenefile.content(OWN) and params["seed"] == 7
    assert (params["episodes"], params["variation"]) == (5, "all")
    assert params["port"] == int(ORIGIN.rsplit(":", 1)[1])


def test_without_a_seed_no_two_datasets_are_the_same(api, jobs):
    assert ask(api).status_code == ask(api, name="more").status_code == 202
    one, two = (record["params"]["seed"] for record in jobs.store.list())
    assert one != two and max(one, two) < 2_000_000_000


def test_the_gripper_is_turned_as_it_was_chosen(api, jobs, runtime):
    file = paths.sim_settings_file(runtime.entry)
    file.parent.mkdir(parents=True, exist_ok=True)
    settings.save(file, gripper_turn=270)
    assert ask(api).status_code == 202
    assert jobs.store.list()[0]["params"]["gripper_turn"] == 270


def test_a_built_in_scene_works_too(api, jobs):
    assert ask(api, scene="cube").status_code == 202
    assert jobs.store.list()[0]["params"]["task"] == sim_generate.TASKS["cube"]


@pytest.mark.parametrize(
    "changes",
    [
        {"episodes": 0},
        {"episodes": 501},
        {"episodes": True},
        {"episodes": "5"},
        {"episodes": 5.0},
        {"name": "Bad Name"},
        {"name": None},
        {"scene": "nowhere"},
        {"scene": "../x"},
        {"scene": 3},
        {"variation": "much"},
        {"seed": 2_000_000_000},
        {"seed": -1},
        {"seed": True},
        {"port": 1},
    ],
)
def test_what_makes_no_sense_is_refused(api, jobs, changes):
    answer = ask(api, **changes)
    assert answer.status_code == 400 and answer.json()["error"]
    assert jobs.store.list() == []


def test_a_body_that_is_no_object_is_refused(api):
    assert api.post("/api/sim/episodes", content=json.dumps([1])).status_code == 400
    assert api.post("/api/sim/episodes", content="{").status_code == 400


def test_a_name_in_use_is_never_written_over(api, jobs, tmp_path):
    (tmp_path / "data/datasets/made").mkdir(parents=True)
    answer = ask(api)
    assert answer.status_code == 409 and "made" in answer.json()["error"]
    assert ask(api, name="more").status_code == 202
    assert ask(api, name="more").status_code == 409  # it waits, and there is no folder yet


def test_a_scene_whose_task_cannot_be_done_makes_no_episodes(api, jobs):
    far = {"code": "reach", "object": "cube", "message": "Too far away.", "blocking": True}
    SceneStore().keep_check(scenefile.revision(OWN), {"ok": False, "problems": [far]})
    answer = ask(api)
    assert answer.status_code == 409 and "Too far away." in answer.json()["error"]
    assert jobs.store.list() == []


def test_not_while_a_recording_runs(api, state):
    state.recording = "other"
    answer = ask(api)
    assert answer.status_code == 409 and "recording" in answer.json()["error"]


def test_what_is_missing_is_named(api, monkeypatch):
    monkeypatch.setattr(sim_generate, "unavailable", lambda: "install the simulation")
    answer = ask(api)
    assert answer.status_code == 503 and answer.json()["error"] == "install the simulation"


def test_a_real_device_lends_its_cameras_to_the_simulation(api, jobs, runtime):
    runtime._worker.device = config.selected_device(paths.resolve_device("mock").path)
    assert ask(api).status_code == 202
    params = jobs.store.list()[0]["params"]
    assert params["robot"]["type"] == "sim"
    assert all(c["path"].startswith("sim://") for c in params["cameras"].values())


def test_without_a_device_nothing_is_made(api, runtime):
    runtime._worker.device = None
    assert ask(api).status_code == 409

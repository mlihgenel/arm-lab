"""An AI app has episodes made of a simulated scene, and asks how a job goes."""

from types import SimpleNamespace

import anyio
import pytest

from armlab import config, paths
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import episodes, instructions
from armlab.assistant.keys import Key
from armlab.assistant.registry import ONLY_LOOK, Registry
from armlab.assistant.scenes import EXAMPLE
from armlab.jobs import Store, sim_generate
from armlab.jobs.manager import JobManager
from armlab.sim import scenefile
from armlab.sim.scenestore import SceneStore
from tests.test_web_app import FakeWorker

OWN = scenefile.validate(EXAMPLE)


def key(access="act"):
    return Key(id="k", name="Claude", access=access, created_at=0.0)


@pytest.fixture
def state():
    return SimpleNamespace(recording=None)


@pytest.fixture
def jobs(tmp_path, monkeypatch, state):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr(sim_generate, "unavailable", lambda: None)
    SceneStore().save("desk", OWN, None)
    jobs = JobManager(Store(), recording=lambda: state.recording, model_running=lambda: False)
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    return jobs


@pytest.fixture
def call(jobs):
    worker = FakeWorker()
    entry = paths.resolve_device("sim")
    worker.device = config.selected_device(entry.path, sim=True)
    registry = Registry(episodes.tools(AgentRuntime(worker, entry=entry), jobs))

    def call(tool, /, access="act", **arguments):
        episodes.port.set(8123)
        return anyio.run(registry.call, tool, arguments, key(access)).reply

    return call


def make(call, **changes):
    return call("episodes_generate", **{"scene": "desk", "name": "made", "episodes": 5, **changes})


def test_episodes_are_made_in_the_background(call, jobs):
    reply = make(call, variation="place", area={"x": [0.18, 0.2], "y": [-0.05, 0.0]})
    assert reply["ok"], reply
    [record] = jobs.store.list()
    assert reply["result"]["job"] == record["id"] and reply["result"]["episodes"] == 5
    assert record["id"] in reply["link"]
    params = record["params"]
    assert params["file"] == scenefile.content(OWN) and params["variation"] == "place"
    assert params["area"] == {"x": [0.18, 0.2], "y": [-0.05, 0.0]}
    assert params["port"] == 8123 and params["seed"] < 2_000_000_000


def test_a_key_that_may_only_look_makes_none(call, jobs):
    assert make(call, access="look")["error"] == ONLY_LOOK
    assert jobs.store.list() == []


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"episodes": 101}, "100"),
        ({"episodes": 0}, "1"),
        ({"scene": "nowhere"}, "nowhere"),
        ({"name": "Bad Name"}, "name"),
        ({"area": {"x": [0.0, 0.9], "y": [0, 0]}}, "start area"),
        ({"seed": 5}, "seed"),
    ],
)
def test_what_it_cannot_ask_for(call, jobs, changes, why):
    reply = make(call, **changes)
    assert not reply["ok"] and why in reply["error"]
    assert jobs.store.list() == []


def test_a_name_in_use_is_refused_with_one_that_is_free(call, tmp_path):
    for name in ("made", "made-2"):
        (tmp_path / "data/datasets" / name).mkdir(parents=True)
    reply = make(call)
    assert not reply["ok"] and '"made-3"' in reply["error"]


def test_not_while_a_person_records(call, state):
    state.recording = "other"
    assert "recording" in make(call)["error"]


def test_without_the_job_manager_it_says_so(jobs):
    registry = Registry(episodes.tools(AgentRuntime(FakeWorker()), None))
    for name, arguments in (
        ("episodes_generate", {"scene": "desk", "name": "made", "episodes": 5}),
        ("job_read", {"job": "abc"}),
    ):
        reply = anyio.run(registry.call, name, arguments, key()).reply
        assert not reply["ok"] and "went wrong" not in reply["error"]


def test_how_a_job_goes(call, jobs):
    id = make(call)["result"]["job"]
    told = call("job_read", access="look", job=id)["result"]
    assert told["kind"] == "sim_generate" and told["state"] in ("queued", "running")
    assert told["dataset"] == "made"
    record = jobs.store.get(id)
    result = {
        "name": "made",
        "episodes": 5,
        "tries": 6,
        "refused": {"plan": 1},
        "message": "5 of 5",
    }
    record.update(state="done", progress=1.0, result={**result, "secret": "x"}, message="5 of 5")
    jobs.store.write(record)
    told = call("job_read", job=id)["result"]
    assert told["state"] == "done" and told["result"] == result


@pytest.mark.parametrize("kind", ["hub_push", "ssh_send", "pull_model"])
def test_of_other_jobs_it_only_says_how_far_they_are(call, jobs, kind):
    secrets = {"approval": "CODE", "target": "me@host", "path": "/Users/me/x", "repo_id": "me/x"}
    record = jobs.store.new(kind, "pick", secrets)
    record.update(state="failed", message="CODE me@host", phase="downloading", result=secrets)
    jobs.store.write(record)
    reply = call("job_read", job=record["id"])
    assert reply["ok"] and reply["result"]["state"] == "failed"
    assert set(reply["result"]) == {"job", "kind", "state", "phase", "progress"}
    assert not any(secret in str(reply) for secret in (*secrets.values(), "me@"))


@pytest.mark.parametrize("job", ["000000000000", "../x", "", "x" * 500])
def test_a_job_that_is_not_there(call, job):
    reply = call("job_read", job=job)
    assert not reply["ok"] and "went wrong" not in reply["error"]


def test_the_app_is_told_when_to_make_episodes():
    assert "episodes_generate" in instructions.text("act")
    assert "episodes_generate" not in instructions.text("look")
    for access in ("act", "look"):
        assert len(instructions.text(access)) < 4096

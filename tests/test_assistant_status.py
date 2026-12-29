"""What an AI app is told about the arm and the lab, field by field."""

import asyncio

import pytest

from armlab import paths
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import status
from armlab.assistant.keys import Key
from armlab.assistant.moves import PlanCheck
from armlab.assistant.proposals import Proposals
from armlab.assistant.registry import Registry
from armlab.jobs.manager import JobManager
from armlab.protocol import (
    CameraKeyStatus,
    HostStatus,
    JobStatus,
    ModelStatus,
    State,
    StatusSnapshot,
)
from armlab.web import assistant
from armlab.web.mergecheck import MergeCheck
from armlab.web.scenechecks import SceneCheck
from tests.test_web_app import FakeWorker

HOT = StatusSnapshot(
    state=State.TELEOP,
    message="Port /dev/tty.usbmodem1 is slow.",
    temp_c={"follower": {"gripper": 41.0, "elbow_flex": 52.5}, "leader": {"gripper": 30.0}},
    voltage_v={"follower": 12.1, "leader": None},
    joints={"follower": {"gripper": 77.7}},
    ports={"follower": True},
    versions={"lerobot": "0.7.1"},
    cameras={"wrist": CameraKeyStatus(ready=True), "table": CameraKeyStatus(problem="silent")},
    host=HostStatus(disk_free_gb=41.4),
)


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))


@pytest.fixture
def lab(monkeypatch):
    worker = FakeWorker()
    runtime = AgentRuntime(worker)
    jobs = JobManager()
    registry = Registry(status.tools(runtime, jobs))

    def ask(name, snap=None, access="look"):
        if snap is not None:
            monkeypatch.setattr(runtime, "snapshot", lambda: snap)
        return asyncio.run(registry.call(name, {}, Key("k1", "Claude", access, 1.0))).reply

    return worker, jobs, ask


def test_the_status_has_exactly_these_fields(lab):
    _, _, ask = lab
    reply = ask("arm_status", HOT)
    assert reply["link"] == "/#/operate"
    assert reply["result"] == {
        "target": "real",
        "state": "TELEOP",
        "message": "Port /dev/tty.usbmodem1 is slow.",
        "activity": "following the leader arm",
        "hottest_c": 52.5,
        "voltage_v": {"follower": 12.1},
        "cameras": [
            {"name": "wrist", "ready": True, "problem": None},
            {"name": "table", "ready": False, "problem": "silent"},
        ],
        "scene": None,
        "object_in_place": None,
    }


@pytest.mark.parametrize(
    "snap, target, activity",
    [
        (StatusSnapshot(sim=True), "simulated", None),
        (StatusSnapshot(mock=True), "demo", None),
        (StatusSnapshot(mode="setup"), "real", "the setup is open in the panel"),
        (StatusSnapshot(state=State.REPLAY), "real", "playing a recorded episode"),
        (
            StatusSnapshot(state=State.RESETTING, job=JobStatus(phase="review", dataset="pens")),
            "real",
            'recording "pens" (review)',
        ),
    ],
)
def test_what_the_arm_is_doing(lab, snap, target, activity):
    found = lab[2]("arm_status", snap)["result"]
    assert (found["target"], found["activity"]) == (target, activity)


def test_a_running_model_is_not_named(lab):
    """In a blind round of tries the name would tell which model it is."""
    model = ModelStatus(model="abc123", name="pen-act")
    message = "pen-act (abc123) stopped."
    snap = StatusSnapshot(state=State.POLICY, policy=model, message=message)
    reply = str(lab[2]("arm_status", snap))
    assert "a trained model moves the arm" in reply
    assert "abc123" not in reply and "pen-act" not in reply


def test_an_agent_that_does_not_answer_says_so(lab):
    found = lab[2]("arm_status", StatusSnapshot(worker_stale=True))["result"]
    assert found["message"] == "The control loop does not answer. A person has to look at the arm."


def test_the_overview(lab, monkeypatch):
    worker, jobs, ask = lab
    rows = [{"name": "pens", "episodes": 30}, {"name": "cubes", "episodes": 12}, {"name": "bad"}]
    monkeypatch.setattr(worker, "datasets", lambda: rows)
    job = {"kind": "hub_push", "dataset": "pens", "state": "running", "progress": 0.5}
    done = {**job, "state": "done"}
    monkeypatch.setattr(jobs.store, "list", lambda: [job, done])
    reply = ask("lab_overview", HOT)
    assert reply["result"] == {
        "datasets": 3,
        "episodes": 42,
        "models_ready": 0,
        "scenes": 2,
        "running": ['Sending "pens" to Hugging Face'],
        "free_disk_gb": 41.4,
        "note": None,
    }


def test_during_the_setup_the_number_of_datasets_is_not_known(lab):
    """Zero would be wrong: the agent does not look at them then."""
    found = lab[2]("lab_overview", StatusSnapshot(mode="setup"))["result"]
    assert found["datasets"] is None and found["episodes"] is None
    assert "setup" in found["note"]


def test_every_kind_of_job_has_words():
    from armlab.jobs import KINDS

    assert status.JOBS.keys() == KINDS.keys() - {"sleep"}


def test_stop_says_what_became_of_it(lab):
    worker, _, ask = lab
    assert ask("arm_stop")["result"] == {"stopped": True, "state": "IDLE"}
    worker.never_resolve = True
    reply = ask("arm_stop")
    assert reply["ok"] is False and "E-STOP" in reply["error"]


def test_the_tools_are_exactly_these():
    """A new tool is a decision: what it opens is written in SECURITY.md."""
    runtime = AgentRuntime(FakeWorker())
    box = Proposals(paths.state_dir() / "proposals.json", runtime)
    from armlab.assistant.experiments import Experiments
    from armlab.stills import Stills

    tools = assistant.make_tools(
        *(runtime, None, SceneCheck(), PlanCheck(), MergeCheck(), box, Stills(lambda: False)),
        SceneCheck(),
        Experiments(paths.state_dir() / "experiments"),
    )
    assert {(tool.name, tool.access) for tool in tools} == {
        ("arm_status", "look"),
        ("lab_overview", "look"),
        ("arm_stop", "look"),
        ("scene_shapes", "look"),
        ("scene_list", "look"),
        ("scene_read", "look"),
        ("scene_check", "look"),
        ("scene_save", "act"),
        ("sim_scene_now", "look"),
        ("sim_connect", "act"),
        ("sim_use_scene", "act"),
        ("sim_try_scene", "act"),
        ("sim_put_back", "act"),
        ("sim_reset", "act"),
        ("sim_home", "act"),
        ("sim_pick_place", "act"),
        ("sim_replay", "act"),
        ("sim_run_model", "act"),
        ("dataset_list", "look"),
        ("dataset_episodes", "look"),
        ("dataset_places", "look"),
        ("episode_look", "look"),
        ("dataset_compare", "look"),
        ("episodes_generate", "act"),
        ("job_read", "look"),
        ("model_exam", "act"),
        ("training_list", "look"),
        ("training_progress", "look"),
        ("training_log", "look"),
        ("model_results", "look"),
        ("propose_training", "act"),
        ("propose_episode_review", "act"),
        ("propose_labels", "act"),
        ("experiment_propose", "act"),
        ("experiment_read", "look"),
        ("experiment_note", "act"),
        ("experiment_finish", "act"),
        ("datasets_merge", "act"),
        ("panel_open", "look"),
    }
    assert [tool.name for tool in tools if tool.panel_only] == ["panel_open"]
    assert [tool.name for tool in tools if tool.unlimited] == ["arm_stop"]
    assert [tool.name for tool in tools if not tool.read_only] == [
        "arm_stop",
        "scene_save",
        "sim_connect",
        "sim_use_scene",
        "sim_try_scene",
        "sim_put_back",
        "sim_reset",
        "sim_home",
        "sim_pick_place",
        "sim_replay",
        "sim_run_model",
        "episodes_generate",
        "model_exam",
        "propose_training",
        "propose_episode_review",
        "propose_labels",
        "experiment_propose",
        "experiment_note",
        "experiment_finish",
        "datasets_merge",
    ]
    assert [tool.name for tool in tools if tool.pictures] == ["episode_look", "propose_labels"]
    # What may ask the person first. Stop is not among them although it ends a take, as the button
    # does: nothing may stand between somebody who says stop and the arm.
    assert [tool.name for tool in tools if tool.destructive] == ["scene_save", "sim_reset"]
    assert [tool.name for tool in tools if tool.idempotent and not tool.read_only] == [
        "arm_stop",
        "sim_connect",
        "sim_use_scene",
        "sim_home",
    ]
    assert [tool.name for tool in tools if tool.connects] == [
        "sim_connect",
        "sim_use_scene",
        "sim_try_scene",
        "sim_put_back",
        "sim_run_model",
    ]
    assert [tool.name for tool in tools if tool.open_world] == ["training_list", "training_log"]
    assert "discarded" in next(tool.description for tool in tools if tool.name == "arm_stop")
    # Each one that moves the arm ends when the app that asked goes away.
    assert [tool.name for tool in tools if tool.moves] == [
        tool.name for tool in tools if tool.name.startswith("sim_") and tool.access == "act"
    ]

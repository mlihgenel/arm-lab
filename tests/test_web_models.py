"""The /api/models routes with a real worker on the mock arm. Nothing here reaches the network."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab import policymodels, training
from armlab.agent.runtime import AgentRuntime
from armlab.config import SafetyConfig
from armlab.jobs import Store
from armlab.jobs.manager import JobManager
from armlab.protocol import CommandType, State
from armlab.web import app as webapp
from tests.test_worker import Rig

C = CommandType
RUN = "0123456789ab"
DEMO = policymodels.PRACTICE


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    rig = Rig()
    rig.worker.set_clients(1)
    jobs = JobManager(Store(tmp_path / "jobs"))
    monkeypatch.setattr(jobs, "_spawn", lambda record: None)
    runtime = AgentRuntime(rig.worker, safety=SafetyConfig())
    runtime.jobs = jobs
    app = webapp.create_app(runtime, sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(rig=rig, jobs=jobs, client=client, runtime=runtime)
    rig.close()


def trained(monkeypatch, **changes):
    run = {
        "id": RUN,
        "dataset": "pencil",
        "output_state": "verified",
        "output_revision": "a" * 40,
        "finished_at": "2026-12-23T10:00:00",
        "spec": {
            "output": "me/pencil-act",
            "dataset": "me/pencil",
            "revision": "b" * 40,
            "steps": 20000,
        },
        **changes,
    }
    monkeypatch.setattr(training.RunStore, "list", lambda self: [run])
    return run


def rows(lab):
    answer = lab.client.get("/api/models")
    assert answer.status_code == 200
    return {row["id"]: row for row in answer.json()["models"]}


def test_the_list_has_the_finished_trainings_and_a_practice_model(lab, monkeypatch):
    trained(monkeypatch)
    found = rows(lab)
    assert list(found) == [RUN, DEMO]
    assert found[RUN]["dataset"] == "pencil" and not found[RUN]["downloaded"]
    assert found[DEMO]["downloaded"] and found[DEMO]["problem"] is None
    trained(monkeypatch, output_state="pending")
    assert list(rows(lab)) == [DEMO]


def test_a_real_arm_is_offered_no_practice_model(lab):
    lab.rig.worker.device.robot.type = "so101_follower"
    assert rows(lab) == {}
    assert lab.client.post(f"/api/models/{DEMO}/load").status_code == 404


def test_a_download_is_one_job_with_fixed_commits(lab, monkeypatch):
    trained(monkeypatch)
    answer = lab.client.post(f"/api/models/{RUN}/download")
    assert answer.status_code == 202
    job = lab.jobs.store.get(answer.json()["job"])
    assert job["kind"] == "pull_model" and job["params"] == {
        "id": RUN,
        "repo": "me/pencil-act",
        "revision": "a" * 40,
        "dataset": "me/pencil",
        "dataset_revision": "b" * 40,
    }
    assert rows(lab)[RUN]["job"]["state"] == "queued"
    assert lab.client.post(f"/api/models/{RUN}/download").status_code == 409
    assert lab.client.post("/api/models/ffffffffffff/download").status_code == 404
    # it cannot be asked for by the general route, with a place of the sender's choice
    body = {"kind": "pull_model", "params": job["params"]}
    assert lab.client.post("/api/jobs", json=body).status_code == 400


def test_the_practice_model_goes_from_load_to_a_noted_try(lab):
    rig, client = lab.rig, lab.client
    rig.cmd(C.CONNECT)
    assert client.post(f"/api/models/{DEMO}/load").status_code == 200
    assert rig.wait_for(lambda s: s.policy.state == "ready", timeout=10)
    rig.cmd(C.POLICY_HOME, model=DEMO)
    assert rig.wait_for(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)
    assert (
        client.post(
            f"/api/models/{DEMO}/try", json={"attempt": "0" * 12, "worked": True}
        ).status_code
        == 409
    )
    rig.cmd(C.POLICY_START, model=DEMO, seconds=5, look_every_s=2.8)
    assert rig.wait_for(lambda s: s.job.phase == "running")
    assert client.post("/api/models/unload").status_code == 409  # not while it moves the arm
    assert client.post(f"/api/models/{DEMO}/load").status_code == 409
    rig.worker.request_stop("s").result(timeout=1)
    assert rig.wait_for(lambda s: s.policy.attempt is not None)
    attempt = rig.worker.snapshot().policy.attempt
    for body in ({}, {"attempt": attempt}, {"attempt": attempt, "worked": 1}, []):
        assert client.post(f"/api/models/{DEMO}/try", json=body).status_code == 400
    answer = client.post(f"/api/models/{DEMO}/try", json={"attempt": attempt, "worked": True})
    assert answer.status_code == 200
    (noted,) = rows(lab)[DEMO]["tries"]
    assert noted["worked"] is True and noted["end"] == "stop"
    assert client.post("/api/models/unload").status_code == 200
    assert rig.wait_for(lambda s: s.policy.state == "none")


def test_what_cannot_be_loaded_says_why(lab, monkeypatch):
    trained(monkeypatch)
    answer = lab.client.post(f"/api/models/{RUN}/load")
    assert answer.status_code == 409 and "Download" in answer.json()["error"]
    monkeypatch.setattr(
        policymodels,
        "read",
        lambda run_id: {"cameras": {"top": [480, 640]}, "revision": "a" * 40, "calibration": None},
    )
    assert "top" in rows(lab)[RUN]["problem"]
    answer = lab.client.post(f"/api/models/{RUN}/load")
    assert answer.status_code == 409 and "top" in answer.json()["error"]
    assert lab.rig.worker.snapshot().policy.state == "none"


def test_the_list_says_when_the_calibration_is_not_known(lab, monkeypatch):
    trained(monkeypatch)
    found = {"cameras": {}, "revision": "a" * 40, "calibration": None}
    monkeypatch.setattr(policymodels, "read", lambda run_id: found)
    assert rows(lab)[RUN]["calibration_known"] is False
    found["calibration"] = "c" * 64
    assert rows(lab)[RUN]["calibration_known"] is True
    assert rows(lab)[DEMO]["calibration_known"] is True  # it has no recordings


def test_the_list_says_how_the_gripper_was_turned(lab, monkeypatch):
    trained(monkeypatch)
    found = {"cameras": {}, "revision": "a" * 40, "calibration": None, "gripper_turn": 270}
    monkeypatch.setattr(policymodels, "read", lambda run_id: found)
    assert rows(lab)[RUN]["gripper_turn"] == 270
    assert rows(lab)[DEMO]["gripper_turn"] is None
    monkeypatch.setattr(policymodels, "read", lambda run_id: None)
    assert rows(lab)[RUN]["gripper_turn"] is None  # nothing to run yet


def test_without_lerobot_the_model_says_what_is_missing():
    from armlab import policy_server
    from armlab.hw.lerobot_compat import INSTALL_HINT

    message = policy_server.why_not_loaded(ModuleNotFoundError("x", name="lerobot.policies"))
    assert INSTALL_HINT in message and "ModuleNotFoundError" not in message
    assert policy_server.why_not_loaded(ModuleNotFoundError("x", name="torch")) == message
    assert policy_server.why_not_loaded(ValueError("bad")) == "ValueError: bad"


def test_a_model_is_not_loaded_during_a_recording(lab, monkeypatch):
    monkeypatch.setattr(lab.jobs, "_recording", lambda: "demo")
    answer = lab.client.post(f"/api/models/{DEMO}/load")
    assert answer.status_code == 409 and "recording" in answer.json()["error"]


def test_a_newer_model_of_the_same_training_must_be_downloaded_again(lab, monkeypatch):
    trained(monkeypatch)
    monkeypatch.setattr(policymodels, "read", lambda run_id: {"cameras": {}, "revision": "c" * 40})
    assert not rows(lab)[RUN]["downloaded"]


def test_a_fault_for_the_model_can_be_asked_for_on_the_mock_device():
    from armlab.hw import mock
    from armlab.policy_server import FAULTS

    assert FAULTS <= mock.FAULTS
    assert mock.parse_faults("policy_dies,overtemp") == {"policy_dies", "overtemp"}

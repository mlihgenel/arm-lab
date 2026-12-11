"""Background jobs: real child processes, queueing, cancel, dead runners, API and CLI."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import oscompat
from armlab.cli import main
from armlab.jobs import Store, busy_dataset, mask
from armlab.jobs.manager import JobManager, Refused
from armlab.web import app as webapp
from tests.test_web_app import FakeWorker


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    manager = JobManager(kinds=("sleep",))
    yield manager
    for record in manager.store.list():
        if record["state"] in ("queued", "running"):
            manager.store.request_cancel(record["id"])
    for proc in manager._procs.values():
        proc.wait(10)


def wait(manager, job_id, *states, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        manager.poll()
        record = manager.store.get(job_id)
        if record["state"] in states:
            return record
        time.sleep(0.05)
    raise AssertionError(f"job stayed {record['state']}: {manager.store.log_tail(job_id)}")


def test_a_job_runs_in_its_own_process_and_reports(jobs):
    record = jobs.submit("sleep", "demo", {"steps": 3, "step_s": 0.05})
    done = wait(jobs, record["id"], "done")
    assert done["result"] == {"steps": 3} and done["progress"] == 1.0
    assert done["pid"] and done["started_at"] and done["finished_at"]
    assert "step 3" in jobs.store.log_tail(record["id"])


def test_a_failing_job_keeps_the_reason(jobs):
    record = jobs.submit("sleep", None, {"steps": 1, "fail": "disk on fire"})
    failed = wait(jobs, record["id"], "failed")
    assert failed["message"] == "disk on fire"
    assert "RuntimeError" in jobs.store.log_tail(record["id"])


def test_jobs_run_one_at_a_time_and_lock_their_dataset(jobs):
    first = jobs.submit("sleep", "a", {"steps": 1, "step_s": 1.5})
    second = jobs.submit("sleep", "b", {"steps": 1, "step_s": 0.05})
    with pytest.raises(Refused, match="another job"):
        jobs.submit("sleep", "a", {})
    assert busy_dataset("a", jobs.store) and busy_dataset("b", jobs.store)
    wait(jobs, first["id"], "running")
    assert jobs.store.get(second["id"])["state"] == "queued"
    wait(jobs, second["id"], "done")
    assert jobs.store.get(first["id"])["state"] == "done"
    assert not busy_dataset("a", jobs.store)


def test_cancel_running_and_waiting_jobs(jobs):
    first = jobs.submit("sleep", "a", {"steps": 100, "step_s": 0.5})
    second = jobs.submit("sleep", "b", {})
    jobs.cancel(second["id"])
    assert jobs.store.get(second["id"])["state"] == "cancelled"
    wait(jobs, first["id"], "running")
    jobs.cancel(first["id"])
    wait(jobs, first["id"], "cancelled")
    with pytest.raises(Refused):
        jobs.cancel(first["id"])


def test_a_killed_runner_is_noticed_even_after_a_restart(jobs):
    record = jobs.submit("sleep", "a", {"steps": 100, "step_s": 0.5})
    running = wait(jobs, record["id"], "running")
    restarted = JobManager(jobs.store, kinds=("sleep",))
    restarted.poll()
    assert jobs.store.get(record["id"])["state"] == "running"  # still alive: left alone
    oscompat.hard_kill(running["pid"])
    jobs._procs[record["id"]].wait(10)
    assert wait(restarted, record["id"], "lost")["message"]


def test_no_job_starts_during_a_recording_and_unknown_kinds_are_refused(jobs):
    busy = JobManager(jobs.store, recording=lambda: "demo", kinds=("sleep",))
    with pytest.raises(Refused, match="recording"):
        busy.submit("sleep", None, {})
    with pytest.raises(Refused, match="unknown"):
        JobManager(jobs.store).submit("sleep", None, {})  # test-only kind


def test_tokens_are_masked():
    assert mask("token hf_abcdefghijklmnop ok") == "token hf_*** ok"
    with pytest.raises(KeyError):
        Store().get("../../etc/passwd")


def test_job_api(jobs):
    class Worker(FakeWorker):
        def job_params(self, kind, dataset, params):
            if dataset == "missing":
                raise ValueError("no such dataset")
            return params

    app = webapp.create_app(Worker(), jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/jobs", content="[]").status_code == 400
        assert (
            client.post("/api/jobs", json={"kind": "sleep", "dataset": "missing"}).status_code
            == 400
        )
        assert client.post("/api/jobs", json={"kind": "nope", "dataset": "a"}).status_code == 409
        evil = {"Origin": "http://evil.example"}
        assert client.post("/api/jobs", json={}, headers=evil).status_code == 403
        r = client.post("/api/jobs", json={"kind": "sleep", "dataset": "a", "params": {"steps": 1}})
        assert r.status_code == 202
        job_id = r.json()["id"]
        wait(jobs, job_id, "done")
        assert client.get("/api/jobs").json()["jobs"][0]["id"] == job_id
        assert "step 1" in client.get(f"/api/jobs/{job_id}/log").json()["log"]
        assert client.get("/api/jobs/000000000000/log").status_code == 404
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409


def test_jobs_command(jobs, capsys):
    assert main(["jobs", "list"]) == 0 and "No jobs." in capsys.readouterr().out
    record = jobs.submit("sleep", "a", {"steps": 1, "step_s": 0.05})
    wait(jobs, record["id"], "done")
    assert main(["jobs", "list"]) == 0 and record["id"] in capsys.readouterr().out
    assert main(["jobs", "logs", record["id"]]) == 0 and "step 1" in capsys.readouterr().out
    assert main(["jobs", "cancel", record["id"]]) == 1
    assert main(["jobs", "logs", "000000000000"]) == 2


def test_a_record_being_replaced_is_read_again(tmp_path, monkeypatch):
    store = Store(tmp_path)
    record = store.new("sleep", "a", {})
    read = Path.read_text
    failures = [PermissionError(13, "in use")] * 3

    def busy(self, *args, **kwargs):
        if self.suffix == ".json" and failures:
            raise failures.pop()
        return read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy)
    assert store.get(record["id"]) == record and not failures
    with pytest.raises(KeyError):
        store.get("000000000000")


def test_progress_bars_are_shown_as_plain_lines(tmp_path):
    store = Store(tmp_path)
    record = store.new("sleep", None, {})
    store.log_path(record["id"]).write_bytes(
        b"uploading\n\r a.mp4:  50%|##  |\r a.mp4: 100%|####|\n\x1b[A\x1b[A\n\ndone\n"
    )
    assert store.log_tail(record["id"]) == (
        "uploading\n a.mp4:  50%|##  |\n a.mp4: 100%|####|\ndone"
    )

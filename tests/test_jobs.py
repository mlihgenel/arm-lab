"""Background jobs: real child processes, queueing, cancel, dead runners, API and CLI."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab import oscompat
from armlab.cli import main
from armlab.jobs import DatasetBusy, Store, busy_dataset, lock_dataset, mask
from armlab.jobs.delete_episodes import run as delete_episodes
from armlab.jobs.manager import JobManager, Refused
from armlab.jobs.runner import Context
from armlab.jobs.runner import main as run_runner
from armlab.recording import read_sidecar, write_sidecar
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


def test_launcher_hands_the_job_to_its_child(jobs, monkeypatch):
    runner_pid = os.getpid()
    launcher = SimpleNamespace(pid=runner_pid + 1, returncode=None, wait=lambda _: None)
    launcher.poll = lambda: launcher.returncode
    identities = {launcher.pid: "launcher creation time", runner_pid: "runner creation time"}
    monkeypatch.setattr(oscompat, "detached_popen", lambda *args, **kwargs: launcher)

    def process_record(pid):
        if pid not in identities:
            return False  # gone
        job_id = jobs.store.list()[0]["id"]
        return identities[pid], f"python -m armlab.jobs.runner {job_id} {jobs.store.folder}"

    monkeypatch.setattr(oscompat, "_process_record", process_record)
    monkeypatch.setattr(oscompat, "lower_process_priority", lambda: None)
    record = jobs.submit("sleep", "demo", {})
    job_id = record["id"]
    restarted = JobManager(jobs.store, kinds=("sleep",))
    restarted.poll()
    queued = jobs.store.get(job_id)
    assert queued["state"] == "queued"
    assert (queued["pid"], queued["process_started"]) == (launcher.pid, identities[launcher.pid])
    monkeypatch.setattr(os, "getppid", lambda: launcher.pid + 1)
    assert run_runner([job_id, str(jobs.store.folder)]) == 1
    assert jobs.store.get(job_id) == queued

    def run(params, ctx):
        running = jobs.store.get(job_id)
        assert (running["pid"], running["process_started"]) == (runner_pid, identities[runner_pid])
        # Once the child claims the job, the launcher's exit must not make it lost.
        launcher.returncode = 0
        identities.pop(launcher.pid)
        jobs.poll()
        restarted.poll()
        assert jobs.store.get(job_id)["state"] == "running"
        return {}

    monkeypatch.setattr("armlab.jobs.sleep.run", run)
    monkeypatch.setattr(os, "getppid", lambda: launcher.pid)
    assert run_runner([job_id, str(jobs.store.folder)]) == 0
    assert jobs.store.get(job_id)["state"] == "done"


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
    transfer = jobs.store.transfer_path(record["id"])
    transfer.mkdir()
    (transfer / "payload").write_text("temporary")
    restarted = JobManager(jobs.store, kinds=("sleep",))
    restarted.poll()
    assert jobs.store.get(record["id"])["state"] == "running"  # still alive: left alone
    assert transfer.is_dir()
    oscompat.hard_kill(running["pid"])
    jobs._procs[record["id"]].wait(10)
    assert wait(restarted, record["id"], "lost")["message"]
    assert not transfer.exists()


def test_no_job_starts_during_a_recording_and_unknown_kinds_are_refused(jobs):
    busy = JobManager(jobs.store, recording=lambda: "demo", kinds=("sleep",))
    with pytest.raises(Refused, match="recording"):
        busy.submit("sleep", None, {})
    with pytest.raises(Refused, match="unknown"):
        JobManager(jobs.store).submit("sleep", None, {})  # test-only kind


def test_a_queued_job_waits_until_the_recording_stops(jobs):
    record = jobs.store.new("sleep", "waiting", {"steps": 1})
    recording = "recording"
    jobs._recording = lambda: recording
    jobs.poll()
    assert not jobs._procs
    assert jobs.store.get(record["id"])["state"] == "queued"
    recording = None
    wait(jobs, record["id"], "done")


def test_no_job_starts_while_a_model_drives_the_arm(jobs):
    running = True
    busy = JobManager(jobs.store, model_running=lambda: running, kinds=("sleep",))
    with pytest.raises(Refused, match="running model"):
        busy.submit("sleep", None, {})
    record = jobs.store.new("sleep", None, {"steps": 1})
    busy.poll()
    assert not busy._procs and jobs.store.get(record["id"])["state"] == "queued"
    running = False
    wait(busy, record["id"], "done")


@pytest.mark.parametrize("launcher_alive", [False, True])
def test_a_reused_pid_does_not_hold_the_dataset_or_queue(jobs, monkeypatch, launcher_alive):
    record = jobs.store.new("sleep", "a", {})
    record.update(state="running", pid=os.getpid(), process_started="previous birth")
    jobs.store.write(record)
    if launcher_alive:
        jobs._procs[record["id"]] = SimpleNamespace(
            pid=os.getpid() + 1, poll=lambda: None, wait=lambda _: None
        )
    monkeypatch.setattr(oscompat, "process_identity", lambda pid, command: "current birth")
    assert not busy_dataset("a", jobs.store)
    jobs.poll()
    assert jobs.store.get(record["id"])["state"] == "lost"


def test_foreground_commands_and_jobs_exclude_each_other(jobs, tmp_path):
    path = tmp_path / "a"
    with lock_dataset(path, jobs.store):
        assert busy_dataset("a", jobs.store)
        with pytest.raises(Refused, match="another job or command"):
            jobs.submit("sleep", "a", {})
        with pytest.raises(DatasetBusy):
            with lock_dataset(path, jobs.store):
                pytest.fail("acquired a held dataset lock")
    assert not busy_dataset("a", jobs.store)
    record = jobs.submit("sleep", "a", {"steps": 100, "step_s": 0.5})
    with pytest.raises(DatasetBusy):
        with lock_dataset(path, jobs.store):
            pytest.fail("acquired a dataset reserved by a job")
    jobs.cancel(record["id"])


def test_foreground_send_holds_the_dataset_lock(jobs, tmp_path, monkeypatch):
    path = tmp_path / "a"
    path.mkdir()
    monkeypatch.setattr("armlab.cli.send._closed_dataset", lambda args: path)

    def transfer(path, target, ctx):
        assert busy_dataset(path.name, jobs.store)
        with pytest.raises(Refused):
            jobs.submit("sleep", path.name, {})
        return {"where": target, "files": 2}

    monkeypatch.setattr("armlab.targets.send", transfer)
    assert main(["send", str(path), "--to", "gpu"]) == 0
    assert not busy_dataset(path.name, jobs.store)


def test_cli_cancels_a_queued_job_without_an_agent(jobs, capsys):
    record = jobs.store.new("sleep", "a", {})
    assert main(["jobs", "cancel", record["id"]]) == 0
    assert "Cancelled." in capsys.readouterr().out
    assert jobs.store.get(record["id"])["state"] == "cancelled"
    jobs.poll()
    assert not jobs._procs and not busy_dataset("a", jobs.store)


def test_cancellation_does_not_overwrite_completion(jobs):
    record = jobs.store.new("sleep", None, {})
    record.update(state="running")
    jobs.store.write(record)
    ctx = Context(jobs.store, record)
    jobs.store.request_cancel(record["id"])
    assert ctx.finish("done", result={})
    ctx._watch_cancel()
    assert not ctx.finish("cancelled")
    assert jobs.store.get(record["id"])["state"] == "done"


def test_cancellation_kills_a_streaming_transfer_child(jobs, monkeypatch):
    record = jobs.store.new("ssh_send", None, {})
    record.update(state="running")
    jobs.store.write(record)
    ctx = Context(jobs.store, record)

    def exit_runner(code):
        raise SystemExit(code)

    monkeypatch.setattr(os, "_exit", exit_runner)
    with ctx.child(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    ) as child:
        jobs.store.request_cancel(record["id"])
        with pytest.raises(SystemExit):
            ctx._watch_cancel()
        assert child.poll() != 0
    assert jobs.store.get(record["id"])["state"] == "cancelled"


def test_episode_delete_restores_original_if_installation_fails(tmp_path, monkeypatch):
    path = tmp_path / "a"
    (path / "meta").mkdir(parents=True)
    (path / "meta/info.json").write_text("{}")
    original = {"recording_status": "complete", "episodes_saved": 2}
    write_sidecar(path, original)
    monkeypatch.setattr(
        "armlab.jobs.delete_episodes.validate", lambda path: SimpleNamespace(ok=True, episodes=2)
    )
    monkeypatch.setattr("armlab.hw.lerobot_compat.delete_episodes", lambda *args: args[-1].mkdir())
    rename = Path.rename

    def refuse_install(self, target):
        if self.name == ".edit-a":
            raise PermissionError("cannot install edited dataset")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", refuse_install)
    ctx = SimpleNamespace(progress=lambda *_: None)
    with pytest.raises(PermissionError, match="cannot install"):
        delete_episodes({"path": str(path), "episodes": [0]}, ctx)
    assert read_sidecar(path) == original
    assert not (tmp_path / ".edit-a").exists()


def test_tokens_are_masked():
    assert mask("token hf_abcdefghijklmnop ok") == "token hf_*** ok"
    assert mask("bad sk-ant-api03-Ab_c-d1234567890 key") == "bad sk-*** key"
    assert mask("the task-anthology of 2026") == "the task-anthology of 2026"
    link = "https://cdn.example.invalid/f.bin"
    for signed in ("X-Amz-Date=1&X-Amz-Signature=abc", "Expires=1&Signature=abc~&Key-Pair-Id=K"):
        assert mask(f"GET {link}?{signed} done") == f"GET {link}?*** done"
    assert mask(f"see {link}?download=true") == f"see {link}?download=true"
    with pytest.raises(KeyError):
        Store().get("../../etc/passwd")


@pytest.mark.parametrize(
    "source", ["/local/private/datasets/demo", "C:\\Users\\me\\datasets\\demo"]
)
def test_job_paths_are_masked_whatever_os_wrote_them(tmp_path, source):
    from armlab.jobs import mask_job

    text = mask_job(f"copy failed: {source}", {"params": {"path": source}}, tmp_path)
    assert source not in text and "[local path]" in text


@pytest.mark.parametrize(
    "written",
    [
        r"C:\Users\Operator\Data\Demo",
        "C:/Users/Operator/Data/Demo",
        r"c:\users\operator\data\demo",
        "C:\\\\Users\\\\Operator\\\\Data\\\\Demo",
        "C:/Users\\Operator/DATA/demo",
    ],
)
def test_windows_job_paths_are_masked_in_any_spelling(tmp_path, written):
    from armlab.jobs import mask_job

    record = {"params": {"path": "C:/Users/Operator/Data/Demo"}}
    text = mask_job(f"failed: {written}\\meta\\info.json", record, tmp_path)
    assert "Operator" not in text and "[local path]" in text


def test_job_api_hides_credentials_and_internal_parameters(jobs):
    token = "synthetic-secret-value"
    path = "/local/private/datasets/demo"
    record = jobs.store.new("ssh_send", "demo", {"path": path, "target": "gpu"})
    error = f"Authorization: Bearer {token}\ncopy failed: {path}"
    record.update(state="failed", message=error)
    jobs.store.write(record)
    jobs.store.log_path(record["id"]).write_text(error)
    app = webapp.create_app(FakeWorker(), sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        rows = client.get("/api/jobs")
        logs = client.get(f"/api/jobs/{record['id']}/log")
        for response in (rows, logs):
            assert response.headers["cache-control"] == "no-store"
            assert token not in response.text and path not in response.text
        assert "params" not in rows.json()["jobs"][0]
        assert "copy failed" in logs.json()["log"]
    assert jobs.store.get(record["id"])["params"]["path"] == path


def test_runner_tracebacks_are_masked_before_reaching_disk(jobs):
    token = "hf_abcdefghijklmnop"
    record = jobs.submit("sleep", None, {"steps": 1, "fail": f"failure with {token}"})
    failed = wait(jobs, record["id"], "failed")
    assert failed["message"] == "failure with hf_***"
    output = jobs.store.log_path(record["id"]).read_text(encoding="utf-8")
    assert "RuntimeError: failure with hf_***" in output and token not in output


def test_runner_masks_split_library_output_and_child_output(tmp_path, monkeypatch):
    store = Store(tmp_path)
    record = store.new("sleep", None, {})
    token = "hf_abcdefghijklmnop"
    monkeypatch.setattr("armlab.oscompat.lower_process_priority", lambda: None)

    def run(params, ctx):
        sys.stderr.write("library: hf_abc")
        sys.stderr.flush()
        sys.stderr.write("defghijklmnop\n")
        # Keep the token out of the command line so this tests the child's output stream.
        with ctx.child(
            [sys.executable, "-c", "import sys; print('child: ' + sys.stdin.read())"],
            stdin=subprocess.PIPE,
        ) as child:
            assert child.stdin is not None
            child.stdin.write(token.encode())
            child.stdin.close()
            assert child.wait() == 0
        sys.stdout.write("partial: " + token)
        return {}

    monkeypatch.setattr("armlab.jobs.sleep.run", run)
    assert run_runner([record["id"], str(tmp_path)]) == 0
    output = store.log_path(record["id"]).read_text(encoding="utf-8")
    assert token not in output
    assert "child: hf_***" in output
    assert "library: hf_***" in output
    assert "partial: hf_***" in output


def test_job_api(jobs):
    class Worker(FakeWorker):
        def job_params(self, kind, dataset, params):
            if dataset == "missing":
                raise ValueError("no such dataset")
            return params

    app = webapp.create_app(Worker(), sessions=None, jobs=jobs)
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


def test_transfer_preview_does_not_queue_a_job(jobs, monkeypatch):
    class Worker(FakeWorker):
        def job_params(self, kind, dataset, params):
            assert (kind, dataset, params) == ("ssh_send", "demo", {"target": "gpu"})
            return {**params, "path": "/local/demo"}

    def preview(params):
        assert params == {"path": "/local/demo", "target": "gpu"}
        return {"remove": ["previous.mp4"], "approval": "a" * 64}

    monkeypatch.setattr("armlab.targets.preview", preview)
    app = webapp.create_app(Worker(), sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(
            "/api/jobs/preview",
            json={"kind": "ssh_send", "dataset": "demo", "params": {"target": "gpu"}},
        )
    assert response.status_code == 200
    assert response.json()["plan"]["remove"] == ["previous.mp4"]
    assert not jobs.store.list()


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


def test_queued_job_rejects_replaced_source(tmp_path, monkeypatch):
    from armlab.recording import MockDataset, dataset_id

    path = tmp_path / "demo"
    MockDataset(path, "local/demo", "first", 30).close()
    store = Store(tmp_path / "jobs")
    record = store.new("hub_push", "demo", {"path": str(path), "dataset_id": dataset_id(path)})
    path.rename(tmp_path / "original")
    MockDataset(path, "local/demo", "second", 30).close()
    called = []
    monkeypatch.setattr("armlab.hub.run", lambda *args: called.append(args))
    monkeypatch.setattr("armlab.oscompat.lower_process_priority", lambda: None)
    assert run_runner([record["id"], str(store.folder)]) == 1
    failed = store.get(record["id"])
    assert failed["state"] == "failed" and "select it again" in failed["message"]
    assert not called


def test_nested_dataset_job_and_alias_share_foreground_lock(jobs, tmp_path):
    path = tmp_path / "user" / "demo"
    path.mkdir(parents=True)
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(path, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with lock_dataset(alias, jobs.store):
        assert busy_dataset("user/demo", jobs.store)
        with pytest.raises(Refused):
            jobs.submit("sleep", "user/demo", {})
    jobs.store.new("sleep", "user/demo", {})
    with pytest.raises(DatasetBusy), lock_dataset(alias, jobs.store):
        pytest.fail("a second writer acquired the dataset")


def _torchcodec_noise():
    logging.getLogger("lerobot.utils.import_utils").warning(
        "Could not load libtorchcodec.\nTraceback (most recent call last):\n  ...\n"
        "'torchcodec' is installed but cannot decode videos (see the error above). "
        "Falling back to 'pyav' as a default decoder."
    )


def test_a_job_logs_the_torchcodec_traceback_as_one_line(tmp_path, monkeypatch):
    """Jobs run in their own process, which the agent's log filter does not reach."""
    logger = logging.getLogger("lerobot.utils.import_utils")
    monkeypatch.setattr(logger, "filters", [])
    monkeypatch.setattr("armlab.oscompat.lower_process_priority", lambda: None)
    # basicConfig does nothing under pytest: give the logger the job's log as its output
    monkeypatch.setattr(
        logging,
        "basicConfig",
        lambda **kw: monkeypatch.setattr(logger, "handlers", [logging.StreamHandler(sys.stderr)]),
    )
    monkeypatch.setattr("armlab.jobs.sleep.run", lambda params, ctx: _torchcodec_noise() or {})
    store = Store(tmp_path)
    record = store.new("sleep", None, {})
    assert run_runner([record["id"], str(tmp_path)]) == 0
    output = store.log_path(record["id"]).read_text(encoding="utf-8")
    assert "pyav" in output and "Traceback" not in output


@pytest.mark.parametrize(
    ("result", "shown"),
    [
        ({"revision": "a" * 40, "url": "/private/place"}, "a" * 40),
        ({"revision": "main"}, None),
        ({"revision": 5}, None),
        (None, None),
    ],
)
def test_the_job_list_shows_only_a_valid_data_revision(jobs, monkeypatch, result, shown):
    record = jobs.store.new("hub_push", "demo", {"path": "/private/place"})
    record.update(state="done", result=result)
    jobs.store.write(record)
    app = webapp.create_app(FakeWorker(), sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        row = client.get("/api/jobs").json()["jobs"][0]
    assert row["revision"] == shown and "result" not in row


@pytest.mark.parametrize(
    ("params", "shown"),
    [
        ({"dataset_id": "d1", "path": "/private/place", "target": "me@gpu"}, "d1"),
        ({"path": "/private/place"}, None),
        ({"dataset_id": 5}, None),
        (None, None),
    ],
)
def test_jobs_reply_has_the_dataset_id_and_no_path(jobs, params, shown):
    record = jobs.store.new("ssh_send", "demo", {})
    record.update(params=params)
    jobs.store.write(record)
    app = webapp.create_app(FakeWorker(), sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        answer = client.get("/api/jobs")
    row = answer.json()["jobs"][0]
    assert row["dataset_id"] == shown and "params" not in row
    assert "/private/place" not in answer.text and "me@gpu" not in answer.text

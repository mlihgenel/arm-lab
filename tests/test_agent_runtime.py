"""Exercise worker handoffs without touching real hardware or restarting the panel."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from armlab import paths, setupmode
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import MockArm, MockCamera
from armlab.protocol import Ack, Command, CommandType, ErrorCode, State
from armlab.setupmode import MockBench, WizardError
from armlab.web.app import create_app
from armlab.web.sessions import PANEL_HEADER, PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role

SAVE = {
    "name": "bench",
    "follower_id": "follower",
    "leader_id": "leader",
    "cameras": [{"name": "front", "path": MockBench.CAMERAS[0], "fps": 30}],
}


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "calib"))
    wizard = MockBench().wizard(persist_mock=True)
    wizard.choose("/dev/mock-follower", "/dev/mock-leader")
    runtime = AgentRuntime(wizard=wizard, safety=SafetyConfig())
    try:
        yield runtime
    finally:
        runtime.shutdown()


def test_sim_runtime_allows_live_settings_on_user_device_and_blocks_restart_keys(
    tmp_path, monkeypatch
):
    import sys
    from types import SimpleNamespace

    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    path = paths.devices_dir() / "bench.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(paths.resolve_device("mock").path.read_bytes())
    new_root = tmp_path / "sim_datasets"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])

    def fake_sim(robot, cameras):
        follower = MockArm("follower", robot)
        cam = MockCamera(next(iter(cameras.values())))
        return follower, cam

    monkeypatch.setitem(sys.modules, "armlab.hw.sim", SimpleNamespace(build_sim=fake_sim))
    runtime = AgentRuntime.running(paths.resolve_device(path), SafetyConfig(), sim=True)
    runtime.start()
    try:
        data = runtime.read_settings()
        assert data["device"]["fields"]["datasets.write_root"] == {"needs": "live", "locked": None}
        assert data["device"]["fields"]["record.streaming_encode"]["needs"] == "reconnect"
        assert data["device"]["fields"]["record.streaming_encode"]["locked"] is not None

        res = runtime.save_settings(
            {"datasets.write_root": str(new_root)}, data["device"]["revision"]
        )
        assert res["applied"] == "live"
        assert runtime._worker.device.is_sim is True
        assert runtime._worker.device.datasets.write_root == str(new_root)

        fresh_rev = runtime.read_settings()["device"]["revision"]
        with pytest.raises(RuntimeConflict, match="Simulation"):
            runtime.save_settings({"record.streaming_encode": True}, fresh_rev)

        # Hand-edited device file in sim mode stays read-only with changed_on_disk=True.
        path.write_text(path.read_text(encoding="utf-8") + "# hand edit\n", encoding="utf-8")
        edited = runtime.read_settings()
        assert edited["device"]["changed_on_disk"] is True
        assert all(f["needs"] == "reconnect" for f in edited["device"]["fields"].values())
        with pytest.raises(RuntimeConflict, match="Simulation"):
            runtime.save_settings({"preview.fps": 15}, edited["device"]["revision"])
    finally:
        runtime.shutdown()


def wait_mode(socket, mode):
    for _ in range(30):
        socket.send_text("ping")
        status = socket.receive_json()
        if status["mode"] == mode and not status["transitioning"]:
            return status
    pytest.fail(f"never saw {mode} on the original socket")


def command(runtime, kind):
    return runtime.submit(Command(type=kind)).result(5)


def test_same_socket_and_credentials_across_save_and_cancel(runtime, monkeypatch):
    sessions = PanelSessions()
    reports = []

    def report():
        reports.append(runtime.device_spec())
        return {"device": reports[-1]}

    app = create_app(runtime, sessions=sessions, doctor_report=report)
    with TestClient(app, base_url=ORIGIN) as client:
        operator = tab(client, issue(client, sessions))
        viewer = tab(client)
        with socket_for(client, operator) as ws, socket_for(client, viewer):
            assert wait_mode(ws, "setup")["state"] == "DISCONNECTED"
            assert client.post("/api/session/take", headers=operator).is_success
            wait_role(ws, True)
            assert client.post("/api/setup/save", headers=viewer, json=SAVE).status_code == 403
            assert client.post("/api/setup/cancel", headers=operator).status_code == 409
            assert client.post("/api/doctor", headers=operator).json()["report"]["device"] is None
            saved = client.post("/api/setup/save", headers=operator, json=SAVE)
            assert saved.status_code == 200, saved.text
            status = wait_mode(ws, "run")
            assert status["operator"] and status["state"] == "DISCONNECTED"
            cfg = client.get("/api/config", headers=operator).json()
            assert cfg["mock"] and cfg["mode"] == "run" and not cfg["setup"]
            assert (
                client.get("/api/config", headers={PANEL_HEADER: sessions.key}).status_code == 403
            )
            assert client.get("/api/setup/ports", headers=operator).status_code == 409
            assert client.get("/api/doctor", headers=operator).json()["report"] is None
            assert client.post("/api/doctor", headers=operator).json()["report"]["device"] == str(
                runtime.entry.path
            )
            old = runtime._worker
            assert isinstance(old.follower, MockArm) and isinstance(old.camera, MockCamera)
            assert not old.follower.connected and not old.camera.connected
            assert load_device(runtime.entry.path).is_mock
            assert paths.resolve_device(None).path == runtime.entry.path
            monkeypatch.setattr(old, "datasets", lambda: [{"name": "old"}])
            assert client.get("/api/datasets", headers=operator).json()["datasets"] == [
                {"name": "old"}
            ]
            assert isinstance(command(runtime, CommandType.CONNECT), Ack)
            assert client.post("/api/setup/begin", headers=operator).status_code == 409
            assert isinstance(command(runtime, CommandType.DISCONNECT), Ack)
            before = runtime.entry.path.read_bytes()
            assert client.post("/api/setup/begin", headers=operator).is_success
            status = wait_mode(ws, "setup")
            assert status["operator"]
            cfg = client.get("/api/config", headers=operator).json()
            assert cfg["setup_cancel"] and cfg["setup_profile"]["name"] == "bench"
            assert cfg["setup_id"] == runtime._wizard.id
            assert client.get("/api/setup/ports", headers=operator).json()["roles"]["follower"]
            assert not old._thread.is_alive()
            assert not old.follower.connected and not old.camera.connected
            assert client.post("/api/setup/cancel", headers=operator).is_success
            assert wait_mode(ws, "run")["state"] == "DISCONNECTED"
            assert runtime.entry.path.read_bytes() == before
            assert runtime._worker is not old
            assert runtime._worker._clients == 1
            assert not runtime._worker.follower.connected
            assert client.get("/api/datasets", headers=operator).json()["datasets"] == []
            assert isinstance(command(runtime, CommandType.CONNECT), Ack)
            assert client.post("/api/estop", headers=viewer).json()["type"] == "ack"
            assert wait_mode(ws, "run")["state"] == "ESTOP"
        assert runtime._worker._clients == 0


def test_estop_and_connect_during_save(runtime, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    original = runtime._build_worker

    def build(entry):
        entered.set()
        assert release.wait(5)
        return original(entry)

    monkeypatch.setattr(runtime, "_build_worker", build)
    with ThreadPoolExecutor() as pool:
        saving = pool.submit(runtime.save, SAVE)
        try:
            assert entered.wait(5)
            assert runtime.snapshot().transitioning
            assert command(runtime, CommandType.CONNECT).code == ErrorCode.BUSY
            assert isinstance(runtime.request_estop("during-save").result(1), Ack)
            runtime.set_clients(1)
        finally:
            release.set()
        assert saving.result(5)["mode"] == "run"
    assert runtime.snapshot().state == State.ESTOP
    assert runtime._worker._clients == 1
    assert not runtime._worker.follower.connected and not runtime._worker.camera.connected
    assert isinstance(command(runtime, CommandType.ESTOP_RESET), Ack)
    assert runtime.snapshot().state is State.DISCONNECTED


def test_estop_between_workers_survives_setup_and_cancel(runtime, monkeypatch):
    runtime.save(SAVE)
    old = runtime._worker
    original = old.shutdown
    stopped = threading.Event()
    release = threading.Event()

    def shutdown():
        result = original()
        stopped.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(old, "shutdown", shutdown)
    with ThreadPoolExecutor() as pool:
        switching = pool.submit(runtime.begin_setup)
        try:
            assert stopped.wait(5)
            assert isinstance(runtime.request_estop("between-workers").result(1), Ack)
            assert command(runtime, CommandType.CONNECT).code == ErrorCode.BUSY
        finally:
            release.set()
        assert switching.result(5)["mode"] == "setup"
    assert runtime.snapshot().state is State.ESTOP
    runtime.cancel_setup()
    assert runtime.snapshot().state is State.ESTOP
    assert not runtime._worker.follower.connected


def test_the_stops_of_persons_are_counted_through_every_arm_and_setup(runtime):
    """The number never falls: somebody may compare it with an older one."""
    runtime.request_stop("setup", person=False).result(1)
    assert runtime.person_stops == 0, "an assistant, while the setup is open"
    runtime.request_stop("setup").result(1)
    runtime.save(SAVE)
    assert runtime.person_stops == 1, "another worker"
    runtime.request_stop("own", person=False).result(1)
    runtime.request_estop("person").result(1)
    assert runtime.person_stops == 2


def test_failed_construction_keeps_saved_profile_and_can_retry(runtime, monkeypatch):
    build = runtime._build_worker

    def fail(entry):
        raise OSError("backend unavailable")

    monkeypatch.setattr(runtime, "_build_worker", fail)
    with pytest.raises(WizardError, match="Device saved.*backend unavailable"):
        runtime.save(SAVE)
    assert runtime.snapshot().mode == "setup"
    assert not runtime.snapshot().transitioning
    saved = paths.resolve_device("bench")
    contents = saved.path.read_bytes()
    assert runtime.wizard_call("state")["roles"]["leader"]
    monkeypatch.setattr(runtime, "_build_worker", build)
    assert runtime.save(SAVE)["mode"] == "run"
    assert saved.path.read_bytes() == contents
    assert not list(saved.path.parent.glob("*.bak-*"))


def test_start_failure_closes_candidate_before_retry(runtime, monkeypatch):
    build = runtime._build_worker
    candidates = []

    def fail_start(entry):
        worker = build(entry)
        start = worker.start

        def fail():
            start()
            raise RuntimeError("start failed")

        monkeypatch.setattr(worker, "start", fail)
        candidates.append(worker)
        return worker

    monkeypatch.setattr(runtime, "_build_worker", fail_start)
    with pytest.raises(WizardError, match="start failed"):
        runtime.save(SAVE)
    assert runtime.snapshot().mode == "setup"
    assert not candidates[0]._thread.is_alive()
    assert not candidates[0]._preview_enc._thread.is_alive()
    monkeypatch.setattr(runtime, "_build_worker", build)
    runtime.save(SAVE)
    assert runtime._worker is not candidates[0]


def test_setup_refuses_unconfirmed_worker_shutdown(runtime, monkeypatch):
    runtime.save(SAVE)
    old = runtime._worker
    original = old.shutdown

    def unconfirmed():
        original()
        return False

    monkeypatch.setattr(old, "shutdown", unconfirmed)
    with pytest.raises(RuntimeConflict, match="release not confirmed"):
        runtime.begin_setup()
    assert runtime._worker is old and runtime.snapshot().worker_stale
    assert runtime.snapshot().mode == "run"
    assert command(runtime, CommandType.CONNECT).code == ErrorCode.BUSY
    assert runtime.request_estop("unconfirmed").result(1).code == ErrorCode.INTERNAL


def test_setup_refuses_queued_jobs(runtime, monkeypatch):
    runtime.save(SAVE)
    jobs = runtime.jobs
    # Keep the queued record local. No external runner is needed for this case.
    monkeypatch.setattr(jobs, "_start_next", lambda *args: None)
    jobs.store.new("sleep", None, {})
    with pytest.raises(RuntimeConflict, match="queued or running jobs"):
        runtime.begin_setup()
    assert runtime.snapshot().mode == "run"


def test_timed_out_preview_blocks_handoff_until_thread_ends(runtime, monkeypatch):
    release = threading.Event()
    wizard = runtime._wizard
    monkeypatch.setattr(setupmode, "PROBE_TIMEOUT_S", 0.02)

    def probe(draft):
        release.wait(5)
        return b"", {}

    monkeypatch.setattr(wizard, "_probe", probe)
    try:
        with pytest.raises(WizardError, match="did not answer"):
            runtime.wizard_call("preview", {"path": "0"})
        with pytest.raises(RuntimeConflict, match="camera operation"):
            runtime.save(SAVE)
        assert not paths.devices_dir().joinpath("bench.yaml").exists()
    finally:
        release.set()
        wizard._probe_thread.join(2)
    runtime.save(SAVE)
    assert runtime.snapshot().mode == "run"


def test_active_calibration_refuses_save_and_estop_releases_it(runtime):
    assert runtime.wizard_call("calibrate_start", "follower")["state"] == "ready"
    with pytest.raises(RuntimeConflict, match="calibration"):
        runtime.save(SAVE)
    assert isinstance(runtime.request_estop("calibration").result(1), Ack)
    assert runtime.wizard_call("calibrate_status")["state"] == "cancelled"
    runtime.save(SAVE)
    assert runtime.snapshot().mode == "run"


def test_job_preview_and_submit_use_new_worker(runtime, monkeypatch):
    runtime.save(SAVE)
    old = runtime._worker
    monkeypatch.setattr(old, "job_params", lambda *args: {"worker": "old"})
    monkeypatch.setattr("armlab.targets.preview", lambda params: params)
    monkeypatch.setattr(
        runtime.jobs, "submit", lambda kind, dataset, params: {"id": params["worker"]}
    )
    with TestClient(create_app(runtime, sessions=None), base_url="http://localhost") as client:
        body = {"kind": "ssh_send", "dataset": "demo", "params": {}}
        assert client.post("/api/jobs/preview", json=body).json()["plan"] == {"worker": "old"}
        assert client.post("/api/jobs", json=body).json()["id"] == "old"
        runtime.begin_setup()
        assert client.post("/api/jobs/preview", json=body).status_code == 409
        assert client.post("/api/jobs", json=body).status_code == 409
        runtime.cancel_setup()
        monkeypatch.setattr(runtime._worker, "job_params", lambda *args: {"worker": "new"})
        assert client.post("/api/jobs/preview", json=body).json()["plan"] == {"worker": "new"}
        assert client.post("/api/jobs", json=body).json()["id"] == "new"


def test_pending_command_blocks_run_to_setup(runtime, monkeypatch):
    from concurrent.futures import Future

    runtime.save(SAVE)
    future = Future()
    monkeypatch.setattr(runtime._worker, "submit", lambda command: future)
    assert runtime.submit(Command(type=CommandType.CONNECT)) is future
    with pytest.raises(RuntimeConflict, match="operation is still running"):
        runtime.begin_setup()
    future.cancel()
    runtime.begin_setup()
    assert runtime.snapshot().mode == "setup"


def test_save_during_rerun_updates_same_mock_profile(runtime):
    runtime.save(SAVE)
    path = runtime.entry.path
    runtime.begin_setup()
    body = {**SAVE, "update": True, "follower_id": "new-id"}
    runtime.save(body)
    assert runtime.entry.path == path
    device = load_device(path)
    assert device.is_mock and device.robot.id == "new-id"
    assert isinstance(runtime._worker.follower, MockArm)
    assert runtime.snapshot().state == State.DISCONNECTED
    assert paths.resolve_device(None).path == path
    assert list(path.parent.glob("bench.yaml.bak-*"))


def test_failed_shutdown_exception_keeps_setup_blocked(runtime, monkeypatch):
    build = runtime._build_worker

    def candidate(entry):
        worker = build(entry)
        start, shutdown = worker.start, worker.shutdown

        def fail_start():
            start()
            raise RuntimeError("start failed")

        def fail_shutdown():
            shutdown()
            raise RuntimeError("shutdown failed")

        monkeypatch.setattr(worker, "start", fail_start)
        monkeypatch.setattr(worker, "shutdown", fail_shutdown)
        return worker

    monkeypatch.setattr(runtime, "_build_worker", candidate)
    with pytest.raises(WizardError, match="start failed"):
        runtime.save(SAVE)
    assert runtime.snapshot().worker_stale
    with pytest.raises(RuntimeConflict, match="release not confirmed"):
        runtime.wizard_call("ports")
    with pytest.raises(RuntimeConflict, match="release not confirmed"):
        runtime.save(SAVE)


def test_wizard_failure_rebuilds_disconnected_run_worker(runtime, monkeypatch):
    runtime.save(SAVE)
    old = runtime._worker
    path = runtime.entry.path

    def fail(self, device):
        raise OSError("could not list ports")

    monkeypatch.setattr(setupmode.Wizard, "prepare_update", fail)
    with pytest.raises(WizardError, match="could not list ports"):
        runtime.begin_setup()
    assert runtime.snapshot().mode == "run"
    assert runtime.snapshot().state == State.DISCONNECTED
    assert runtime.entry.path == path
    assert runtime._worker is not old
    assert not old._thread.is_alive()
    assert not runtime._worker.follower.connected


def test_estop_during_refused_transition_latches_old_worker(runtime, monkeypatch):
    runtime.save(SAVE)
    old = runtime._worker
    entered = threading.Event()
    release = threading.Event()

    def busy():
        entered.set()
        assert release.wait(5)
        return False

    monkeypatch.setattr(runtime.jobs, "pause_if_idle", busy)
    with ThreadPoolExecutor() as pool:
        switching = pool.submit(runtime.begin_setup)
        try:
            assert entered.wait(5)
            assert isinstance(runtime.request_estop("refused-transition").result(1), Ack)
        finally:
            release.set()
        with pytest.raises(RuntimeConflict, match="queued or running jobs"):
            switching.result(5)
    assert runtime._worker is old and runtime.snapshot().mode == "run"
    assert runtime.snapshot().state is State.ESTOP
    assert not old.follower.connected


def test_shutdown_has_a_bounded_wait_for_a_transition(runtime, monkeypatch, caplog):
    import armlab.agent.runtime as runtime_module

    monkeypatch.setattr(runtime_module, "TRANSITION_SHUTDOWN_TIMEOUT_S", 0.02, raising=False)
    runtime._transition_done.clear()
    finished = threading.Event()
    wizard = runtime._wizard
    closed = threading.Event()
    monkeypatch.setattr(wizard, "emergency", lambda reason: closed.set())

    def shutdown():
        runtime.shutdown()
        finished.set()

    thread = threading.Thread(target=shutdown, daemon=True)
    thread.start()
    try:
        assert finished.wait(0.5)
        assert closed.is_set()
        assert "transition" in caplog.text.lower()
    finally:
        runtime._transition_done.set()
        thread.join(2)


def test_identity_callback_updates_each_successful_mode(runtime):
    changes = []
    runtime._on_mode_change = lambda entry, mode, generation: changes.append(
        (entry.name if entry else None, mode, generation)
    )
    runtime.save(SAVE)
    runtime.begin_setup()
    runtime.cancel_setup()
    assert changes == [("bench", "run", 1), ("bench", "setup", 2), ("bench", "run", 3)]


def test_failed_identity_write_leaves_setup_available(runtime):
    def fail(*args):
        raise OSError("agent record unavailable")

    runtime._on_mode_change = fail
    with pytest.raises(WizardError, match="agent record unavailable"):
        runtime.save(SAVE)
    assert runtime.snapshot().mode == "setup"
    assert runtime.wizard_call("state")["roles"]


def test_shutdown_timeout_does_not_wait_forever_for_wizard_close(runtime, monkeypatch):
    import armlab.agent.runtime as runtime_module

    monkeypatch.setattr(runtime_module, "TRANSITION_SHUTDOWN_TIMEOUT_S", 0.02)
    runtime._transition_done.clear()
    closed = threading.Event()
    release = threading.Event()

    def emergency(reason):
        closed.set()
        release.wait(2)

    monkeypatch.setattr(runtime._wizard, "emergency", emergency)
    thread = threading.Thread(target=runtime.shutdown, daemon=True)
    thread.start()
    try:
        assert closed.wait(0.5)  # an attempt to release the confirmed owner was made
        thread.join(0.5)
        assert not thread.is_alive()
    finally:
        release.set()
        runtime._transition_done.set()
        thread.join(2)


def test_failed_begin_record_write_keeps_old_worker(runtime):
    runtime.save(SAVE)
    old = runtime._worker

    def fail(*args):
        raise OSError("agent record unavailable")

    runtime._on_mode_change = fail
    with pytest.raises(WizardError, match="agent record unavailable"):
        runtime.begin_setup()
    assert runtime._worker is old
    assert runtime.snapshot().mode == "run"
    assert old._thread.is_alive()


def test_saving_second_profile_preserves_configured_default(runtime):
    existing = paths.devices_dir() / "first.yaml"
    existing.parent.mkdir(parents=True)
    existing.write_bytes((paths.BUILTIN_DEVICES / "mock.yaml").read_bytes())
    (paths.config_dir() / "config.yaml").write_text("default_device: first\n")
    runtime.save(SAVE)
    assert runtime.entry.name == "bench"
    assert paths.resolve_device(None).name == "first"


def test_setup_has_no_live_pictures(runtime):
    """Its worker has no cameras: a panel that still watches one must not reach it."""
    runtime.save(SAVE)
    assert runtime.extra_preview_owner() is runtime._worker
    runtime.begin_setup()
    assert runtime.extra_preview_owner() is None and runtime.preview_owner() is None
    runtime.cancel_setup()
    assert runtime.extra_preview_owner() is runtime._worker

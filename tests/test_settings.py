"""Settings on a managed mock agent, isolated from the user's files."""

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import oscompat, paths, recording, settings, training
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.cli.setup import update_device_file
from armlab.config import SafetyConfig, load_device
from armlab.protocol import Ack, Command, CommandType, State
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_agent_runtime import command
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role


@pytest.fixture
def path(tmp_path, monkeypatch):
    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    p = paths.devices_dir() / "bench.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(paths.resolve_device("mock").path.read_bytes())
    return p


def rev(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, changes, revision=None):
    from armlab.settings import save_device

    return save_device(path, changes, revision or rev(path))


@pytest.mark.parametrize("key", ["robot.port", "safety.estop_mode", "targets.x", "loop.teleop_hz"])
def test_only_listed_keys_can_change(path, key):
    with pytest.raises(ValueError):
        save(path, {key: 10})


@pytest.mark.parametrize(
    "changes",
    [
        {"loop.record_hz": 17},
        {"preview.width": 0},
        {"preview.quality": 101},
        {"datasets.write_root": "missing"},
        {"preview.fps": True},
    ],
)
def test_invalid_value_leaves_the_file_as_it_was(path, changes):
    before = rev(path)
    with pytest.raises(ValueError):
        save(path, changes)
    assert rev(path) == before and not list(path.parent.glob("*.bak-*"))


def test_backup_is_made_first(path, monkeypatch):
    write = oscompat.atomic_write_text

    def check(p, text):
        assert next(p.parent.glob("*.bak-*")).read_bytes() == p.read_bytes()
        write(p, text)

    monkeypatch.setattr(oscompat, "atomic_write_text", check)
    backup, changed = save(path, {"preview.fps": 15})
    assert backup.exists() and changed == ["preview.fps"]


def test_file_edited_meanwhile_is_not_overwritten(path):
    old = rev(path)
    path.write_bytes(path.read_bytes() + b"# edit")
    with pytest.raises(RuntimeError):
        save(path, {"preview.fps": 15}, old)
    assert path.read_bytes().endswith(b"# edit")


def test_setup_still_updates_a_device_file(path):
    _, backup, changed = update_device_file(
        "bench",
        ("mock://follower", "new"),
        ("mock://leader", "lead"),
        path.parent,
        [],
        scan=lambda: (),
        mock=True,
    )
    assert backup.exists() and "robot.id" in changed and load_device(path).robot.id == "new"


def test_other_keys_survive(path):
    before = load_device(path)
    save(path, {"preview.fps": 15})
    before.preview.fps = 15
    assert load_device(path) == before


@pytest.fixture
def agent(path):
    runtime = AgentRuntime.running(paths.resolve_device(path), SafetyConfig())
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.shutdown()


def change(agent):
    return agent.save_settings({"record.streaming_encode": True}, rev(agent.entry.path))


def test_settings_are_refused_while_connected(agent):
    command(agent, CommandType.CONNECT)
    with pytest.raises(RuntimeConflict):
        change(agent)


def test_settings_are_refused_while_a_job_runs(agent, monkeypatch):
    monkeypatch.setattr(agent.jobs, "pause_if_idle", lambda: False)
    with pytest.raises(RuntimeConflict):
        change(agent)


def test_failed_start_restores_the_old_settings(agent, path, monkeypatch):
    old = rev(path)
    build = agent._build_worker

    def fail(entry):
        if load_device(entry.path).record.streaming_encode:
            raise RuntimeError("failed")
        return build(entry)

    monkeypatch.setattr(agent, "_build_worker", fail)
    with pytest.raises(RuntimeConflict):
        change(agent)
    assert (
        rev(path) == old and agent.generation == 1 and agent.snapshot().state == State.DISCONNECTED
    )


def test_estop_latch_survives_a_settings_change(agent, monkeypatch):
    build = agent._build_worker

    def stop(entry):
        agent.request_estop("stop")
        return build(entry)

    monkeypatch.setattr(agent, "_build_worker", stop)
    result = change(agent)
    assert result["applied"] == "restart"
    assert agent.snapshot().state == State.ESTOP
    with pytest.raises(RuntimeConflict):
        change(agent)
    with pytest.raises(RuntimeConflict):
        agent.save_settings({"preview.fps": 15}, rev(agent.entry.path))


@pytest.fixture
def client(agent):
    with TestClient(create_app(agent, sessions=None), base_url=ORIGIN) as c:
        yield c


def trash(agent, name):
    root = Path(agent._worker.device.datasets.write_root)
    (root / name / "meta").mkdir(parents=True)
    (root / name / "meta/info.json").write_bytes(b"{}")
    return recording.trash_dataset(root, name)


def test_empty_deletes_only_what_was_confirmed(agent, client):
    first = trash(agent, "first")
    row = client.get("/api/settings").json()["storage"]["trash"][0]
    later = trash(agent, "later")
    assert row["bytes"] == 2 and row["name"] == "first"
    assert client.post("/api/trash/empty", json={"entries": [row["entry"]]}).json()["deleted"] == 1
    assert later.exists() and not first.exists()


def test_restore_does_not_overwrite(agent, client):
    entry = trash(agent, "first")
    (entry.parent.parent / "first").mkdir()
    assert client.post("/api/trash/restore", json={"entry": entry.name}).status_code == 409
    assert entry.exists()


def test_higher_limit_asks_first(client):
    body = {
        "revision": client.get("/api/settings").json()["training"]["revision"],
        "max_job_usd": "15.01",
    }
    url = "/api/settings/training"
    assert client.post(url, json=body).status_code == 409
    assert training.load_limits().max_job_usd == 5
    body["confirm_increase"] = True
    assert client.post(url, json=body).status_code == 200
    assert str(training.load_limits().max_job_usd) == "15.01"
    assert client.post(url, json=body).status_code == 409


def test_damaged_training_yaml_is_reported(client):
    training.limits_file().write_text("[broken")
    assert client.get("/api/settings").json()["training"]["error"]


def test_settings_require_operator(agent):
    sessions = PanelSessions()
    with TestClient(create_app(agent, sessions=sessions), base_url=ORIGIN) as c:
        operator = tab(c, issue(c, sessions))
        viewer = tab(c)
        with socket_for(c, operator) as ws:
            assert c.post("/api/session/take", headers=operator).is_success
            wait_role(ws, True)
            data = c.get("/api/settings", headers=viewer).json()
            body = {"changes": {"preview.fps": 15}, "revision": data["device"]["revision"]}
            for route in ("settings/device", "settings/training", "trash/restore", "trash/empty"):
                assert c.post("/api/" + route, headers=viewer, json=body).status_code == 403
            url = "/api/settings/device"
            assert (
                c.post(
                    url, headers=operator, json={**body, "changes": {"robot.port": "bad"}}
                ).status_code
                == 400
            )
            assert c.post(url, headers=operator, json=body).json()["changed"] == ["preview.fps"]
            assert c.post(url, headers=operator, json=body).status_code == 409
            assert (
                c.get("/api/settings", headers=viewer).json()["device"]["values"]["preview.fps"]
                == 15
            )


def test_unsafe_trash_batch_is_rejected_before_deleting(agent, client, tmp_path):
    entry = trash(agent, "first")
    for bad in ["../outside", "a/../b", str(tmp_path), None]:
        assert (
            client.post("/api/trash/empty", json={"entries": [entry.name, bad]}).status_code == 400
        )
        assert entry.exists()
    assert client.post("/api/trash/restore", json={"entry": entry.name}).is_success
    assert client.post("/api/trash/restore", json={"entry": entry.name}).status_code == 404


def test_link_in_trash_is_refused(agent, client, tmp_path):
    entry = trash(agent, "first")
    link = entry.with_name("other-20261222-123456")
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Links unavailable")
    assert (
        client.post("/api/trash/empty", json={"entries": [entry.name, link.name]}).status_code
        == 400
    )
    assert entry.exists()


def test_targets_hide_commands_and_paths(client):
    (paths.config_dir() / "targets.yaml").write_text("lab: {ssh: robot@lab, activate: secret}")
    result = client.get("/api/settings")
    assert result.json()["targets"] == [{"name": "lab", "ssh": "robot@lab"}]
    assert "secret" not in result.text


def test_storage_uses_the_folder_picker_boundary(agent, client, path, tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [allowed.resolve()])

    def choose(folder):
        return client.post(
            "/api/settings/device",
            json={"changes": {"datasets.write_root": str(folder)}, "revision": rev(path)},
        )

    old = agent._worker.device.datasets.write_root
    assert choose(tmp_path).status_code == 400
    assert choose(allowed).is_success
    assert old in load_device(path).datasets.read_roots


def test_linked_trash_root_is_rejected(agent, client, tmp_path):
    root = Path(agent._worker.device.datasets.write_root)
    root.mkdir(parents=True, exist_ok=True)
    entry = tmp_path / "outside-20261222-123456"
    entry.mkdir()
    try:
        (root / ".trash").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Links unavailable")
    assert client.post("/api/trash/empty", json={"entries": [entry.name]}).status_code == 400
    assert entry.exists()


def test_invalid_device_yaml_does_not_escape_the_api(client, path):
    path.write_text("[broken")
    response = client.post(
        "/api/settings/device", json={"changes": {"preview.fps": 15}, "revision": rev(path)}
    )
    assert response.status_code == 400 and "broken" not in response.text


def test_training_limit_is_refused_while_connected(agent, client):
    command(agent, CommandType.CONNECT)
    data = client.get("/api/settings").json()
    assert not data["device"]["editable"]
    assert (
        client.post(
            "/api/settings/training",
            json={"max_job_usd": 2, "revision": data["training"]["revision"]},
        ).status_code
        == 409
    )
    assert training.load_limits().max_job_usd == 5


def test_restore_respects_a_recording_on_case_insensitive_drives(agent, client, monkeypatch):
    entry = trash(agent, "first")
    monkeypatch.setattr(agent._worker, "recording_dataset", lambda: "FIRST")
    assert client.post("/api/trash/restore", json={"entry": entry.name}).status_code == 409
    assert entry.exists()


def test_outside_device_is_read_only(agent, path, tmp_path):
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(path.read_bytes())
    agent.entry = paths.resolve_device(outside)
    assert not agent.read_settings()["device"]["editable"]
    with pytest.raises(RuntimeConflict):
        change(agent)
    assert rev(outside) == rev(path)


# ------------------------------------------------------------------ live settings


def _wait_state(agent, predicate, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        snap = agent.snapshot()
        if predicate(snap):
            return snap
        time.sleep(0.01)
    pytest.fail(f"timed out waiting for state; last={agent.snapshot().state}")


def _record_one_episode(agent, dataset_name, episode_s=1.0):
    reply = agent.submit(
        Command(
            type=CommandType.RECORD_START,
            args={
                "dataset": dataset_name,
                "task": "pick cube",
                "episodes": 1,
                "episode_s": episode_s,
                "countdown_s": 0,
            },
        )
    ).result(10)
    assert isinstance(reply, Ack), reply
    _wait_state(agent, lambda s: s.job.phase == "ready", timeout=5.0)
    assert isinstance(command(agent, CommandType.RECORD_NEXT), Ack)
    _wait_state(agent, lambda s: s.job.phase == "saving", timeout=5.0)
    _wait_state(agent, lambda s: s.state == State.IDLE and s.job.phase is None, timeout=10.0)


def test_the_folder_changes_while_teleop_runs(agent, path, tmp_path, monkeypatch):
    new_root = tmp_path / "new_datasets"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])

    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    _wait_state(agent, lambda s: s.state == State.TELEOP)
    worker_before = agent._worker
    gen_before = agent.generation

    result = agent.save_settings({"datasets.write_root": str(new_root)}, rev(path))
    assert result["applied"] == "live"
    assert result["backup"] is not None
    assert "datasets.write_root" in result["changed"]
    assert agent._worker is worker_before
    assert agent.generation == gen_before
    assert agent.snapshot().state == State.TELEOP
    assert Path(agent._worker.device.datasets.write_root) == new_root


def test_the_next_recording_goes_to_the_new_folder(agent, path, tmp_path, monkeypatch):
    new_root = tmp_path / "moved_datasets"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])
    old_root = Path(agent._worker.device.datasets.write_root).expanduser()

    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    res = agent.save_settings({"datasets.write_root": str(new_root)}, rev(path))
    assert res["applied"] == "live"

    _record_one_episode(agent, "after_move", episode_s=1.0)
    assert (new_root / "after_move" / "meta" / "info.json").is_file()
    assert not (old_root / "after_move").exists()


def test_the_preview_changes_without_a_restart(agent, path):
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    worker_before = agent._worker
    gen_before = agent.generation

    res = agent.save_settings(
        {
            "preview.fps": 12,
            "preview.width": 640,
            "preview.quality": 55,
            "preview.during_recording": "low",
        },
        rev(path),
    )
    assert res["applied"] == "live"
    assert agent._worker is worker_before
    assert agent.generation == gen_before
    assert agent.snapshot().state == State.TELEOP
    assert worker_before._preview_enc.normal_fps == 12.0
    assert worker_before._preview_enc.width == 640
    assert worker_before._preview_enc.quality == 55
    assert worker_before.device.preview.during_recording == "low"
    snap = agent.snapshot()
    assert snap.camera.preview_fps == 12.0 and snap.camera.preview_width == 640


def test_a_new_record_rate_is_used_by_the_next_recording(agent, path):
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    worker_before = agent._worker
    gen_before = agent.generation

    res = agent.save_settings({"loop.record_hz": 15}, rev(path))
    assert res["applied"] == "live"
    assert agent._worker is worker_before and agent.generation == gen_before
    assert agent.public_config()["loop"]["record_hz"] == 15

    _record_one_episode(agent, "rate15", episode_s=1.0)
    root = Path(agent._worker.device.datasets.write_root).expanduser()
    info = json.loads((root / "rate15" / "meta" / "info.json").read_text(encoding="utf-8"))
    assert info["fps"] == 15
    # 1.0 s at 15 Hz produces ~15 frames (clearly below 30 Hz's ~30 frames).
    assert 8 <= info["total_frames"] <= 22


def test_refused_while_recording_running_or_replaying(agent, path, client):
    agent.set_clients(1)
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    # 1) Recording
    reply = agent.submit(
        Command(
            type=CommandType.RECORD_START,
            args={"dataset": "busy_rec", "task": "t", "episodes": 1, "episode_s": 2.0},
        )
    ).result(10)
    assert isinstance(reply, Ack)
    _wait_state(agent, lambda s: s.state == State.RESETTING)
    before = rev(path)
    with pytest.raises(RuntimeConflict, match="[Rr]ecording"):
        agent.save_settings({"preview.fps": 12}, before)
    assert rev(path) == before
    fields = client.get("/api/settings").json()["device"]["fields"]
    assert fields["preview.fps"]["needs"] == "live"
    assert fields["preview.fps"]["locked"] is not None
    assert isinstance(command(agent, CommandType.RECORD_STOP), Ack)
    _wait_state(agent, lambda s: s.state == State.IDLE)

    # 2) Running a policy model (practice model on mock device)
    practice_id = "0" * 12
    assert client.post(f"/api/models/{practice_id}/load").is_success
    _wait_state(agent, lambda s: s.policy.state == "ready", timeout=10.0)
    stops = agent.snapshot().stops
    assert isinstance(
        agent.submit(
            Command(type=CommandType.POLICY_HOME, args={"model": practice_id, "stops": stops})
        ).result(5),
        Ack,
    )
    _wait_state(agent, lambda s: s.state == State.IDLE and s.policy.at_start, timeout=5.0)
    stops = agent.snapshot().stops
    assert isinstance(
        agent.submit(
            Command(
                type=CommandType.POLICY_START,
                args={"model": practice_id, "seconds": 5, "look_every_s": 0.5, "stops": stops},
            )
        ).result(5),
        Ack,
    )
    _wait_state(agent, lambda s: s.state == State.POLICY)
    before = rev(path)
    with pytest.raises(RuntimeConflict, match="[Mm]odel"):
        agent.save_settings({"preview.fps": 12}, before)
    assert rev(path) == before
    assert isinstance(agent.request_stop("stop-policy").result(5), Ack)
    _wait_state(agent, lambda s: s.state == State.IDLE)
    assert client.post("/api/models/unload").is_success

    # 3) Replaying a recorded episode
    import numpy as np

    from armlab.replay import Recorded

    goals = np.tile(np.array([15.0, -80.0, 80.0, 10.0, 0.0, 14.0], dtype=float), (90, 1))
    goals[:, 0] += np.linspace(0.0, 10.0, 90)
    episode = Recorded(
        dataset="for_replay",
        episode=0,
        fps=15.0,
        goals=goals,
        source="mock",
        seed=None,
        scene_id=None,
        gripper_turn=None,
    )
    agent._worker._set_episode(episode)
    rid = episode.id
    stops = agent.snapshot().stops
    assert isinstance(
        agent.submit(
            Command(type=CommandType.REPLAY_HOME, args={"replay": rid, "stops": stops})
        ).result(5),
        Ack,
    )
    _wait_state(agent, lambda s: s.state == State.IDLE and s.replay.at_start, timeout=5.0)
    stops = agent.snapshot().stops
    assert isinstance(
        agent.submit(
            Command(type=CommandType.REPLAY_START, args={"replay": rid, "stops": stops})
        ).result(5),
        Ack,
    )
    _wait_state(agent, lambda s: s.state == State.REPLAY)
    before = rev(path)
    with pytest.raises(RuntimeConflict, match="[Rr]eplay"):
        agent.save_settings({"preview.fps": 12}, before)
    assert rev(path) == before
    assert isinstance(agent.request_stop("stop-replay").result(5), Ack)
    _wait_state(agent, lambda s: s.state == State.IDLE)


def test_a_failed_apply_restores_the_file(agent, path, monkeypatch):
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    before_rev = rev(path)
    before_fps = agent._worker.device.preview.fps

    def boom(device):
        raise RuntimeError("cannot apply now")

    monkeypatch.setattr(agent._worker, "apply_settings", boom)
    with pytest.raises(RuntimeConflict, match="cannot apply now"):
        agent.save_settings({"preview.fps": 12}, before_rev)
    assert rev(path) == before_rev
    assert agent._worker.device.preview.fps == before_fps
    assert agent.snapshot().state == State.TELEOP


def test_streaming_still_restarts(agent, path, client):
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    data = client.get("/api/settings").json()
    assert data["device"]["fields"]["record.streaming_encode"]["needs"] == "reconnect"
    assert data["device"]["fields"]["record.streaming_encode"]["locked"] is not None
    assert data["device"]["fields"]["preview.fps"] == {"needs": "live", "locked": None}
    with pytest.raises(RuntimeConflict):
        agent.save_settings({"record.streaming_encode": True}, rev(path))

    assert isinstance(command(agent, CommandType.DISCONNECT), Ack)
    _wait_state(agent, lambda s: s.state == State.DISCONNECTED)
    worker_before = agent._worker
    gen_before = agent.generation
    res = agent.save_settings({"record.streaming_encode": True}, rev(path))
    assert res["applied"] == "restart"
    assert agent._worker is not worker_before
    assert agent.generation == gen_before + 1
    assert load_device(path).record.streaming_encode is True


def test_checking_the_folder_happens_off_the_control_thread(agent, path, tmp_path, monkeypatch):
    new_root = tmp_path / "slow_net_disk"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])

    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    _wait_state(agent, lambda s: s.state == State.TELEOP)
    control_tid = agent._worker._thread.ident
    assert control_tid is not None

    folder_threads: list[int] = []
    disk_threads: list[int] = []
    real_folder = settings._folder
    real_free = recording.free_bytes

    def slow_folder(*args, **kwargs):
        folder_threads.append(threading.get_ident())
        time.sleep(0.15)
        return real_folder(*args, **kwargs)

    def slow_free(folder):
        disk_threads.append(threading.get_ident())
        time.sleep(0.15)
        return real_free(folder)

    monkeypatch.setattr(settings, "_folder", slow_folder)
    monkeypatch.setattr("armlab.worker.free_bytes", slow_free)

    res = agent.save_settings({"datasets.write_root": str(new_root)}, rev(path))
    assert res["applied"] == "live"
    assert folder_threads and control_tid not in folder_threads
    # Wait briefly for background disk probe after write_root change.
    end = time.monotonic() + 2.0
    while not disk_threads and time.monotonic() < end:
        time.sleep(0.02)
    assert control_tid not in disk_threads
    assert agent.snapshot().state == State.TELEOP
    assert not agent.snapshot().worker_stale


def test_race_between_record_start_and_live_settings_leaves_no_half_state(
    agent, path, tmp_path, monkeypatch
):
    new_root = tmp_path / "race_root"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])
    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    before_rev = rev(path)
    barrier = threading.Barrier(2)

    def start_rec():
        barrier.wait(5)
        return agent.submit(
            Command(
                type=CommandType.RECORD_START,
                args={"dataset": "raced", "task": "t", "episodes": 1, "episode_s": 1.0},
            )
        ).result(10)

    def change_root():
        barrier.wait(5)
        try:
            return agent.save_settings({"datasets.write_root": str(new_root)}, before_rev)
        except RuntimeConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_rec = pool.submit(start_rec)
        f_set = pool.submit(change_root)
        rec_reply, set_reply = f_rec.result(15), f_set.result(15)

    assert isinstance(rec_reply, Ack)
    if isinstance(set_reply, RuntimeConflict):
        # Settings lost the race: file must be restored and recording stays in old folder.
        assert rev(path) == before_rev
        assert Path(agent._worker.device.datasets.write_root) != new_root
    else:
        # Settings won the race: recording must have opened in new_root.
        assert set_reply["applied"] == "live"
        assert (new_root / "raced").exists()
    assert isinstance(command(agent, CommandType.RECORD_STOP), Ack)


@pytest.mark.timing
def test_live_settings_during_teleop_has_no_late_ticks(agent, path, tmp_path, monkeypatch):
    new_root = tmp_path / "timed_root"
    new_root.mkdir()
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])

    assert isinstance(command(agent, CommandType.CONNECT), Ack)
    assert isinstance(command(agent, CommandType.TELEOP_START), Ack)
    _wait_state(agent, lambda s: s.state == State.TELEOP)
    time.sleep(0.25)  # warm up loop
    start_seq = agent.benchmark_samples(0)["next_seq"]

    res = agent.save_settings(
        {"datasets.write_root": str(new_root), "preview.fps": 15, "preview.quality": 60},
        rev(path),
    )
    assert res["applied"] == "live"
    time.sleep(0.4)
    samples = [s for s in agent.benchmark_samples(start_seq)["samples"] if s["dt_ms"] is not None]
    assert len(samples) >= 20
    worst_late_ms = max(s["dt_ms"] - s["period_ms"] for s in samples)
    worst_tick_ms = max(s["tick_ms"] for s in samples)
    assert worst_late_ms < 25.0, f"late tick during live settings: {worst_late_ms:.1f} ms"
    assert worst_tick_ms < 25.0, f"slow tick during live settings: {worst_tick_ms:.1f} ms"
    assert agent.snapshot().state == State.TELEOP

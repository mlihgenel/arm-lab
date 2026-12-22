"""Settings on a managed mock agent, isolated from the user's files."""

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import oscompat, paths, recording, training
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.cli.setup import update_device_file
from armlab.config import SafetyConfig, load_device
from armlab.protocol import CommandType, State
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
    return agent.save_settings({"preview.fps": 15}, rev(agent.entry.path))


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
        if load_device(entry.path).preview.fps == 15:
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
    change(agent)
    assert agent.snapshot().state == State.ESTOP
    with pytest.raises(RuntimeConflict):
        change(agent)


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

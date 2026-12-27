"""A scene of the user from its file to the simulation, the recording and the panel."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import paths
from armlab.cli import main
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, CommandType, ErrorCode, State
from armlab.sim import scenebuild, scenefile, settings
from armlab.sim.scene3d import describe
from armlab.sim.scenestore import SceneStore
from tests.test_sim_gripper_turn import _sim_worker
from tests.test_sim_recording import _record_one, make_rig, short_episodes  # noqa: F401
from tests.test_sim_scene_choice import _cmd
from tests.test_sim_selection import fake_backends, source  # noqa: F401
from tests.test_sim_server import _sim_arm_with_cameras, _wait_until

C = CommandType
FILES = Path(__file__).parent / "fixtures/scenes"
DESK = scenefile.parse((FILES / "tidy-desk.yaml").read_text(encoding="utf-8"))
CROWD = scenefile.parse((FILES / "crowded.yaml").read_text(encoding="utf-8"))
OTHER = DESK.model_copy(update={"title": "Other", "look": "dusk"})


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    store = SceneStore()
    store.save("desk", DESK, None)
    return store


# ---------------------------------------------------------------- the simulation


def test_the_process_simulates_the_file(store):
    pytest.importorskip("mujoco")
    store.save("crowd", CROWD, None)
    arm, _ = _sim_arm_with_cameras()
    arm.set_scene("crowd")
    arm.connect()
    try:
        info = arm.scene_info()
        assert info["scene"] == "crowd" and info["file"] == scenefile.content(CROWD)
        assert info["scene_id"] == scenebuild.UserTable(CROWD).scene_id()
        _wait_until(lambda: set(arm.live_pose()["objects"]) == _items(CROWD))
        places = scenebuild.places(CROWD, arm.scene_seed)
        for name, (x, y, _) in places.items():
            assert arm.live_pose()["objects"][scenebuild.item(name)][:2] == pytest.approx(
                [x, y], abs=0.003
            )
        arm.reset_scene(77)
        _wait_until(lambda: arm.scene_ready and arm.scene_resets == 1)
        assert arm.scene_success is False
    finally:
        arm.disconnect(torque_off=True)


def _items(file):
    return {scenebuild.item(part.id) for part in file.objects if not part.fixed}


def test_the_scene_camera_of_the_file_is_recorded(store):
    pytest.importorskip("mujoco")
    import numpy as np

    from armlab.config import CameraConfig
    from tests.test_sim_views import _sim_device

    device = _sim_device()
    cameras = {
        "wrist": device.cameras["front"],
        "front": CameraConfig(type="sim", path="sim://scene", width=320, height=240, fps=30),
    }
    seen = []
    for view in ("side", "top"):
        file = DESK.model_copy(
            update={"cameras": scenefile.Cameras.model_validate({"scene": {"from": view}})}
        )
        store.save(view, file, None)
        arm = SimArm(device.robot, cameras=cameras)
        arm.set_scene(view)
        arm.connect()
        try:
            arm.open_extra_camera("front")
            arm.reset_scene(3)
            _wait_until(lambda a=arm: a.scene_ready and a.scene_resets == 1)
            seen.append(arm.observe()["front"].astype(int))
        finally:
            arm.disconnect(torque_off=True)
    assert np.abs(seen[0] - seen[1]).mean() > 5


def test_the_process_does_not_run_another_version_of_the_file(store):
    """The agent and the process read the file one after the other: it can change in between."""
    path = store.folder / "desk.yaml"
    command = [sys.executable, "-m", "armlab.sim.server", "--scene", "desk"]
    for file, version in ((path, "0" * 12), (path.with_name("gone.yaml"), "0" * 12)):
        done = subprocess.run(
            [*command, "--scene-file", str(file), "--scene-revision", version],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=20,
            cwd=Path(__file__).parents[1],
        )
        assert done.returncode == 1 and b"scene" in done.stdout, done


def test_the_file_is_read_again_when_the_arm_connects(store, monkeypatch):
    from tests.test_sim_views import _sim_device

    started = []

    def popen(cmd, **kwargs):
        started.append(cmd)
        raise OSError("not started")

    monkeypatch.setattr("armlab.hw.sim.subprocess.Popen", popen)
    arm = SimArm(_sim_device().robot, cameras={})
    arm.set_scene("desk")
    first = arm.scene_revision
    second = store.save("desk", OTHER, first)
    with pytest.raises(ConnectionError):
        arm.connect()
    assert started[0][started[0].index("--scene-revision") + 1] == second == arm.scene_revision
    store.trash("desk")
    with pytest.raises(ConnectionError, match="desk"):
        arm.connect()
    assert len(started) == 1
    arm.set_scene("cube")
    assert arm.scene_revision is None and arm.scene_objects == ("cube", "bin")


# ---------------------------------------------------------------- the choice


def test_a_user_scene_is_chosen_and_kept(store, tmp_path):
    path = tmp_path / "bench-sim.json"
    (store.folder / "broken.yaml").write_text("title: [")
    worker = _sim_worker(path)
    worker.start()
    try:
        for wrong, why in (("kitchen", "kitchen"), ("broken", "line"), ("../desk", "scene")):
            refused = _cmd(worker, C.SIM_SCENE, scene=wrong)
            assert refused.code is ErrorCode.RANGE and why in refused.message
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="desk"), Ack)
        _wait_until(lambda: worker.snapshot().sim_scene == "desk")
        assert worker.snapshot().sim_scene_revision == scenefile.revision(DESK)
    finally:
        worker.shutdown()
    assert _sim_worker(path).follower.scene_name == "desk"


def test_the_cube_is_used_if_neither_the_new_nor_the_old_scene_can_be(store, tmp_path, monkeypatch):
    path = tmp_path / "bench-sim.json"
    worker = _sim_worker(path)
    worker.start()
    try:
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="desk"), Ack)
        store.trash("desk")

        def full(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr("armlab.worker.sim_settings.save", full)
        assert not isinstance(_cmd(worker, C.SIM_SCENE, scene="pencil"), Ack)
        _wait_until(lambda: worker.snapshot().sim_scene == "cube")
        assert "desk" in worker.snapshot().message
    finally:
        worker.shutdown()


@pytest.mark.parametrize("how", ["trash", "broken"])
def test_a_scene_that_is_gone_when_connecting_can_be_replaced_at_once(store, tmp_path, how):
    worker = _sim_worker(tmp_path / "bench-sim.json")
    worker.start()
    try:
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="desk"), Ack)
        if how == "trash":
            store.trash("desk")
        else:
            (store.folder / "desk.yaml").write_text("title: [")
        _cmd(worker, C.CONNECT)
        _wait_until(lambda: "desk" in (worker.snapshot().message or ""))
        assert worker.snapshot().state is State.DISCONNECTED
        assert "simulation stopped" not in worker.snapshot().message
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="cube"), Ack)
        _wait_until(lambda: not worker.snapshot().message)
    finally:
        worker.shutdown()


def test_choosing_a_scene_keeps_a_warning_about_something_else(store, tmp_path):
    worker = _sim_worker(tmp_path / "bench-sim.json")
    worker._warning = "Could not close dataset"
    worker.start()
    try:
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="desk"), Ack)
        _wait_until(lambda: worker.snapshot().sim_scene == "desk")
        assert worker.snapshot().message == "Could not close dataset"
    finally:
        worker.shutdown()


@pytest.mark.parametrize("how", ["trash", "broken"])
def test_a_deleted_scene_falls_back_and_says_so(store, tmp_path, how):
    path = tmp_path / "bench-sim.json"
    settings.save(path, scene="desk")
    if how == "trash":
        store.trash("desk")
    else:
        (store.folder / "desk.yaml").write_text("title: [")
    worker = _sim_worker(path)
    worker.start()
    try:
        _wait_until(lambda: worker.snapshot().sim_scene == "cube")
        assert "desk" in worker.snapshot().message
        assert isinstance(_cmd(worker, C.CONNECT), Ack)
        assert isinstance(_cmd(worker, C.SIM_GRIPPER, turn=90), Ack)
    finally:
        worker.shutdown()
    # It is still the choice: the scene may come back.
    assert json.loads(path.read_text()) == {"gripper_turn": 90, "scene": "desk"}


def test_the_command_line_takes_a_user_scene(store, source, fake_backends, monkeypatch):  # noqa: F811
    from armlab.agent import __main__ as agent

    monkeypatch.setattr(agent, "serve_runtime", lambda runtime, **kwargs: runtime.shutdown() or 0)
    file = paths.sim_settings_file(paths.resolve_device(str(source)))
    serve = ["serve", "--device", str(source), "--log-dir", "", "--no-open", "--sim", "--scene"]
    assert main([*serve, "desk"]) == 0
    assert json.loads(file.read_text())["scene"] == "desk"
    with pytest.raises(SystemExit) as stopped:
        main([*serve, "kitchen"])
    assert "kitchen" in str(stopped.value.code) or stopped.value.code == 2


# ---------------------------------------------------------------- recording


def test_the_dataset_keeps_the_scene_file(store, make_rig):  # noqa: F811
    rig = make_rig(connect=False)
    rig.cmd(C.SIM_SCENE, scene="desk")
    rig.cmd(C.CONNECT)
    _record_one(rig)
    kept = rig.side()["sim"]
    assert kept["scene"] == "desk" and scenefile.validate(kept["file"]) == DESK
    assert rig.worker.datasets()[0]["sim_scene"] == "desk"


def test_a_scene_that_fails_its_check_is_not_recorded(store, make_rig):  # noqa: F811
    rig = make_rig(connect=False)
    rig.cmd(C.SIM_SCENE, scene="desk")
    rig.cmd(C.CONNECT)
    revision = rig.snap().sim_scene_revision
    warning = {"code": "speed", "object": None, "message": "Too slow.", "blocking": False}
    far = {"code": "reach", "object": "block", "message": "Too far.", "blocking": True}
    store.keep_check(revision, {"ok": False, "problems": [warning, far]})
    refused = rig.start(episodes=1)
    assert refused.message == "This scene does not pass its check. Too far."
    assert rig.snap().state is State.IDLE and not rig.worker.datasets()
    # Another version in the file does not matter: this one is simulated.
    store.keep_check(store.save("desk", OTHER, revision), {"ok": True, "problems": []})
    assert "does not pass" in rig.start(episodes=1).message
    store.keep_check(revision, {"ok": True, "problems": [warning]})
    _record_one(rig)


def test_a_built_in_scene_needs_no_file(make_rig):  # noqa: F811
    rig = make_rig()
    _record_one(rig)
    assert "file" not in rig.side()["sim"]


def test_saving_a_scene_does_not_touch_a_running_recording(store, make_rig):  # noqa: F811
    rig = make_rig(connect=False)
    rig.cmd(C.SIM_SCENE, scene="desk")
    rig.cmd(C.CONNECT)
    rig.start(episodes=1)
    rig.phase("ready")
    before = rig.snap().sim_scene_revision
    store.save("desk", OTHER, before)
    rig.next()
    rig.closed()
    assert rig.snap().sim_scene_revision == before
    assert scenefile.validate(rig.side()["sim"]["file"]) == DESK
    store.trash("desk")
    assert rig.snap().state is State.IDLE


def test_messages_name_the_object_of_the_scene(store, make_rig, tmp_path):  # noqa: F811
    blocked = tmp_path / "blocked"
    blocked.touch()
    rig = make_rig("--blocked-file", str(blocked), connect=False)
    rig.cmd(C.SIM_SCENE, scene="desk")
    rig.cmd(C.CONNECT)
    rig.start(episodes=1)
    rig.phase("ready")
    rig.next()
    rig.until(lambda s: s.message and "block could not be placed" in s.message)


# ---------------------------------------------------------------- the panel


@pytest.fixture
def client(store):
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, tab
    from tests.test_web_app import FakeWorker

    sessions = PanelSessions()
    with TestClient(create_app(FakeWorker(), sessions=sessions), base_url=ORIGIN) as client:
        client.headers.update(tab(client, issue(client, sessions)))
        yield client


def test_the_panel_gets_the_list_and_the_drawing(client, store):
    (store.folder / "broken.yaml").write_text("title: [")
    rows = {row["name"]: row for row in client.get("/api/scenes").json()["scenes"]}
    assert list(rows) == ["cube", "pencil", "broken", "desk"]
    assert rows["desk"]["title"] == "Tidy desk" and rows["desk"]["task"] == DESK.task.text
    assert rows["broken"]["problem"] and rows["broken"]["revision"] is None
    assert client.get("/api/scene3d/desk").json() == describe("desk", DESK)
    assert client.get("/api/scene3d/kitchen").status_code == 404
    broken = client.get("/api/scene3d/broken")
    assert broken.status_code == 422 and "line" in broken.json()["error"]


def test_scenes_are_drawn_in_setup_too(store):
    from armlab.agent.runtime import AgentRuntime
    from armlab.setupmode import Wizard
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, tab

    sessions = PanelSessions()
    app = create_app(AgentRuntime(wizard=Wizard(mock=True)), sessions=sessions)
    with TestClient(app, base_url=ORIGIN) as client:
        client.headers.update(tab(client, issue(client, sessions)))
        assert client.get("/api/scene3d/desk").json() == describe("desk", DESK)
        assert client.get("/api/scene3d/kitchen").status_code == 404


def test_the_list_needs_a_session(client):
    assert TestClient(client.app).get("/api/scenes").status_code in (401, 403)


def test_the_running_version_is_drawn_and_not_the_edited_one(store):
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from tests.test_panel_sessions import ORIGIN, issue, tab
    from tests.test_sim_views import _sim_device
    from tests.test_web_app import FakeWorker

    worker = FakeWorker()
    worker.follower = SimArm(_sim_device().robot, cameras={})
    worker.follower.set_scene("desk")
    store.save("desk", CROWD, worker.follower.scene_revision)
    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        client.headers.update(tab(client, issue(client, sessions)))
        assert client.get("/api/scene3d/desk").json() == describe("desk", DESK)


@pytest.mark.parametrize("file", sorted(FILES.glob("*.yaml")), ids=lambda file: file.stem)
def test_the_drawing_matches_the_simulated_model(file):
    told_of = scenefile.parse(file.read_text(encoding="utf-8"))
    told = describe("any", told_of)
    assert {body["id"] for body in told["bodies"]} == _items(told_of)
    json.dumps(told, allow_nan=False)
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scenebuild.build_user_scene_xml(told_of))
    kinds = {
        "box": mujoco.mjtGeom.mjGEOM_BOX,
        "cylinder": mujoco.mjtGeom.mjGEOM_CYLINDER,
        "sphere": mujoco.mjtGeom.mjGEOM_SPHERE,
        "mesh": mujoco.mjtGeom.mjGEOM_MESH,
    }
    for part in [*told["statics"], *told["bodies"]]:
        body = 0 if part["id"] == "table" else model.body(part["id"]).id
        if part in told["statics"] and body:
            assert model.body_pos[body] == pytest.approx(part["pos"])
            assert model.body_quat[body] == pytest.approx(part["quat"], abs=1e-4)
        drawn = [
            g
            for g in range(model.ngeom)
            if model.geom_bodyid[g] == body and model.geom_group[g] != 3
        ]
        assert len(drawn) == len(part["geoms"])
        for g, geom in zip(drawn, part["geoms"], strict=True):
            assert model.geom_type[g] == kinds[geom["shape"]]
            size = model.geom_size[g]
            if geom["shape"] == "box":
                assert 2 * size == pytest.approx(geom["size"], abs=2e-6)
            elif geom["shape"] == "cylinder":
                assert [2 * size[0], 2 * size[1]] == pytest.approx(
                    [geom["width"], geom["height"]], abs=2e-6
                )
            elif geom["shape"] == "sphere":
                assert 2 * size[0] == pytest.approx(geom["width"])
            if geom["shape"] != "mesh":
                assert model.geom_pos[g] == pytest.approx(geom["pos"], abs=1e-6)
                assert model.geom_quat[g] == pytest.approx(geom["quat"], abs=1e-4)


def test_a_scene_folder_can_be_read_only_missing_or_a_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "none"))
    assert [row.name for row in SceneStore().list()] == ["cube", "pencil"]
    (tmp_path / "none").mkdir()
    shutil.copy(FILES / "tidy-desk.yaml", tmp_path / "none" / "scenes")
    assert [row.name for row in SceneStore().list()] == ["cube", "pencil"]


def test_a_connected_simulation_gets_the_saved_version_of_a_scene(store, tmp_path):
    """What the editor does with Try it: the same scene again, and then another one."""
    pytest.importorskip("mujoco")
    from armlab.agent.runtime import AgentRuntime
    from armlab.config import SafetyConfig
    from armlab.hw.mock import MockArm
    from armlab.worker import Worker
    from tests.test_sim_views import _sim_device

    device = _sim_device()
    arm, _ = _sim_arm_with_cameras()
    leader = MockArm("leader", device.teleop)
    path = tmp_path / "bench-sim.json"
    worker = Worker(device, SafetyConfig(), arm, leader, arm.camera[1], sim_settings_path=path)
    runtime = AgentRuntime(worker)
    worker.start()
    runtime.start()

    def change(scene, objects):
        runtime.switch_target("sim", None, scene)
        _wait_until(lambda: runtime.snapshot().switch.step in ("done", "failed"), 60)
        assert runtime.snapshot().switch.step == "done", runtime.snapshot().switch.message
        _wait_until(lambda: set(arm.live_pose()["objects"]) == objects, 10)

    try:
        change("desk", _items(DESK))
        before = arm.scene_revision
        saved = store.save("desk", CROWD, before)
        change("desk", _items(CROWD))
        assert arm.scene_revision == saved != before
        change("cube", {"cube"})
        assert runtime.snapshot().state is State.IDLE
    finally:
        runtime.shutdown()
        worker.shutdown()  # made here, so the runtime leaves it alone

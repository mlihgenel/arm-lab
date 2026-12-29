"""The simulated table has a cube and a bin, or a pencil and a holder: chosen before connecting."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from armlab import oscompat, paths
from armlab.cli import daemon, main
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, CommandType, ErrorCode, State
from armlab.recording import append_problem
from armlab.sim import scene
from tests import panel_page
from tests.test_sim_gripper_turn import _sim_worker
from tests.test_sim_recording import (  # noqa: F401 - fixtures
    SIM,
    _dataset,
    _record_one,
    make_rig,
    short_episodes,
)
from tests.test_sim_selection import fake_backends, source  # noqa: F401 - fixtures
from tests.test_sim_server import _wait_until
from tests.test_sim_success import NOT_KEPT
from tests.test_web_static import _run_panel_script

C = CommandType


def _cmd(worker, kind, **args):
    from armlab.protocol import Command

    return worker.submit(Command(type=kind, args=args)).result(5)


# --- the choice --------------------------------------------------------------------------------


def test_the_scene_is_chosen_while_disconnected_and_kept(tmp_path):
    path = tmp_path / "bench-sim.json"
    worker = _sim_worker(path)
    worker.start()
    try:
        _wait_until(lambda: worker.snapshot().sim_scene == "cube")
        for wrong in ("table", "", 1, None, ["cube"]):
            assert _cmd(worker, C.SIM_SCENE, scene=wrong).code is ErrorCode.RANGE
        assert not path.exists()
        assert isinstance(_cmd(worker, C.SIM_SCENE, scene="pencil"), Ack)
        _wait_until(lambda: worker.snapshot().sim_scene == "pencil")
        assert isinstance(_cmd(worker, C.CONNECT), Ack)
        assert _cmd(worker, C.SIM_SCENE, scene="cube").code is ErrorCode.BUSY
        assert isinstance(_cmd(worker, C.SIM_GRIPPER, turn=90), Ack)  # in the same file
    finally:
        worker.shutdown()
    again = _sim_worker(path).follower
    assert (again.scene_name, again.gripper_turn) == ("pencil", 90)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('{"gripper_turn": 270}', ("cube", 270)),  # written before there was a choice
        ('{"scene": "table", "gripper_turn": 90}', ("cube", 90)),
        ('{"scene": ["cube"], "gripper_turn": 90}', ("cube", 90)),
        ('{"scene": "pencil", "gripper_turn": 45}', ("pencil", 0)),
        ('{"scene": "pencil"}', ("pencil", 0)),
        ("[]", ("cube", 0)),
        ("[", ("cube", 0)),
    ],
)
def test_one_damaged_setting_does_not_lose_the_other(tmp_path, text, found):
    path = tmp_path / "bench-sim.json"
    path.write_text(text, encoding="utf-8")
    arm = _sim_worker(path).follower
    assert (arm.scene_name, arm.gripper_turn) == found


def test_a_choice_that_cannot_be_saved_is_refused(tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")
    worker = _sim_worker(tmp_path / "file" / "bench-sim.json")
    worker.start()
    try:
        assert _cmd(worker, C.SIM_SCENE, scene="pencil").code is ErrorCode.INTERNAL
        assert worker.follower.scene_name == "cube"
    finally:
        worker.shutdown()


def test_a_real_arm_has_no_scene():
    from tests.test_worker import Rig

    rig = Rig()
    try:
        assert rig.cmd(C.SIM_SCENE, scene="pencil").code is ErrorCode.UNSUPPORTED
        assert rig.worker.snapshot().sim_scene is None
    finally:
        rig.close()


def test_the_process_gets_the_scene(monkeypatch):
    from tests.test_sim_views import _sim_device

    started = []

    def popen(cmd, **kwargs):
        started.append(cmd)
        raise OSError("not started")

    monkeypatch.setattr("armlab.hw.sim.subprocess.Popen", popen)
    device = _sim_device()
    arm = SimArm(device.robot, cameras=device.cameras)
    arm.set_scene("pencil")
    with pytest.raises(ConnectionError):
        arm.connect()
    assert started[0][started[0].index("--scene") + 1] == "pencil"
    with pytest.raises(ValueError, match="scene"):
        arm.set_scene("table")


def test_mujoco_reconnects_a_saved_snapshot_after_its_file_is_deleted(tmp_path, monkeypatch):
    pytest.importorskip("mujoco")
    from armlab.sim import scenefile
    from armlab.sim.scenestore import SceneStore
    from tests.test_sim_server import _sim_arm_with_cameras

    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    store = SceneStore()
    store.copy("cube", "custom")
    arm, _ = _sim_arm_with_cameras()
    arm.set_scene("custom")
    arm.connect()
    try:
        old, info = arm.scene_file, arm.scene_info()
        assert old is not None
    finally:
        arm.disconnect(torque_off=True)
    store.file("custom").unlink()
    arm.set_scene("custom", old, trying=False)
    arm.connect()
    try:
        assert arm.scene_revision == scenefile.revision(old) and not arm.scene_trying
        assert arm.scene_info()["scene_id"] == info["scene_id"]
        assert not store.file("custom").exists()
    finally:
        arm.disconnect(torque_off=True)


def test_mujoco_runs_the_chosen_scene():
    pytest.importorskip("mujoco")
    from tests.test_sim_server import _sim_arm_with_cameras

    arm, _ = _sim_arm_with_cameras()
    arm.set_scene("pencil")
    arm.connect()
    try:
        info = arm.scene_info()
        assert (info["scene"], info["scene_id"]) == (
            "pencil",
            scene.compute_scene_id(scene="pencil"),
        )
        with pytest.raises(RuntimeError, match="connected"):
            arm.set_scene("cube")
        arm.reset_scene(3)
        _wait_until(lambda: arm.scene_ready and arm.scene_resets == 1)
    finally:
        arm.disconnect(torque_off=True)


# --- the command line --------------------------------------------------------------------------


def test_serve_keeps_the_scene_of_the_command_line(source, fake_backends, monkeypatch):  # noqa: F811
    from armlab.agent import __main__ as agent

    monkeypatch.setattr(agent, "serve_runtime", lambda runtime, **kwargs: runtime.shutdown() or 0)
    file = paths.sim_settings_file(paths.resolve_device(str(source)))
    file.write_text('{"gripper_turn": 90}', encoding="utf-8")
    serve = ["serve", "--device", str(source), "--log-dir", "", "--no-open"]
    assert main([*serve, "--sim", "--scene", "pencil"]) == 0
    assert json.loads(file.read_text()) == {"gripper_turn": 90, "scene": "pencil"}
    assert main([*serve, "--sim"]) == 0
    assert json.loads(file.read_text())["scene"] == "pencil"
    for wrong in (["--scene", "pencil"], ["--sim", "--scene", "table"]):
        with pytest.raises(SystemExit) as stopped:
            main([*serve, *wrong])
        assert stopped.value.code


def test_start_passes_the_scene_on(source, monkeypatch, capsys):  # noqa: F811
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: True)
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    commands = []
    monkeypatch.setattr(
        oscompat,
        "detached_popen",
        lambda cmd, **kw: commands.append(cmd) or SimpleNamespace(pid=1, poll=lambda: None),
    )
    monkeypatch.setattr(oscompat, "process_identity", lambda *a: "birth")
    start = ["start", "--device", str(source), "--port", "8123"]
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: None)
    assert main([*start, "--scene", "pencil"]) == 2 and "--sim" in capsys.readouterr().err
    assert main([*start, "--sim", "--scene", "table"]) == 2 and "table" in capsys.readouterr().err
    assert commands == []
    replies = iter([None, {"type": "status", "sim": True}])
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: next(replies))
    assert main([*start, "--sim", "--scene", "pencil"]) == 0
    assert commands[0][commands[0].index("--scene") + 1] == "pencil"


def test_start_does_not_ignore_the_scene_when_the_agent_runs(source, monkeypatch, capsys):  # noqa: F811
    record = {"pid": 1, "port": 8123, "device_path": str(source), "sim": True, "verified": True}
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    snap = {"type": "status", "sim": True, "sim_scene": "cube"}
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: snap)
    start = ["start", "--device", str(source), "--sim", "--scene"]
    assert main([*start, "cube"]) == 0
    capsys.readouterr()
    assert main([*start, "pencil"]) == 1
    said = capsys.readouterr().err
    assert "cube" in said and "Operate page" in said


def test_a_wrong_scene_does_not_stop_the_running_agent(source, monkeypatch):  # noqa: F811
    record = {"pid": 1, "port": 8123, "device_path": str(source), "sim": True}
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "stop", lambda args: pytest.fail("stopped"))
    assert main(["restart", "--scene", "table"]) == 2


# --- recording ---------------------------------------------------------------------------------


def test_a_dataset_keeps_its_scene_and_another_one_does_not_continue_it(make_rig):  # noqa: F811
    rig = make_rig(connect=False)
    rig.cmd(C.SIM_SCENE, scene="pencil")
    rig.cmd(C.CONNECT)
    _record_one(rig)
    assert rig.side()["sim"]["scene"] == "pencil"
    assert rig.worker.datasets()[0]["sim_scene"] == "pencil"
    rig.cmd(C.DISCONNECT)
    rig.until(lambda s: s.state is State.DISCONNECTED)
    rig.cmd(C.SIM_SCENE, scene="cube")
    rig.cmd(C.CONNECT)
    refused = rig.start(append=True)
    assert refused.code is ErrorCode.RANGE
    assert "in the pencil scene" in refused.message
    assert "choose pencil on the Operate page" in refused.message


@pytest.mark.parametrize(
    ("recorded", "now", "text"),
    [
        ({**SIM}, {**SIM, "scene": "cube"}, None),  # recorded before the scenes had names
        ({**SIM}, {**SIM, "scene": "pencil", "scene_id": "s2"}, "in the cube scene"),
        ({**SIM, "scene": "pencil"}, {**SIM, "scene": "cube", "scene_id": "s2"}, "in the pencil"),
        ({**SIM, "scene": "cube"}, {**SIM, "scene": "cube", "scene_id": "s2"}, "scene changed"),
    ],
)
def test_the_reason_names_the_scene(tmp_path, recorded, now, text):
    path = _dataset(tmp_path, source="sim", sim=recorded)
    problem = append_problem(path, 30, {"follower": "sha"}, source="sim", sim=now)
    assert problem is None if text is None else text in problem


@pytest.mark.parametrize(
    ("side", "name"),
    [
        ({"source": "real"}, None),
        ({}, None),
        ({"source": "sim", "sim": SIM}, "cube"),
        ({"source": "sim", "sim": "?"}, "cube"),
        ({"source": "sim", "sim": {**SIM, "scene": "pencil"}}, "pencil"),
        ({"source": "sim", "sim": {**SIM, "scene": 3}}, "cube"),
        ({"source": "mixed", "merged": ["real", "pencil"]}, "pencil"),
        ({"source": "sim", "merged": ["cube", "pencil"]}, None),
        ({"source": "sim", "merged": [None, "cube"]}, "cube"),
    ],
)
def test_the_list_tells_the_scene_of_a_dataset(tmp_path, side, name):
    from armlab.recording import list_datasets

    if "merged" in side:
        parts = [
            {"digest": str(i), "source": "real"}
            if s == "real"
            else {"digest": str(i), "source": "sim", "sim": {"scene": s} if s else {}}
            for i, s in enumerate(side["merged"])
        ]
        side = {**side, "merged": {"sources": parts}}
    path = _dataset(tmp_path, **side)
    (row,) = list_datasets(str(path.parent), [])
    assert row["sim_scene"] == name


@pytest.mark.parametrize("name", scene.SCENES)
def test_messages_name_the_objects_of_the_scene(make_rig, tmp_path, name):  # noqa: F811
    thing, container = {"cube": ("cube", "bin"), "pencil": ("pencil", "holder")}[name]
    blocked = tmp_path / "blocked"
    blocked.touch()
    absent = str(tmp_path / "no")
    rig = make_rig("--success-file", absent, "--blocked-file", str(blocked), connect=False)
    rig.cmd(C.SIM_SCENE, scene=name)
    rig.cmd(C.CONNECT)
    args = {"dataset": "demo", "task": "t", "episodes": 1, "episode_s": 0.3, "countdown_s": 0}
    assert isinstance(rig.cmd(C.RECORD_START, **args, only_successes=True), Ack)
    rig.phase("ready")
    rig.next()
    rig.until(lambda s: f"The {thing} could not be placed." in (s.message or ""))
    blocked.unlink()
    rig.phase("ready")
    rig.next()
    kept = f"The {thing} was not in the {container}, so this episode was not kept."
    rig.until(lambda s: kept in (s.message or ""))


# --- replay ------------------------------------------------------------------------------------


@pytest.fixture
def sim(tmp_path):
    from tests.test_replay import SimRig

    rigs = []

    def make(name):
        rig = SimRig(tmp_path / "datasets")
        rigs.append(rig)
        rig.worker.set_clients(1)
        rig.cmd(C.SIM_SCENE, scene=name)
        return rig

    yield make
    for rig in rigs:
        rig.worker.shutdown()


@pytest.mark.parametrize(
    ("here", "recorded", "other"),
    [("pencil", "cube", True), ("pencil", None, True), ("cube", "pencil", True)]
    + [("cube", None, False), ("pencil", "pencil", False)],
)
def test_an_episode_of_another_scene_says_so_before_connecting(sim, here, recorded, other):
    from tests.test_replay import load_sim

    rig = sim(here)
    load_sim(rig, scene=recorded, scene_id="other" if other else "fake_scene_v1")
    status = rig.snap().replay
    assert status.scene == (recorded or "cube")
    assert status.notes == (["scene"] if other else [])


def test_only_the_arm_moves_in_another_scene(sim):
    from tests.test_replay import load_sim, play_sim

    rig = sim("pencil")
    rig.cmd(C.CONNECT)
    status = play_sim(rig, load_sim(rig, scene="cube", scene_id="other"))
    assert (status.ended, status.notes, status.scene) == ("time", ["scene"], "cube")
    assert rig.arm.scene_resets == 0, "a cube's place means nothing for a pencil"


def test_a_pencil_that_cannot_be_placed_is_called_a_pencil(sim, monkeypatch):
    from armlab import replay
    from tests.test_replay import load_sim, play_sim

    monkeypatch.setattr(replay, "SCENE_WAIT_S", 0.3)
    rig = sim("pencil")
    rig.arm._command += ["--reset-delay", "30"]
    rig.cmd(C.CONNECT)
    status = play_sim(rig, load_sim(rig))
    assert status.ended == "problem" and "pencil" in status.message


# --- the panel ---------------------------------------------------------------------------------

HTML = panel_page.html()


def test_the_choice_is_beside_the_scene_and_closed_while_connected():
    head = HTML[HTML.index('class="simback scene"') :]
    part = head[: head.index("</div>\n      <div")]
    assert 'x-show="isSimMode()"' in head.split(">")[0]
    assert "chooseScene(name)" in part and "sceneWhy()" in part and "aria-pressed" in part
    _run_panel_script("""
      const sent = [];
      view.cmd = (type, args) => sent.push([type, args.scene]);
      view.operator = true; view.statusReady = true;
      const at = (state, more = {}) => { view.status = { ...view.status, state, sim: true,
        sim_scene: "cube", ...more }; };
      at("DISCONNECTED");
      assert.equal(view.sceneWhy(), "");
      view.chooseScene("cube"); view.chooseScene("pencil");
      for (const state of ["IDLE", "TELEOP", "RECORDING", "ERROR", "ESTOP", "CONNECTING"]) {
        at(state); assert.equal(view.sceneWhy(), T.sim.sceneConnected);
        view.chooseScene("pencil");
      }
      at("DISCONNECTED"); view.operator = false;
      assert.equal(view.sceneWhy(), T.viewOnlyWhy); view.chooseScene("pencil");
      assert.deepEqual(sent, [["sim_scene", "pencil"]]);
      assert.deepEqual(Object.keys(T.sim.scenes), ["cube", "pencil"]);
    """)


def test_texts_name_the_objects_of_the_scene():
    for name in ("sceneNote", "onlySuccessesHint"):
        assert f"inScene(T.{'sim.' if name == 'sceneNote' else ''}{name})" in HTML
    assert 'x-text="lastEpisodeText()"' in HTML
    _run_panel_script("""
      const at = (sim_scene, more = {}) => { view.statusReady = true;
        view.status = { ...view.status, state: "RECORDING", sim: true, sim_scene, ...more }; };
      const job = { phase: "recording", cube_in_bin: true, last_episode:
        { index: 0, frames: 30, dup_frames: 0, timing_ok: true, success: false } };
      at("pencil", { job });
      assert.equal(view.cubeText(), "Pencil in the holder");
      assert.ok(view.lastEpisodeText().endsWith("pencil not in the holder"));
      assert.match(view.inScene(T.onlySuccessesHint), /without the pencil in the holder/);
      assert.match(view.inScene(T.sim.sceneNote), /puts the pencil in a new place/);
      for (const scene of ["cube", undefined, null]) { at(scene, { job });
        assert.equal(view.cubeText(), "Cube in the bin"); }

      const row = (more) => { view.datasets = [{ name: "d", dataset_id: "id", source: "sim",
        episodes: 4, frames: 30, fps: 30, cameras: ["front"], recording_status: "complete",
        successes: { known: 4, in_bin: 3 }, ...more }]; return view.datasetRows()[0]; };
      const fact = (more, label) =>
        view.datasetDetails(row(more)).find((f) => f.label === label)?.value;
      assert.match(fact({ sim_scene: "pencil" }, T.simResult), /with the pencil in the holder$/);
      assert.match(fact({ sim_scene: null }, T.simResult), /with the object in the container$/);
      assert.match(fact({}, T.simResult), /with the cube in the bin$/);
      assert.match(fact({ sim_scene: "pencil" }, T.recordedWith), /pencil/i);
      assert.equal(fact({}, T.recordedWith), T.simArm);
      assert.match(view.replayNote(row({ sim_scene: "pencil" })), /with the pencil where it was/);
    """)


def test_a_replay_in_another_scene_says_what_to_do():
    _run_panel_script("""
      const at = (replay, sim_scene = "cube") => { view.statusReady = true;
        view.status = { ...view.status, state: "IDLE", sim: true, sim_scene,
          replay: { id: "r", notes: ["scene"], ...replay } }; return view.replayNotes()[0]; };
      const other = at({ scene: "pencil" });
      assert.match(other, /pencil scene/i); assert.match(other, /disconnect/i);
      assert.ok(other.includes(T.sim.scene) && other.includes(T.sim.scenes.pencil));
      assert.equal(at({ scene: "cube" }), T.replay.notes.scene);
      assert.equal(at({}), T.replay.notes.scene);
      assert.match(at({ scene: "pencil" }, "pencil"), /so the pencil may move differently/);
      view.status.state = "REPLAY"; view.status.sim_scene = "pencil";
      view.status.job = { phase: "placing" };
      assert.equal(view.replayStep().label, "Placing the pencil…");
    """)


def test_an_episode_without_the_pencil_in_the_holder_is_announced():
    note = NOT_KEPT.replace("cube", "pencil").replace("bin", "holder")
    _run_panel_script(f"""
      const said = [];
      view.addNote = () => {{}};
      view.announce = (text) => said.push(text);
      view.observeDiscardEvent({{ message: "{note}", job: {{ phase: "ready", dataset: "d" }} }});
      assert.deepEqual(said, ["{note}"]);
    """)

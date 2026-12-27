"""The cube of the simulated scene gets a new place without reconnecting the arm."""

from __future__ import annotations

import logging
import math
import sys
import time

import pytest
from fastapi.testclient import TestClient

from armlab import training
from armlab.agent.runtime import AgentRuntime
from armlab.config import SafetyConfig
from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE, MockArm
from armlab.hw.sim import SimArm, SimLost
from armlab.jobs import Store
from armlab.jobs.manager import JobManager
from armlab.policy import RunnableModel
from armlab.protocol import Ack, Command, CommandType, ErrorCode, State
from armlab.sim import scene, units
from armlab.sim.scene import EXAM_FROM
from armlab.web import app as webapp
from armlab.worker import Worker
from tests.test_sim_server import _sim_arm_with_cameras, _wait_until
from tests.test_sim_views import _mock_device, _sim_device
from tests.test_web_look import page
from tests.test_web_static import _run_panel_script
from tests.test_worker_policy import ScriptedModel

LAST_SEED = 2**31 - 1
# The open gripper just above the table, where cubes are placed.
LOW_POSE = {
    "shoulder_pan": 0.0,
    "shoulder_lift": 0.0,
    "elbow_flex": 30.0,
    "wrist_flex": 60.0,
    "wrist_roll": 0.0,
    "gripper": 50.0,
}


# --- with the fake process ------------------------------------------------------------------


def _fake_arm(*extra: str) -> SimArm:
    device = _sim_device()
    command = [sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480", *extra]
    return SimArm(device.robot, command=command, cameras=device.cameras)


def _send(worker: Worker, kind: CommandType, **args):
    return worker.submit(Command(type=kind, args=args)).result(5)


@pytest.fixture
def sim_worker():
    device = _sim_device()
    follower = _fake_arm()
    worker = Worker(
        device, SafetyConfig(), follower, MockArm("leader", device.teleop), follower.camera[1]
    )
    worker.start()
    try:
        yield worker
    finally:
        worker.shutdown()


def test_reset_only_when_connected_and_not_stopped(sim_worker):
    assert _send(sim_worker, CommandType.SIM_RESET).code is ErrorCode.BUSY
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    assert isinstance(_send(sim_worker, CommandType.SIM_RESET), Ack)
    _wait_until(lambda: sim_worker.follower.scene_resets == 1)
    assert sim_worker.snapshot().state is State.IDLE

    assert isinstance(sim_worker.request_estop("stop-now").result(5), Ack)
    assert sim_worker.snapshot().state is State.ESTOP
    assert _send(sim_worker, CommandType.SIM_RESET).code is ErrorCode.BUSY
    time.sleep(0.1)
    assert sim_worker.follower.scene_resets == 1


def test_a_given_seed_is_used(sim_worker):
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    assert sim_worker.snapshot().sim_seed is None, "nobody asked for a place yet"
    assert isinstance(_send(sim_worker, CommandType.SIM_RESET, seed=41), Ack)
    _wait_until(lambda: sim_worker.snapshot().sim_seed == 41)
    assert sim_worker.follower.scene_seed == 41 and sim_worker.follower.scene_ready


def test_the_place_is_no_longer_known_once_the_arm_moved(sim_worker):
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    assert isinstance(_send(sim_worker, CommandType.SIM_RESET, seed=41), Ack)
    _wait_until(lambda: sim_worker.snapshot().sim_seed == 41)
    assert isinstance(_send(sim_worker, CommandType.TELEOP_START), Ack)
    _wait_until(lambda: sim_worker.snapshot().state is State.TELEOP)
    sim_worker.request_stop("s").result(5)
    _wait_until(lambda: sim_worker.snapshot().state is State.IDLE)
    assert sim_worker.snapshot().sim_seed is None, "the arm may have pushed the cube away"


def test_a_model_starts_only_when_the_cube_is_in_its_place(sim_worker):
    model = RunnableModel(
        id="0" * 12, name="m", fps=30.0, start=dict(REST_POSE), calibration=None,
        client=ScriptedModel(),
    )  # fmt: skip
    sim_worker.set_clients(1)
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    sim_worker.set_model(model)
    _wait_until(lambda: sim_worker.snapshot().policy.model == model.id)
    assert isinstance(_send(sim_worker, CommandType.POLICY_HOME, model=model.id), Ack)
    _wait_until(lambda: sim_worker.snapshot().policy.at_start, timeout=8.0)
    _wait_until(lambda: sim_worker.snapshot().state is State.IDLE, timeout=8.0)
    args = dict(model=model.id, seconds=1, look_every_s=1, trial="0123456789ab/3", seed=41)
    assert _send(sim_worker, CommandType.POLICY_START, **args).code is ErrorCode.BUSY
    assert isinstance(_send(sim_worker, CommandType.SIM_RESET, seed=41), Ack)
    _wait_until(lambda: sim_worker.snapshot().sim_seed == 41)
    for wrong in (40, "41"):
        refused = _send(sim_worker, CommandType.POLICY_START, **{**args, "seed": wrong})
        assert refused.code is ErrorCode.BUSY
    assert isinstance(_send(sim_worker, CommandType.POLICY_START, **args), Ack)
    _wait_until(lambda: sim_worker.snapshot().policy.attempt is not None, timeout=8.0)
    policy = sim_worker.snapshot().policy
    assert (policy.attempt_seed, policy.attempt_trial) == (41, "0123456789ab/3")
    assert sim_worker.snapshot().sim_seed is None


@pytest.mark.parametrize("wrong", [-1, LAST_SEED + 1, "7", 1.5, True, None])
def test_a_bad_seed_is_refused(sim_worker, wrong):
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    assert _send(sim_worker, CommandType.SIM_RESET, seed=wrong).code is ErrorCode.RANGE
    time.sleep(0.05)
    assert sim_worker.follower.scene_resets == 0
    assert sim_worker.snapshot().state is State.IDLE


def test_the_status_names_the_scene_while_it_runs(sim_worker):
    assert sim_worker.snapshot().sim_scene_id is None
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    scene_id = sim_worker.follower.scene_info()["scene_id"]
    _wait_until(lambda: sim_worker.snapshot().sim_scene_id == scene_id)
    assert isinstance(_send(sim_worker, CommandType.DISCONNECT), Ack)
    assert sim_worker.snapshot().sim_scene_id is None


def test_teleop_goes_on_after_a_reset(sim_worker):
    follower = sim_worker.follower
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
    assert isinstance(_send(sim_worker, CommandType.TELEOP_START), Ack)
    _wait_until(lambda: sim_worker.snapshot().job.phase == "follow", timeout=8.0)
    assert isinstance(_send(sim_worker, CommandType.SIM_RESET), Ack)
    _wait_until(lambda: follower.scene_resets == 1)
    seq, before = follower.last_acked_seq, follower.read_positions()
    _wait_until(lambda: follower.last_acked_seq > seq + 20)
    after = follower.read_positions()
    assert max(abs(after[j] - before[j]) for j in JOINTS) > 1.0, "still follows the leader"
    snap = sim_worker.snapshot()
    assert snap.state is State.TELEOP and snap.job.phase == "follow"


def test_a_real_or_mock_arm_refuses_the_reset():
    device = _mock_device()
    worker = Worker(
        device,
        SafetyConfig(),
        MockArm("follower", device.robot),
        MockArm("leader", device.teleop),
    )
    worker.start()
    try:
        assert isinstance(_send(worker, CommandType.CONNECT), Ack)
        refused = _send(worker, CommandType.SIM_RESET)
        assert refused.code is ErrorCode.UNSUPPORTED
        assert refused.message == "Only a simulated scene can be reset."
        assert worker.snapshot().state is State.IDLE
    finally:
        worker.shutdown()


def test_a_lost_process_fails_the_reset_like_any_other_command(sim_worker):
    assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)

    def lost(seed=None):
        raise SimLost("sim process exited (code 3)")

    sim_worker.follower.reset_scene = lost
    assert _send(sim_worker, CommandType.SIM_RESET).code is ErrorCode.INTERNAL
    _wait_until(lambda: sim_worker.snapshot().state is State.ERROR)
    assert "The simulation stopped." in sim_worker.snapshot().message


def test_the_client_reports_seed_and_count():
    arm = _fake_arm("--seed", "77")
    with pytest.raises(SimLost):
        arm.reset_scene()
    arm.connect()
    try:
        assert (arm.scene_seed, arm.scene_resets) == (77, 0)
        assert arm.reset_scene(5) == 5
        _wait_until(lambda: (arm.scene_seed, arm.scene_resets) == (5, 1))
        drawn = {arm.reset_scene() for _ in range(5)}
        assert len(drawn) == 5 and all(0 <= s < EXAM_FROM for s in drawn)
        _wait_until(lambda: arm.scene_resets == 6)
        assert arm.scene_seed in drawn
        for wrong in (-1, LAST_SEED + 1, True, 1.5, "7"):
            with pytest.raises(ValueError):
                arm.reset_scene(wrong)
        arm.disconnect(torque_off=True)
        arm.connect()
        assert (arm.scene_seed, arm.scene_resets) == (77, 0), "a new process, a new count"
    finally:
        arm.disconnect(torque_off=True)


def test_a_state_without_scene_is_an_older_process():
    arm = _fake_arm()
    state = {"type": "state", "seq": 0, "qpos": {j: 0.0 for j in JOINTS}, "frames": {}}
    arm._handle_message(state, b"")
    assert (arm.scene_seed, arm.scene_resets) == (None, 0)
    arm._handle_message({**state, "scene": {"seed": 9, "resets": 2}}, b"")
    assert (arm.scene_seed, arm.scene_resets) == (9, 2)
    for wrong in ([], {"seed": 9}, {"seed": "9", "resets": 1}, {"seed": 9, "resets": -1}):
        with pytest.raises(ValueError, match="scene"):
            arm._handle_message({**state, "scene": wrong}, b"")


# --- with MuJoCo, without a process ---------------------------------------------------------


class Bench:
    """A loaded scene with the arm in a pose; the cube is looked at from outside."""

    def __init__(self, pose=REST_POSE, seed: int = 1000):
        import mujoco

        self.mj = mujoco
        self.model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed))
        self.data = mujoco.MjData(self.model)
        self.probe = mujoco.MjData(self.model)
        for joint, rad in units.positions_to_radians(pose, scene.joint_limits(self.model)).items():
            self.data.qpos[self.model.joint(joint).qposadr[0]] = rad
        scene.hold(self.model, self.data)
        mujoco.mj_forward(self.model, self.data)
        self.cube_q = int(self.model.joint(scene.CUBE_JOINT).qposadr[0])
        self.cube_v = int(self.model.joint(scene.CUBE_JOINT).dofadr[0])

    def reset(self, seed: int) -> int | None:
        return scene.reset_cube(self.model, self.data, self.probe, seed)

    def cube(self) -> list[float]:
        return self.data.qpos[self.cube_q : self.cube_q + 7].tolist()

    def step(self, seconds: float) -> None:
        for _ in range(round(seconds / self.model.opt.timestep)):
            self.mj.mj_step(self.model, self.data)

    def touched(self, qpos=None) -> set[str]:
        """What the cube touches, from a fresh look at ``qpos``."""
        look = self.mj.MjData(self.model)
        look.qpos[:] = self.data.qpos if qpos is None else qpos
        self.mj.mj_forward(self.model, look)
        cube = self.model.geom("cube_geom").id
        out = set()
        for c in look.contact:
            if cube in (c.geom1, c.geom2):
                other = int(c.geom2 if c.geom1 == cube else c.geom1)
                out.add(self.model.geom(other).name or f"geom {other}")
        return out - {"table"}

    def touched_at(self, seed: int) -> set[str]:
        """What the cube would touch in the place that belongs to ``seed``."""
        x, y, yaw = scene.sample_cube_pose(seed)
        qpos = self.data.qpos.copy()
        qpos[self.cube_q : self.cube_q + 7] = [
            *(x, y, 0.0155),
            *(math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)),
        ]
        return self.touched(qpos)


def _bench(*args, **kwargs) -> Bench:
    pytest.importorskip("mujoco")
    return Bench(*args, **kwargs)


def test_the_cube_moves_and_rests_on_the_table():
    bench = _bench()
    start = bench.cube()
    assert bench.reset(7) == 7
    placed = bench.cube()
    x, y, yaw = scene.sample_cube_pose(7)
    assert placed == pytest.approx([x, y, 0.0155, math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)])
    assert math.dist(placed[:2], start[:2]) > 0.005
    bench.step(1.0)
    assert math.dist(bench.cube()[:2], placed[:2]) < 0.002
    assert bench.cube()[2] == pytest.approx(0.015, abs=0.001)

    assert bench.reset(8) == 8
    assert math.dist(bench.cube()[:2], placed[:2]) > 0.005, "another seed, another place"
    assert bench.reset(7) == 7
    assert bench.cube() == placed, "the same seed, the same place"


def test_a_reset_is_the_place_of_a_new_connection():
    bench = _bench()
    bench.reset(7)
    assert bench.cube() == pytest.approx(Bench(seed=7).cube(), abs=2e-6)


def test_only_the_cube_is_written():
    import numpy as np

    bench = _bench(LOW_POSE)
    bench.data.qvel[:] = np.linspace(0.1, 0.5, bench.model.nv)
    data = bench.data
    arm_q = np.ones(bench.model.nq, bool)
    arm_q[bench.cube_q : bench.cube_q + 7] = False
    arm_v = np.ones(bench.model.nv, bool)
    arm_v[bench.cube_v : bench.cube_v + 6] = False
    before = [a.copy() for a in (data.qpos[arm_q], data.qvel[arm_v], data.ctrl)]
    gains = bench.model.actuator_gainprm.copy()
    clock = data.time
    assert bench.reset(3) is not None
    for old, new in zip(before, (data.qpos[arm_q], data.qvel[arm_v], data.ctrl), strict=True):
        assert np.array_equal(old, new)
    assert not data.qvel[~arm_v].any(), "the cube starts at rest"
    assert np.array_equal(gains, bench.model.actuator_gainprm)
    assert data.time == clock and not any(w.number for w in data.warning)


@pytest.mark.parametrize("pose", [REST_POSE, LOW_POSE], ids=["rest", "low"])
def test_the_cube_never_starts_inside_the_arm_or_the_bin(pose):
    bench = _bench(pose)
    skipped = 0
    for seed in range(200):
        used = bench.reset(seed)
        assert used is not None
        assert not bench.touched(), f"seed {seed}"
        # exactly the first free place, and the reported seed is the one of that place
        assert all(bench.touched_at(s) for s in range(seed, used))
        assert bench.cube()[:2] == pytest.approx(scene.sample_cube_pose(used)[:2])
        skipped += used != seed
    assert (skipped > 0) == (pose is LOW_POSE), "the low arm must be in the way of some places"


def test_seeds_wrap_and_a_full_table_leaves_the_cube(monkeypatch, caplog):
    bench = _bench(LOW_POSE)
    blocked = next(s for s in range(200) if bench.touched_at(s))
    under_arm, free = scene.sample_cube_pose(blocked), (0.14, -0.12, 0.0)
    monkeypatch.setattr(
        scene, "sample_cube_pose", lambda seed: under_arm if seed == LAST_SEED else free
    )
    assert bench.reset(LAST_SEED) == 0

    before = bench.cube()
    tried = []
    monkeypatch.setattr(scene, "sample_cube_pose", lambda seed: tried.append(seed) or under_arm)
    with caplog.at_level(logging.WARNING):
        assert bench.reset(10) is None
    assert tried == list(range(10, 60))
    assert bench.cube() == before
    assert "no free place" in caplog.text


def test_a_held_cube_goes_back_to_the_table():
    import numpy as np

    bench = _bench({**LOW_POSE, "shoulder_lift": -40.0})
    data, model = bench.data, bench.model
    hand, quat = data.body("gripper"), np.zeros(4)
    bench.mj.mju_mat2Quat(quat, hand.xmat)
    between = hand.xpos + hand.xmat.reshape(3, 3) @ [0.008, 0.0, -0.09]  # the two jaws
    data.qpos[bench.cube_q : bench.cube_q + 7] = [*between, *quat]
    cube = model.body("cube").id
    data.xfrc_applied[cube, 2] = -scene.CUBE_MASS * model.opt.gravity[2]  # floats until gripped
    data.ctrl[model.actuator("gripper").id] = 0.0
    bench.step(1.0)
    data.xfrc_applied[cube] = 0
    bench.step(0.5)
    assert bench.touched() and bench.cube()[2] > 0.05, "the test needs a held cube"

    arm = [int(model.joint(j).qposadr[0]) for j in JOINTS if j != "gripper"]
    before = data.qpos[arm].copy()
    assert bench.reset(7) is not None
    bench.step(1.0)
    assert bench.cube()[2] == pytest.approx(0.015, abs=0.001)
    assert np.degrees(np.abs(data.qpos[arm] - before)).max() < 0.5
    assert np.isfinite(data.qacc).all() and not any(w.number for w in data.warning)


# --- with the real process ------------------------------------------------------------------


def test_the_real_process_resets_while_frames_and_arm_go_on():
    pytest.importorskip("mujoco")
    import numpy as np

    arm, _ = _sim_arm_with_cameras()
    arm.connect()
    try:
        first = arm.scene_seed
        assert isinstance(first, int) and arm.scene_resets == 0
        arm.hold()
        _wait_until(lambda: arm.overview.latest_timestamp() is not None)
        time.sleep(0.3)
        before, table = arm.read_positions(), arm.overview.read_latest(1000)[0].astype(float)
        seed = (first + 1000) % 2**31
        assert arm.reset_scene(seed) == seed
        _wait_until(lambda: arm.scene_resets == 1)
        done = time.perf_counter()
        assert arm.scene_seed == seed, "the arm at rest is in the way of no place"
        _wait_until(lambda: arm.camera[1].latest_timestamp() > done)
        _wait_until(lambda: arm.overview.latest_timestamp() > done)
        changed = np.abs(arm.overview.read_latest(1000)[0] - table).max(axis=2) > 60
        assert changed.sum() > 100, "the picture shows the cube elsewhere"
        time.sleep(0.5)
        after = arm.read_positions()
        assert all(abs(after[j] - before[j]) < 0.5 for j in JOINTS)

        for _ in range(30):
            arm.reset_scene()
        _wait_until(lambda: arm.scene_resets == 31)
        done = time.perf_counter()
        _wait_until(lambda: arm.camera[1].latest_timestamp() > done)
        after = arm.read_positions()
        assert all(abs(after[j] - before[j]) < 0.5 for j in JOINTS)
    finally:
        arm.disconnect(torque_off=True)


# --- panel ----------------------------------------------------------------------------------


def test_the_button_is_only_on_the_simulation_page_and_sends_the_command():
    control = (page.TEMPLATES / "pages/control.html").read_text(encoding="utf-8")
    head, tail = control.split("""@click="cmd('sim_reset')\"""")
    assert ":disabled=\"!allowed('sim_reset')\"" in tail.split(">")[0]
    assert 'x-show="isSimMode()"' in head.rsplit("<div", 1)[1]
    assert "turnGripper()" in tail, "above the gripper row"
    _run_panel_script(
        """
  view.statusReady = true;
  const usable = (state, operator = true) => {
    view.operator = operator;
    view.status = { ...view.status, state, sim: true };
    return Boolean(view.allowed("sim_reset"));
  };
  assert.deepEqual(["IDLE", "TELEOP"].map(s => usable(s)), [true, true]);
  for (const state of ["DISCONNECTED", "CONNECTING", "PARKING", "ERROR", "ESTOP"])
    assert.equal(usable(state), false, state);
  assert.equal(usable("IDLE", false), false, "a viewer");
"""
    )


# --- a round of tries in the simulation ----------------------------------------------------------


def test_a_simulated_round_keeps_its_scene_and_takes_results_only_from_it(
    sim_worker, tmp_path, monkeypatch
):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    model = "0123456789ab"
    run = {"dataset": "cube", "spec": {"steps": 5}, "id": model, "output_state": "verified"}
    run["output_revision"] = "a" * 40
    monkeypatch.setattr(training.RunStore, "list", lambda self: [run])
    runtime = AgentRuntime(sim_worker, safety=SafetyConfig())
    runtime.jobs = jobs = JobManager(Store(tmp_path / "jobs"))
    app = webapp.create_app(runtime, sessions=None, jobs=jobs)
    wanted = {"title": "t", "models": [model], "places": [1, 2], "seconds": 1, "look_every_s": 1}
    with TestClient(app, base_url="http://localhost") as client:
        refused = client.post("/api/evaluations", json=wanted)
        assert refused.status_code == 409 and "Connect" in refused.json()["error"]
        assert isinstance(_send(sim_worker, CommandType.CONNECT), Ack)
        made = client.post("/api/evaluations", json=wanted).json()["round"]
        info = sim_worker.follower.scene_info()
        assert made["target"] == "sim" and made["scene"] == {
            "name": info["scene"],
            "scene_id": info["scene_id"],
            "gripper_turn": 0,
        }
        assert all(type(item["seed"]) is int for item in made["plan"])

        def play(n, turn=0):
            snap = sim_worker.snapshot().model_copy(deep=True)
            snap.policy.model, snap.policy.attempt = model, f"{n:012x}"
            snap.policy.attempt_trial, snap.policy.attempt_end = f"{made['id']}/{n}", "time"
            snap.policy.attempt_seed = made["plan"][n]["seed"]
            snap.sim_gripper_turn = turn
            monkeypatch.setattr(sim_worker, "snapshot", lambda: snap)
            body = {"n": n, "attempt": f"{n:012x}", "worked": True, "auto": True}
            return client.post(f"/api/evaluations/{made['id']}/try", json=body)

        answer = play(0)
        assert answer.status_code == 200, answer.text
        (row,) = answer.json()["round"]["tries"]
        assert row["auto"] and row["seed"] == made["plan"][0]["seed"]
        refused = play(1, turn=90)
        assert refused.status_code == 409 and "scene" in refused.json()["error"]

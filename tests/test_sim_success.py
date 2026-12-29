"""Whether the simulated cube ended in the bin, and keeping only the episodes where it did."""

from __future__ import annotations

import math
import sys
import time

import pytest

from armlab import datasets_tools, recording
from armlab.hw.factory import build_dataset_factory
from armlab.hw.mock import MockArm
from armlab.hw.sim import SimArm, SimLost
from armlab.protocol import Ack, Command, ErrorCode, State
from armlab.protocol import CommandType as C
from armlab.recording import list_datasets, read_sidecar, validate_request, write_sidecar
from armlab.sim import scene, units
from armlab.worker import Worker
from tests.test_sim_recording import FAST, SimRig, _dataset, allow_late_frames
from tests.test_sim_views import _mock_device, _sim_device

NOT_KEPT = "The cube was not in the bin, so this episode was not kept."

BX, BY, _ = scene.BIN_POS
ON_BIN_FLOOR = scene.BIN_BOTTOM_THICKNESS + scene.CUBE_HALF
RIM = scene.BIN_BOTTOM_THICKNESS + scene.BIN_WALL_HEIGHT
CORNER = scene.BIN_INNER[0] / 2 - scene.CUBE_HALF - 0.001

# The open gripper around a cube that is inside the bin, or above it, and touches no part of it.
HOLD_IN_BIN = {
    "shoulder_pan": -49.5,
    "shoulder_lift": 10.1,
    "elbow_flex": 4.1,
    "wrist_flex": 75.9,
    "wrist_roll": 19.8,
    "gripper": 30.0,
}
HOLD_ABOVE = {**HOLD_IN_BIN, "shoulder_lift": 5.7, "elbow_flex": -13.2, "wrist_flex": 95.0}


@pytest.fixture(autouse=True)
def short_episodes(monkeypatch):
    monkeypatch.setattr(recording, "MIN_EPISODE_S", 0.1)
    allow_late_frames(monkeypatch)


# --- the rule, with MuJoCo --------------------------------------------------------------------


class Bench:
    """The scene without a process: the cube where a test puts it, and the arm at rest."""

    def __init__(self, x=0.25, y=-0.1, z=scene.CUBE_START_Z, yaw=0.0):
        self.mj = pytest.importorskip("mujoco")
        self.model = self.mj.MjModel.from_xml_string(scene.build_scene_xml(1))
        self.data = self.mj.MjData(self.model)
        joint = self.model.joint(scene.CUBE_JOINT)
        self.at, self.moves = int(joint.qposadr[0]), int(joint.dofadr[0])
        self.pose(scene.REST_POSE)
        self.put(x, y, z, yaw)
        self.watch = scene.CubeInBin(self.model)

    def pose(self, positions):
        limits = scene.joint_limits(self.model)
        for joint, rad in units.positions_to_radians(positions, limits).items():
            self.data.qpos[self.model.joint(joint).qposadr[0]] = rad
        scene.hold(self.model, self.data)

    def put(self, x, y, z, yaw=0.0):
        half = yaw / 2
        self.data.qpos[self.at : self.at + 7] = (x, y, z, math.cos(half), 0, 0, math.sin(half))
        self.data.qvel[self.moves : self.moves + 6] = 0.0
        self.mj.mj_forward(self.model, self.data)

    def run(self, seconds, each=lambda: None) -> list[bool]:
        seen = []
        for _ in range(round(seconds / self.model.opt.timestep)):
            each()
            self.mj.mj_step(self.model, self.data)
            seen.append(self.watch.update(self.data))
        return seen

    def grip(self, pose):
        """Close the gripper on the cube in the air."""
        import numpy as np

        self.pose(pose)
        self.mj.mj_forward(self.model, self.data)
        site = self.data.site("gripperframe")
        quat = np.zeros(4)
        self.mj.mju_mat2Quat(quat, site.xmat)
        self.data.qpos[self.at : self.at + 3] = site.xpos
        self.data.qpos[self.at + 3 : self.at + 7] = quat
        self.pose_gripper(0.0)
        gravity = float(self.model.opt.gravity[2])
        self.model.opt.gravity[2] = 0.0
        self.run(0.5)
        self.model.opt.gravity[2] = gravity

    def pose_gripper(self, percent):
        lo, hi = scene.joint_limits(self.model)["gripper"]
        self.data.ctrl[self.model.actuator("gripper").id] = lo + percent / 100 * (hi - lo)

    @property
    def place(self):
        return self.data.qpos[self.at : self.at + 3]


@pytest.mark.parametrize(
    ("dx", "dy"), [(0, 0), *((sx * CORNER, sy * CORNER) for sx in (1, -1) for sy in (1, -1))]
)
def test_a_cube_at_rest_in_the_bin_counts_after_half_a_second(dx, dy):
    bench = Bench(BX + dx, BY + dy, ON_BIN_FLOOR)
    assert not any(bench.run(0.4))
    assert bench.run(0.3)[-1]


def test_a_dropped_cube_counts_once_it_lies_still():
    bench = Bench(BX, BY, 0.09, yaw=0.6)
    seen = bench.run(1.5)
    assert not any(seen[: round(0.5 / bench.model.opt.timestep)])
    assert seen[-1]


@pytest.mark.parametrize("pose", [HOLD_IN_BIN, HOLD_ABOVE], ids=["in the bin", "above the bin"])
def test_a_cube_held_by_the_gripper_does_not_count(pose):
    bench = Bench()
    bench.grip(pose)
    held = bench.run(1.5)
    x, y, z = bench.place
    assert abs(x - BX) < 0.02 and abs(y - BY) < 0.02, "the test needs the cube over the bin floor"
    if pose is HOLD_IN_BIN:
        assert ON_BIN_FLOOR + 0.005 < z < RIM, "held inside, not lying there"
    else:
        assert z > RIM
    assert not any(held)
    bench.pose_gripper(40.0)
    assert bench.run(2.0)[-1], "let go, it falls to the floor of the bin and counts"


@pytest.mark.parametrize(
    ("x", "y", "z"),
    [
        (BX, BY - scene.BIN_INNER[1] / 2 - scene.BIN_WALL_THICKNESS / 2, RIM + scene.CUBE_HALF),
        (
            *(at + n / 2 - 0.004 for at, n in ((BX, scene.BIN_INNER[0]), (BY, scene.BIN_INNER[1]))),
            RIM + scene.CUBE_HALF,
        ),
        (BX, BY - scene.BIN_INNER[1] / 2 - 0.03, scene.CUBE_START_Z),
        (0.25, -0.1, scene.CUBE_START_Z),
    ],
    ids=["on the wall", "across a corner", "beside the bin", "on the table"],
)
def test_a_cube_outside_the_bin_does_not_count(x, y, z):
    bench = Bench(x, y, z)
    assert not any(bench.run(1.2))
    assert abs(bench.place[2] - z) < 0.003, "the cube stayed where the test needs it"


def test_a_cube_above_the_walls_does_not_count_even_if_nothing_moves_it():
    bench = Bench(BX, BY, RIM + 0.005)
    bench.model.opt.gravity[2] = 0.0
    assert not any(bench.run(1.0))
    bench.put(BX, BY, RIM - 0.005)
    assert bench.run(0.7)[-1]


@pytest.mark.parametrize("motion", ["slides", "turns"])
def test_a_moving_cube_does_not_count(motion):
    bench = Bench(BX, BY, ON_BIN_FLOOR)
    ticks = iter(range(10_000))

    def push():
        way = 1 if next(ticks) // 40 % 2 else -1
        if motion == "slides":
            bench.data.qvel[bench.moves] = 0.08 * way
        else:
            bench.data.qvel[bench.moves + 5] = 3.0

    assert not any(bench.run(1.5, push))
    x, y, _ = bench.place
    assert abs(x - BX) < 0.04 and abs(y - BY) < 0.04
    assert bench.run(1.2)[-1], "at rest again"


def test_taking_the_cube_out_or_a_reset_starts_over():
    bench = Bench(BX, BY, ON_BIN_FLOOR)
    assert bench.run(0.7)[-1]
    bench.watch.reset()
    assert not any(bench.run(0.4))
    assert bench.run(0.3)[-1]
    bench.put(0.25, -0.1, scene.CUBE_START_Z)
    assert not any(bench.run(0.1))


DROPS = """
import sys
from armlab.sim import scene, server
place = scene.reset_cube
def reset_cube(model, data, probe, seed):
    used = place(model, data, probe, seed)
    if seed >= 100:
        at = int(model.joint(scene.CUBE_JOINT).qposadr[0])
        floor = scene.BIN_BOTTOM_THICKNESS + scene.CUBE_HALF
        data.qpos[at : at + 7] = (*scene.BIN_POS[:2], floor, 1, 0, 0, 0)
    return used
scene.reset_cube = reset_cube
sys.exit(server.main(sys.argv[1:]))
"""  # the real process, but a seed from 100 puts the cube in the bin


def test_the_process_tells_and_a_reset_starts_over():
    pytest.importorskip("mujoco")
    device = _sim_device()
    command = [sys.executable, "-c", DROPS, "--camera", "front:sim://gripper:640x480@30"]
    arm = SimArm(device.robot, command=command, cameras=device.cameras)

    def first_answer(seed):
        """What is said together with the first word of the new place."""
        before = arm.scene_resets
        arm.reset_scene(seed)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            with arm._lock:
                if arm._scene_resets > before:
                    return arm._scene_success
            arm.read_positions()
            time.sleep(0.001)
        pytest.fail("no reset")

    def later():
        end = time.monotonic() + 5
        while not arm.scene_success:
            assert time.monotonic() < end
            arm.read_positions()
            time.sleep(0.01)

    assert arm.scene_success is None
    arm.connect()
    try:
        assert arm.scene_success is False
        assert first_answer(100) is False
        later()
        assert first_answer(101) is False, "in the bin again, but the time starts over"
        later()
        assert first_answer(1) is False
    finally:
        arm.disconnect(torque_off=True)


# --- the recording, with the fake process -----------------------------------------------------


class Bin:
    """Says where the cube is, for the fake process."""

    def __init__(self, path):
        self.path = path

    def __call__(self, there: bool):
        self.path.touch() if there else self.path.unlink(missing_ok=True)

    def seen(self, rig, there: bool):
        self(there)
        rig.until(lambda s: rig.arm.scene_success is there)


@pytest.fixture
def cube(tmp_path):
    return Bin(tmp_path / "in_the_bin")


@pytest.fixture
def make_rig(tmp_path, cube):
    rigs = []

    def make(*extra, told=True, **kwargs):
        extra = ("--success-file", str(cube.path), *extra) if told else extra
        rig = SimRig(tmp_path / "datasets", *extra, **kwargs)
        rigs.append(rig)
        assert isinstance(rig.cmd(C.CONNECT), Ack)
        return rig

    yield make
    for rig in rigs:
        rig.worker.shutdown()


def _start(rig, only=None, name="demo", episodes=3, episode_s=0.3, append=False, **args):
    if only is not None:
        args["only_successes"] = only
    return rig.cmd(
        C.RECORD_START,
        dataset=name,
        task="put the cube in the bin",
        episodes=episodes,
        episode_s=episode_s,
        countdown_s=0,
        append=append,
        **args,
    )


def _take(rig, how="time"):
    """One episode from "ready" to its end."""
    rig.phase("ready")
    rig.next()
    rig.phase("recording")
    if how != "time":
        rig.until(lambda s: (s.job.frame or 0) >= 30)
        assert isinstance(rig.cmd(C.RECORD_NEXT if how == "next" else C.RECORD_STOP), Ack)
    rig.until(lambda s: s.job.phase != "recording")


@pytest.mark.parametrize("only", [False, True], ids=["all", "only successes"])
@pytest.mark.parametrize("there", [True, False], ids=["in", "not in"])
@pytest.mark.parametrize("how", ["time", "next", "stop"])
def test_the_end_of_an_episode_decides(make_rig, cube, how, there, only):
    rig = make_rig()
    assert isinstance(_start(rig, only, episode_s=0.3 if how == "time" else 30), Ack)
    cube.seen(rig, True)
    _take(rig, "time" if how == "time" else "next")
    rig.phase("ready")
    cube.seen(rig, there)
    _take(rig, how)
    kept = there or not only
    if how != "stop":
        rig.phase("ready")
        job = rig.snap().job
        assert (job.episode, job.episodes_saved) == ((2, 2) if kept else (1, 1))
        assert job.failed_takes == ((0 if kept else 1) if only else None)
        assert (NOT_KEPT in (rig.snap().message or "")) is not kept
        assert job.last_episode.success is (there if kept else True)
        rig.cmd(C.RECORD_STOP)
    rig.closed()
    if how == "stop":
        assert (NOT_KEPT in (rig.snap().message or "")) is not kept
    side = rig.side()
    assert [r["sim"]["success"] for r in side["episodes"]] == ([True, there] if kept else [True])
    assert all("success" not in r for r in side["episodes"]), "said once"
    assert side["recording_status"] == "complete" and side["episodes_saved"] == 1 + kept
    assert len(rig.made[0].scenes) == 1 + kept and rig.made[0].frames_in_buffer() == 0


def test_a_failed_take_is_repeated_in_a_new_place_until_the_number_is_reached(make_rig, cube):
    rig = make_rig()
    _start(rig, True, episodes=2)
    for there in (False, False, True, False, True):
        rig.phase("ready")
        cube.seen(rig, there)
        _take(rig)
    rig.closed()
    side = rig.side()
    assert [(r["index"], r["sim"]["attempt"]) for r in side["episodes"]] == [(0, 2), (1, 1)]
    assert [set(s) for s in rig.made[0].scenes] == [{3}, {5}], "a new place for every take"


def test_the_note_goes_when_the_next_take_begins(make_rig, cube):
    rig = make_rig()
    _start(rig, True, episodes=1, episode_s=1.5)
    cube.seen(rig, False)
    _take(rig)
    rig.phase("ready")
    assert NOT_KEPT in rig.snap().message
    rig.next()
    rig.phase("recording")
    rig.until(lambda s: NOT_KEPT not in (s.message or ""))
    assert rig.snap().job.failed_takes == 1


def test_a_cube_that_falls_in_after_the_end_does_not_count(make_rig, cube):
    rig = make_rig(delay=0.5)
    _start(rig, episodes=1)
    cube.seen(rig, False)
    _take(rig)
    rig.phase("saving")
    cube.seen(rig, True)
    rig.closed()
    assert rig.side()["episodes"][0]["sim"]["success"] is False


def test_the_place_of_the_cube_is_told_while_recording(make_rig, cube):
    rig = make_rig()
    cube.seen(rig, True)
    assert rig.snap().job.cube_in_bin is None, "only for a recording"
    _start(rig, episodes=1, episode_s=2.0)
    rig.phase("ready")
    rig.next()
    rig.until(lambda s: s.job.phase == "recording" and s.job.cube_in_bin is True)
    cube(False)
    rig.until(lambda s: s.job.phase == "recording" and s.job.cube_in_bin is False)


def test_without_an_answer_no_episode_is_thrown_away(make_rig):
    rig = make_rig(told=False)
    assert rig.arm.scene_success is None
    assert isinstance(_start(rig, True, episodes=1), Ack)
    rig.phase("ready")
    rig.next()
    rig.phase("recording")
    assert rig.snap().job.cube_in_bin is None
    rig.closed()
    assert rig.side()["episodes"][0]["sim"]["success"] is None
    assert rig.worker.datasets()[0]["successes"] is None


def test_an_answer_that_is_not_yes_or_no_is_a_broken_process():
    device = _sim_device()
    command = [sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480"]
    arm = SimArm(device.robot, command=[*command, "--fault", "bad_success"], cameras=device.cameras)
    with pytest.raises(SimLost, match="invalid sim state scene"):
        arm.connect()
        for _ in range(200):
            arm.read_positions()
            time.sleep(0.01)
    arm.disconnect(torque_off=True)


def test_stopping_with_only_failed_takes_leaves_no_dataset(make_rig, cube):
    rig = make_rig()
    _start(rig, True, episode_s=30)
    cube.seen(rig, False)
    _take(rig, "stop")
    rig.closed()
    assert not (rig.root / "demo").exists()
    assert NOT_KEPT in rig.snap().message
    assert isinstance(_start(rig, True), Ack), "the name is free again"


def test_failed_takes_leave_the_continued_dataset_as_it_was(make_rig, cube):
    rig = make_rig()
    cube.seen(rig, True)
    _start(rig, episodes=1)
    _take(rig)
    rig.closed()
    _start(rig, True, episode_s=30, append=True)
    cube.seen(rig, False)
    _take(rig, "stop")
    rig.closed()
    side = rig.side()
    assert side["episodes_saved"] == 1 and len(side["episodes"]) == 1
    assert side["recording_status"] == "complete"


def test_only_a_successful_take_is_put_to_the_question(make_rig, cube):
    """The option already decides about the others: they are left out without asking."""
    rig = make_rig()
    assert isinstance(_start(rig, only=True, review=True), Ack)
    cube.seen(rig, False)
    _take(rig)
    rig.phase("ready")
    job = rig.snap().job
    assert job.failed_takes == 1 and job.take is None and job.episodes_saved == 0
    cube.seen(rig, True)
    _take(rig)
    rig.phase("review")
    assert rig.snap().job.take.success is True
    rig.next()
    rig.until(lambda s: s.job.episodes_saved == 1)


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_the_option_is_true_or_false(value):
    base = {"dataset": "demo", "task": "t", "episodes": 1, "episode_s": 1}
    assert validate_request(base)[0]["only_successes"] is False
    assert validate_request({**base, "only_successes": True})[0]["only_successes"] is True
    clean, error = validate_request({**base, "only_successes": value})
    assert clean is None and error == "only_successes must be true or false"


def test_an_arm_that_cannot_tell_refuses_the_option(tmp_path):
    from tests.test_recording import Factory

    device = _mock_device()
    device.datasets.write_root = str(tmp_path)
    worker = Worker(
        device,
        FAST,
        MockArm("follower", device.robot),
        MockArm("leader", device.teleop),
        dataset_factory=Factory(),
    )
    worker._camera_ok = True
    worker.start()
    args = {"dataset": "demo", "task": "t", "episodes": 1, "episode_s": 1}

    def send(kind, **more):
        return worker.submit(Command(type=kind, args=more)).result(5)

    try:
        assert isinstance(send(C.CONNECT), Ack)
        refused = send(C.RECORD_START, **args, only_successes=True)
        assert refused.code is ErrorCode.UNSUPPORTED
        assert refused.message == "Only a simulated scene can tell whether an episode succeeded."
        assert worker.snapshot().state is State.IDLE and not (tmp_path / "demo").exists()
        job = worker.snapshot().job
        assert job.cube_in_bin is None and job.failed_takes is None
    finally:
        worker.shutdown()


def test_other_arms_record_without_a_result(tmp_path):
    from tests.test_recording import Factory, record_one, start
    from tests.test_worker import Rig

    rig = Rig(safety=FAST, dataset_factory=Factory(), write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        start(rig, episodes=2, episode_s=0.3)
        record_one(rig)
        job = rig.worker.snapshot().job
        assert (job.cube_in_bin, job.failed_takes, job.last_episode.success) == (None,) * 3
        row = read_sidecar(tmp_path / "demo")["episodes"][0]
        assert "success" not in row and "sim" not in row
    finally:
        rig.close()


# --- the dataset ------------------------------------------------------------------------------


def _row(index, success):
    return {"index": index, "timing_ok": True, "sim": {"seed": 1, "attempt": 0, "success": success}}


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([_row(0, True), _row(1, False), _row(2, True)], {"known": 3, "in_bin": 2}),
        ([_row(0, True), _row(1, None), _row(2, False)], {"known": 2, "in_bin": 1}),
        ([_row(0, None), {"index": 1, "sim": {"seed": 1}}], None),
        ([{"index": 0}, "?", {"index": 1, "sim": "?"}, _row(2, "yes")], None),
        ([_row(0, False), _row(7, True)], {"known": 1, "in_bin": 0}),  # 7: no such episode
        ("?", None),
    ],
)
def test_the_list_counts_the_episodes_with_the_cube_in_the_bin(tmp_path, rows, expected):
    path = _dataset(tmp_path, source="sim", sim={}, episodes=rows)
    info = path / "meta" / "info.json"
    info.write_text(info.read_text().replace('"total_episodes": 1', '"total_episodes": 3'))
    listed = list_datasets(tmp_path, [])[0]
    assert listed["episodes"] == 3 and listed["successes"] == expected
    assert listed["timing_problems"] == 0


def test_a_failed_take_leaves_nothing_in_the_files(make_rig, cube):
    pytest.importorskip("lerobot")
    from types import SimpleNamespace

    from armlab.jobs import delete_episodes

    rig = make_rig()
    rig.worker._dataset_factory = build_dataset_factory(rig.worker.device, rig.arm)

    def until(pred):
        rig.until(pred, timeout=60)

    def session(answers, only, append=False):
        reply = rig.worker.submit(
            Command(
                type=C.RECORD_START,
                args=dict(
                    dataset="real",
                    task="t",
                    episodes=99,
                    episode_s=0.4,
                    countdown_s=0,
                    append=append,
                    only_successes=only,
                ),
            )
        ).result(60)
        assert isinstance(reply, Ack), reply
        for there in answers:
            until(lambda s: s.job.phase == "ready")
            cube.seen(rig, there)
            rig.next()
            until(lambda s: s.job.phase == "recording")
            until(lambda s: s.job.phase == "ready")
        rig.cmd(C.RECORD_STOP)
        until(lambda s: s.job.dataset is None and s.state is State.IDLE)

    session([False, True, False, True, False], True)
    path = rig.root / "real"
    side = read_sidecar(path)
    assert [r["index"] for r in side["episodes"]] == [0, 1]
    report = datasets_tools.validate(path)
    assert report.ok and report.episodes == 2
    listed = rig.worker.datasets()[0]
    assert listed["frames"] == sum(r["frames"] for r in side["episodes"])
    assert not list(path.rglob("*.png")), "no pictures of a take that was not kept"
    schema = (path / "meta" / "info.json").read_text()
    assert "success" not in schema and "cube" not in schema

    session([False, True], False, append=True)
    assert rig.worker.datasets()[0]["successes"] == {"known": 4, "in_bin": 3}
    ctx = SimpleNamespace(progress=lambda *a: None, log=lambda *a: None)
    delete_episodes.run({"path": str(path), "episodes": [0]}, ctx)
    side = read_sidecar(path)
    assert [r["sim"]["success"] for r in side["episodes"]] == [True, False, True]
    assert rig.worker.datasets()[0]["successes"] == {"known": 3, "in_bin": 2}
    write_sidecar(path, {**side, "recording_status": "incomplete"})
    assert datasets_tools.repair(path).status == "repaired"
    assert read_sidecar(path)["episodes"] == side["episodes"]
    assert datasets_tools.validate(path).ok


# --- the panel --------------------------------------------------------------------------------

PANEL = """
  view.connected = view.statusReady = view.operator = true;
  view.page = "record";
  const mode = (sim, job = {}, state = "RECORDING") => {
    view.status = { state, sim, camera: {}, job: { phase: "recording", dataset: "demo", ...job } };
    view.cfg = { sim, recording_unavailable: null };
  };
"""


def _panel(script):
    from tests.test_web_static import _run_panel_script

    _run_panel_script(PANEL + script)


def test_the_record_page_tells_where_the_cube_is():
    from tests import panel_page

    _panel("""
      const text = (sim, job) => { mode(sim, job); return view.cubeText(); };
      assert.equal(text(true, { cube_in_bin: true }), "Cube in the bin");
      assert.equal(text(true, { cube_in_bin: false }), "Cube not in the bin");
      assert.equal(text(true, { cube_in_bin: null }), "");
      assert.equal(text(false, {}), "");
      assert.equal(text(true, { cube_in_bin: true, phase: "ready" }), "");

      const last = { index: 1, frames: 30, dup_frames: 0, timing_ok: true };
      const done = (success) => {
        mode(true, { last_episode: { ...last, success } });
        return view.lastEpisodeText();
      };
      assert(done(true).endsWith("reused camera frames · cube in the bin"));
      assert(done(false).endsWith("reused camera frames · cube not in the bin"));
      assert(done(null).endsWith("reused camera frames"));
      assert(done(undefined).endsWith("reused camera frames"));

      const failed = (n) => { mode(true, { failed_takes: n }); return view.failedTakesText(); };
      assert.deepEqual([failed(null), failed(0)], ["", ""]);
      assert.equal(failed(1), "1 episode not kept");
      assert.equal(failed(3), "3 episodes not kept");
    """)
    html = panel_page.html()
    assert 'x-show="cubeText()"' in html and 'x-show="failedTakesText()"' in html


def test_the_finish_button_says_when_the_episode_would_not_be_kept():
    _panel("""
      const label = (job) => {
        mode(true, { frame: 40, min_frames_to_save: 30, ...job });
        return view.recordStopLabel();
      };
      const dropped = "Finish recording (this episode is not kept)";
      assert.equal(label({ failed_takes: 0, cube_in_bin: false }), dropped);
      assert.equal(label({ failed_takes: 0, cube_in_bin: true }), T.recordStopSave);
      assert.equal(label({ failed_takes: 0, cube_in_bin: null }), T.recordStopSave);
      assert.equal(label({ failed_takes: null, cube_in_bin: false }), T.recordStopSave);
      assert.equal(label({ failed_takes: 0, cube_in_bin: false, frame: 3 }), T.recordStopShort);
    """)


def test_only_a_simulated_recording_offers_and_sends_the_option():
    from tests import panel_page

    _panel("""
      assert.equal(loadForm().only_successes, false);
      const sent = [];
      view.cmd = async (type, args) => { sent.push(args); return null; };
      view.recordStartEnabled = () => true;
      view.form = { ...view.form, dataset: "x", task: "t", only_successes: true };
      mode(true, {}, "IDLE"); await view.recordStart();
      mode(false, {}, "IDLE"); await view.recordStart();
      view.form.only_successes = false;
      mode(true, {}, "IDLE"); await view.recordStart();
      assert.deepEqual(sent.map((a) => a.only_successes), [true, undefined, false]);
      assert.equal(view.recordErrorField("record_start",
        { type: "error", code: "range", message: "only_successes must be true or false" }), "form");
    """)
    label = panel_page.html().split('x-model="form.only_successes"')[0].rsplit("<label", 1)[1]
    assert 'x-show="isSimMode()"' in label


def test_the_form_remembers_the_option():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
      const kept = {};
      globalThis.localStorage = { getItem: (k) => kept[k] ?? null,
        setItem: (k, v) => { kept[k] = v; } };
      view.form = { ...view.form, only_successes: true };
      view.saveForm();
      assert.equal(loadForm().only_successes, true);
    """)


def test_an_episode_that_was_not_kept_is_announced_once_per_take():
    _panel(f"""
      const note = "{NOT_KEPT}";
      const said = [];
      view.addNote = () => {{}};
      view.announce = (text) => said.push(text);
      const see = (phase, message) =>
        view.observeDiscardEvent({{ message, job: {{ phase, dataset: "demo" }} }});
      see("ready", note); see("ready", "Follower is warm; " + note); see("countdown", note);
      see("recording", null); see("ready", note);
      assert.deepEqual(said, [note, note]);
    """)


def test_the_page_of_a_dataset_says_how_many_succeeded():
    _panel("""
      const row = (successes) => ({ name: "d", dataset_id: "id", source: "sim", episodes: 20,
        frames: 30, fps: 30, cameras: ["front"], recording_status: "complete", successes });
      const fact = (successes) => {
        view.datasets = [row(successes)];
        const facts = view.datasetDetails(view.datasetRows()[0]);
        return facts.find((f) => f.label === T.simResult)?.value;
      };
      assert.equal(fact({ known: 20, in_bin: 12 }),
        "12 of 20 episodes ended with the cube in the bin");
      assert.equal(fact({ known: 15, in_bin: 12 }),
        "12 of 15 episodes ended with the cube in the bin (5 without a result)");
      assert.equal(fact({ known: 1, in_bin: 1 }).split(" (")[0],
        "1 of 1 episode ended with the cube in the bin");
      assert.equal(fact(null), undefined);
      assert.equal(fact(undefined), undefined);
    """)


def test_success_is_told_outside_a_recording(make_rig, cube, tmp_path):
    rig = make_rig()
    cube.seen(rig, True)
    rig.until(lambda s: s.sim_success is True)
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)
    cube(False)
    rig.until(lambda s: s.state == State.TELEOP and s.sim_success is False)


def test_a_real_arm_tells_no_success():
    from tests.test_worker import Rig

    rig = Rig()
    try:
        rig.cmd(C.CONNECT)
        assert rig.worker.snapshot().sim_success is None
    finally:
        rig.close()

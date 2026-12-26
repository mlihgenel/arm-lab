"""Recording with the simulated arm: the dataset of a real arm, a new cube place per episode."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest

from armlab import recording
from armlab.config import ArmConfig, CameraConfig, SafetyConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import JOINTS
from armlab.hw.factory import backend_versions, build_dataset_factory
from armlab.hw.lerobot_compat import INSTALL_HINT
from armlab.hw.mock import MockArm
from armlab.hw.sim import SimArm
from armlab.protocol import Ack, Command, ErrorCode, State
from armlab.protocol import CommandType as C
from armlab.recording import MockDataset, append_problem, read_sidecar, write_sidecar
from armlab.worker import Worker
from tests.test_sim_views import _mock_device, _sim_device

FAST = SafetyConfig(approach_speed=400, approach_max_s=0.5, worker_tick_timeout_ms=5000)
BLOCKED = "The cube could not be placed. Move the arm away, then press Next."


def allow_late_frames(monkeypatch):
    """A busy test machine can stop for longer than a camera may, which ends an episode."""
    for module in ("armlab.hw.sim", "armlab.worker"):
        monkeypatch.setattr(f"{module}.OBS_MAX_FRAME_AGE_MS", 2000)


@pytest.fixture(autouse=True)
def short_episodes(monkeypatch):
    monkeypatch.setattr(recording, "MIN_EPISODE_S", 0.1)
    allow_late_frames(monkeypatch)


class Captured(MockDataset):
    """A mock dataset that also keeps what matters of each frame."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scenes: list[list[int]] = []  # per saved episode: the scene each picture shows
        self.actions: list[dict] = []
        self._scenes: list[int] = []
        self.others: list[list[int]] = []  # the same for a second camera
        self._others: list[int] = []
        self.seen: set[str] = set()

    def add_frame(self, observation, action):
        super().add_frame(observation, action)
        self._scenes.append(int(observation["front"][-1, -1, 0]))
        self.seen = {key for key in observation if not key.endswith(".pos")}
        self._others.append(int(observation.get("wrist", observation["front"])[-1, -1, 0]))
        self.actions.append(dict(action))

    def discard_episode(self):
        super().discard_episode()
        self._scenes, self._others = [], []

    def save_episode(self):
        super().save_episode()
        self.scenes.append(self._scenes)
        self.others.append(self._others)
        self._scenes, self._others = [], []


class SimRig:
    def __init__(self, root, *extra: str, leader=None, delay: float = 0.05, cameras=("front",)):
        self.root = root
        device = _sim_device()
        device.datasets.write_root = str(root)
        paths = ("sim://gripper", "sim://scene")
        first = device.cameras["front"]
        device.cameras = {
            n: first.model_copy(update={"path": p}) for n, p in zip(cameras, paths, strict=False)
        }
        wanted = [part for name in cameras for part in ("--camera", f"{name}:640x480")]
        command = [sys.executable, "-m", "tests.fake_sim", *wanted, *extra]
        self.arm = SimArm(device.robot, command=command, cameras=device.cameras)
        self.made: list[Captured] = []

        def factory(path, repo_id, task, fps, *, append=False):
            ds = Captured(
                path, repo_id, task, fps, append=append, cameras=dict.fromkeys(cameras, (480, 640))
            )
            ds.delay = delay
            self.made.append(ds)
            return ds

        self.worker = Worker(
            device,
            FAST,
            self.arm,
            leader or MockArm("leader", device.teleop),
            self.arm.camera[1],
            dataset_factory=factory,
        )
        self.worker.start()

    def cmd(self, kind, **args):
        return self.worker.submit(Command(type=kind, args=args)).result(8)

    def snap(self):
        return self.worker.snapshot()

    def until(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred(self.snap()):
                return
            time.sleep(0.005)
        s = self.snap()
        pytest.fail(f"not reached: {s.state} {s.job.phase} {s.message}")

    def phase(self, want, timeout=5.0):
        self.until(lambda s: s.job.phase == want, timeout)

    def start(self, name="demo", episodes=3, episode_s=0.3, countdown_s=0, append=False):
        return self.cmd(
            C.RECORD_START,
            dataset=name,
            task="put the cube in the bin",
            episodes=episodes,
            episode_s=episode_s,
            countdown_s=countdown_s,
            append=append,
        )

    def next(self):
        assert isinstance(self.cmd(C.RECORD_NEXT), Ack)

    def saved(self, n):
        self.until(lambda s: (s.job.episodes_saved or 0) >= n or s.job.dataset is None)

    def closed(self):
        self.until(lambda s: s.job.dataset is None and s.state is State.IDLE)

    def side(self, name="demo"):
        return read_sidecar(self.root / name)


@pytest.fixture
def make_rig(tmp_path):
    rigs = []

    def make(*extra, connect=True, **kwargs):
        rig = SimRig(tmp_path / "datasets", *extra, **kwargs)
        rigs.append(rig)
        if connect:
            assert isinstance(rig.cmd(C.CONNECT), Ack)
        return rig

    yield make
    for rig in rigs:
        rig.worker.shutdown()


# --- the robot the dataset describes ---------------------------------------------------------


def test_the_simulated_arm_describes_itself_like_the_real_one(tmp_path):
    pytest.importorskip("lerobot")
    from armlab.hw.lerobot_backend import LeRobotArm

    real = LeRobotArm(
        "follower",
        ArmConfig(type="so101_follower", id="f", port="/dev/none", expected_voltage=(11, 13)),
        str(tmp_path),
        {"front": CameraConfig(type="opencv", path="0", width=640, height=480, fps=30)},
    ).dev  # built, never connected: no port and no camera is opened
    sim = SimArm(_sim_device().robot, cameras=_sim_device().cameras).dev
    assert sim.name == real.name
    assert sim.action_features == real.action_features
    assert list(sim.action_features) == list(real.action_features), "the order is the vector's"
    assert sim.observation_features == real.observation_features
    assert list(sim.observation_features) == list(real.observation_features)
    assert set(sim.cameras) == set(real.cameras)


def test_the_factory_of_a_simulated_arm_writes_with_lerobot(monkeypatch):
    monkeypatch.setattr(lerobot_compat, "installed_version", lambda: "0.7.1")
    monkeypatch.setattr(lerobot_compat, "problem", lambda version, python=None: None)
    monkeypatch.setattr(
        recording,
        "lerobot_dataset_factory",
        lambda robot, cfg: lambda *args, append=False: (robot, args[-1], append),
    )
    device = _sim_device()
    factory = build_dataset_factory(device, SimpleNamespace(dev="the sim"))
    assert factory("path", "id", "task", 30, append=True) == ("the sim", 30, True)
    again = build_dataset_factory(device, SimpleNamespace(dev="another"))
    assert factory.preload is again.preload, "one shared load per process"


def test_without_lerobot_teleop_works_and_recording_says_why(monkeypatch):
    monkeypatch.setattr(lerobot_compat, "installed_version", lambda: None)
    device = _sim_device()
    assert build_dataset_factory(device, SimpleNamespace(dev=None)) is None
    command = [sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480"]
    arm = SimArm(device.robot, command=command, cameras=device.cameras)
    worker = Worker(device, FAST, arm, MockArm("leader", device.teleop), arm.camera[1])
    worker.start()
    try:
        reason = worker.public_config()["recording_unavailable"]
        assert "LeRobot is not installed" in reason and INSTALL_HINT in reason
        assert isinstance(worker.submit(Command(type=C.CONNECT)).result(5), Ack)
        refused = worker.submit(Command(type=C.RECORD_START)).result(5)
        assert refused.code is ErrorCode.UNSUPPORTED and refused.message == reason
        assert isinstance(worker.submit(Command(type=C.TELEOP_START)).result(5), Ack)
    finally:
        worker.shutdown()


def test_the_lerobot_version_is_known_with_a_mock_leader():
    pytest.importorskip("lerobot")
    assert backend_versions(_sim_device())["lerobot"] == lerobot_compat.installed_version()
    assert backend_versions(_mock_device())["lerobot"] is None


def test_the_recorded_action_is_what_the_arm_accepted(make_rig):
    class Far(MockArm):
        def _leader_positions(self):
            return {**dict.fromkeys(JOINTS, 0.0), "shoulder_pan": 170.0, "gripper": 140.0}

    device = _sim_device()
    rig = make_rig(leader=Far("leader", device.teleop))
    sent = []
    write = rig.arm.write_goal
    rig.arm.write_goal = lambda goal: sent.append(write(goal)) or sent[-1]
    rig.start(episodes=1)
    rig.phase("ready")
    rig.next()
    rig.closed()
    recorded = rig.made[0].actions
    assert recorded and all(action in sent for action in recorded)
    limits = rig.arm.joint_limits(0.0)
    assert max(a["shoulder_pan"] for a in recorded) <= limits["shoulder_pan"][1] < 170
    assert max(a["gripper"] for a in recorded) <= 100


# --- a new scene per episode ------------------------------------------------------------------


def test_every_episode_gets_one_new_place_and_the_seed_of_it(make_rig):
    rig = make_rig("--seed-shift", "7", delay=0.4)
    assert isinstance(rig.start(episodes=3), Ack)
    seeds = []
    rig.phase("ready")
    rig.until(lambda s: rig.arm.scene_resets == 1)  # seen before the user presses Next
    seeds.append(rig.arm.scene_seed)
    rig.next()
    rig.phase("saving")
    rig.next()  # queued: goes past "ready"
    assert rig.snap().job.next_queued
    rig.until(lambda s: s.job.phase == "recording" and s.job.episode == 1)
    seeds.append(rig.arm.scene_seed)
    rig.phase("ready")
    rig.until(lambda s: rig.arm.scene_resets == 3)
    seeds.append(rig.arm.scene_seed)
    rig.next()
    rig.closed()
    assert rig.arm.scene_resets == 3, "one reset per episode, however it began"
    rows = rig.side()["episodes"]
    assert [r["sim"] for r in rows] == [{"seed": s, "attempt": 0, "success": None} for s in seeds]
    assert len(set(seeds)) == 3
    assert [r["source"] for r in rows] == ["sim"] * 3
    assert [set(scenes) for scenes in rig.made[0].scenes] == [{1}, {2}, {3}]


def test_going_back_to_ready_without_an_episode_keeps_the_scene(make_rig):
    rig = make_rig(delay=0.4)
    rig.start(episodes=2)
    rig.phase("ready")
    rig.next()
    rig.phase("saving")
    rig.next()
    rig.worker._disk_problem = lambda seconds: "not enough disk space: 0.1 GB free"
    rig.phase("ready")  # the queued episode did not begin
    rig.until(lambda s: rig.arm.scene_resets == 2)
    del rig.worker._disk_problem
    rig.next()
    rig.closed()
    assert rig.arm.scene_resets == 2
    assert [set(scenes) for scenes in rig.made[0].scenes] == [{1}, {2}]


@pytest.mark.parametrize("how", ["no countdown", "countdown", "skipped countdown", "queued"])
@pytest.mark.parametrize("late", [("--reset-delay", "0.35"), ("--draw-delay", "0.35")])
def test_no_picture_of_the_old_scene_is_recorded(make_rig, how, late):
    rig = make_rig(*late)
    rig.start(episodes=2, countdown_s=0.1 if "countdown" in how and how != "no countdown" else 0)
    for episode in range(2):
        if how != "queued" or episode == 0:
            rig.phase("ready")
            rig.next()
            if how == "skipped countdown":
                rig.next()
        else:
            rig.phase("saving")
            rig.next()
        rig.until(lambda s, n=episode: s.job.phase == "saving" and s.job.episode == n)
    rig.closed()
    assert [set(scenes) for scenes in rig.made[0].scenes] == [{1}, {2}]


def test_a_queued_episode_that_cannot_start_says_why(make_rig, monkeypatch):
    rig = make_rig(delay=0.4)
    assert isinstance(rig.start(), Ack)
    rig.phase("ready")
    rig.next()
    rig.phase("saving")
    rig.next()
    monkeypatch.setattr(rig.worker, "_camera_fresh", lambda: False)  # a late picture
    rig.phase("ready")
    rig.until(lambda s: "next episode did not start" in (s.message or ""))
    monkeypatch.undo()
    monkeypatch.setattr(recording, "MIN_EPISODE_S", 0.1)
    rig.next()
    rig.saved(2)
    rig.until(lambda s: "did not start" not in (s.message or ""))


def test_no_free_place_goes_back_to_ready_and_next_tries_again(make_rig, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.touch()
    rig = make_rig("--blocked-file", str(blocked))
    rig.start(episodes=1)
    rig.phase("ready")
    rig.next()
    began = time.monotonic()
    rig.phase("countdown")
    before = rig.arm.last_acked_seq
    rig.phase("ready", timeout=3)
    assert 0.8 < time.monotonic() - began < 1.6
    assert rig.arm.last_acked_seq > before + 20, "the arm follows the leader meanwhile"
    assert BLOCKED in rig.snap().message
    assert rig.made[0].frames_in_buffer() == 0

    rig.next()
    rig.phase("countdown")
    rig.phase("ready", timeout=3)  # still blocked
    blocked.unlink()
    rig.next()
    rig.closed()
    assert rig.arm.scene_resets == 1
    assert [set(scenes) for scenes in rig.made[0].scenes] == [{1}]
    assert BLOCKED not in (rig.snap().message or "")


def test_a_retake_gets_a_new_place_and_counts_the_attempt(make_rig):
    rig = make_rig()
    rig.start(episodes=2, episode_s=0.6)
    rig.phase("ready")
    rig.next()
    rig.phase("recording")
    first = rig.arm.scene_seed
    time.sleep(0.1)
    assert isinstance(rig.cmd(C.RECORD_RERECORD), Ack)
    rig.phase("ready")
    rig.next()
    rig.phase("ready", timeout=4)
    rig.next()
    rig.closed()
    rows = rig.side()["episodes"]
    assert [r["sim"]["attempt"] for r in rows] == [1, 0]
    assert rows[0]["sim"]["seed"] != first
    assert [set(scenes) for scenes in rig.made[0].scenes] == [{2}, {3}]


def test_an_episode_lost_with_the_camera_counts_as_an_attempt(make_rig):
    rig = make_rig()
    rig.start(episodes=1, episode_s=0.6)
    rig.phase("ready")
    rig.next()
    rig.until(lambda s: (s.job.frame or 0) > 2)
    observe = rig.arm.observe

    def blind():
        rig.arm.observe = observe
        raise TimeoutError("no frame")

    rig.arm.observe = blind
    rig.phase("ready")
    rig.next()
    rig.closed()
    assert rig.side()["episodes"][0]["sim"]["attempt"] == 1


def test_reset_scene_while_recording_only_in_ready(make_rig):
    rig = make_rig(delay=0.4)
    rig.start(episodes=1, countdown_s=0.4)
    rig.phase("ready")
    rig.until(lambda s: rig.arm.scene_resets == 1)
    assert isinstance(rig.cmd(C.SIM_RESET), Ack)
    rig.until(lambda s: rig.arm.scene_resets == 2)
    chosen = rig.arm.scene_seed
    rig.next()
    for phase in ("countdown", "recording", "saving"):
        rig.phase(phase)
        assert rig.cmd(C.SIM_RESET).code is ErrorCode.BUSY, phase
    rig.closed()
    assert rig.side()["episodes"][0]["sim"] == {
        "seed": chosen,
        "attempt": 0,
        "success": None,
    }
    assert rig.arm.scene_resets == 2


# --- where it came from -----------------------------------------------------------------------


def _record_one(rig, **kwargs):
    assert isinstance(rig.start(episodes=1, **kwargs), Ack)
    rig.phase("ready")
    rig.next()
    rig.closed()


def test_a_simulated_dataset_says_so_and_can_be_continued(make_rig):
    rig = make_rig()
    assert isinstance(rig.cmd(C.SIM_GRIPPER, turn=270), Ack)
    _record_one(rig)
    side = rig.side()
    assert side["source"] == "sim"
    assert side["sim"] == {
        "scene": "cube",
        "scene_id": "fake_scene_v1",
        "mujoco": "0.0.fake",
        "gripper_turn": 270,
    }
    _record_one(rig, append=True)
    assert [r["index"] for r in rig.side()["episodes"]] == [0, 1]
    assert rig.worker.datasets()[0]["source"] == "sim"

    assert isinstance(rig.cmd(C.SIM_GRIPPER, turn=0), Ack)
    refused = rig.start(append=True)
    assert refused.code is ErrorCode.RANGE
    assert "gripper" in refused.message and "270" in refused.message


def _dataset(tmp_path, **extra):
    path = tmp_path / "set"
    ds = MockDataset(path, "local/set", "task", 30)
    ds.add_frame({}, {})
    ds.save_episode()
    ds.close()
    side = {**recording.new_sidecar("task", "arm", {"follower": "sha"}, {}), "episodes_saved": 1}
    write_sidecar(path, {**side, "recording_status": "complete", **extra})
    return path


SIM = {"scene_id": "s1", "mujoco": "3", "gripper_turn": 0}


@pytest.mark.parametrize(
    ("recorded", "source", "sim", "text"),
    [
        ({"source": "real"}, "sim", SIM, "not recorded in simulation"),
        ({}, "sim", SIM, "not recorded in simulation"),
        ({"source": "mock"}, "sim", SIM, "not recorded in simulation"),
        ({"source": "sim", "sim": SIM}, "real", None, "recorded in simulation"),
        ({"source": "sim", "sim": SIM}, "mock", None, "recorded in simulation"),
        ({"source": "sim", "sim": SIM}, "sim", {**SIM, "scene_id": "s2"}, "scene changed"),
        ({"source": "sim", "sim": SIM}, "sim", {**SIM, "gripper_turn": 90}, "gripper"),
        ({"source": "sim", "sim": "?"}, "sim", SIM, "scene changed"),
        ({"source": "sim", "sim": SIM}, "sim", {**SIM, "mujoco": "4"}, None),
        ({}, "real", None, None),  # recorded before the source was written
        ({"source": "real"}, "real", None, None),
        ({}, "mock", None, None),
    ],
)
def test_simulated_and_other_episodes_do_not_mix(tmp_path, recorded, source, sim, text):
    path = _dataset(tmp_path, **recorded)
    # another calibration too: the first reason given is the one that explains it
    calib = {"follower": "sha" if text is None else "other"}
    problem = append_problem(path, 30, calib, source=source, sim=sim)
    assert problem is None if text is None else text in problem


def test_other_arms_write_their_source_and_no_scene(tmp_path):
    from tests.test_recording import Factory, continue_recording, record_one, start
    from tests.test_worker import Rig

    rig = Rig(safety=FAST, dataset_factory=Factory(), write_root=tmp_path)
    try:
        rig.cmd(C.CONNECT)
        start(rig, episodes=1, episode_s=0.3)
        record_one(rig)
        assert rig.wait_for(lambda s: s.job.dataset is None)
        side = read_sidecar(tmp_path / "demo")
        assert side["source"] == "mock" and "sim" not in side
        row = side["episodes"][0]
        assert row["source"] == "mock" and "sim" not in row and row["realtime_factor"] is None

        write_sidecar(tmp_path / "demo", {k: v for k, v in side.items() if k != "source"})
        assert rig.worker.datasets()[0]["source"] is None
        assert isinstance(continue_recording(rig), Ack)
        record_one(rig)
        assert rig.wait_for(lambda s: s.job.dataset is None)
        side = read_sidecar(tmp_path / "demo")
        assert "source" not in side, "what the older episodes were is still not known"
        assert side["episodes"][1]["source"] == "mock"
    finally:
        rig.close()


def test_a_copy_that_is_sent_or_added_keeps_the_source():
    from armlab.transfer_files import sidecar_payload

    sent = json.loads(sidecar_payload({"task": "t", "source": "sim", "sim": SIM, "hub": {}}))
    assert sent == {"task": "t", "source": "sim", "sim": SIM}
    assert "source" not in json.loads(sidecar_payload({"task": "t"}))


# --- time -------------------------------------------------------------------------------------


@pytest.mark.timing
@pytest.mark.parametrize(("speed", "ok"), [("1.0", True), ("0.8", False)])
def test_slow_physics_marks_the_episode(make_rig, speed, ok):
    rig = make_rig("--speed", speed)
    _record_one(rig, episode_s=1.0)
    row = rig.side()["episodes"][0]
    assert row["realtime_factor"] == pytest.approx(float(speed), abs=0.02)
    assert row["timing_ok"] is ok
    listed = rig.worker.datasets()[0]
    assert listed["timing_problems"] == (0 if ok else 1)
    if not ok:
        assert listed["timing_episodes"][0]["realtime_factor"] == row["realtime_factor"]


def _reused_pictures(draw_fps: float, jitter_s: float = 0.003) -> int:
    """Pictures read twice at 30 Hz when each read falls on the moment a picture arrives. The
    schedule is the server's; the arrivals wander a little around it, as they do in a process."""
    from armlab.sim.server import schedule_next_due

    due, arrivals = 0.0, []
    while due < 20.2:
        arrivals.append(due + jitter_s * (1 if len(arrivals) // 2 % 2 else -1))
        due = schedule_next_due(due, due, due, draw_fps, True)
    reads = [1 + i / 30 for i in range(570)]
    newest = [sum(at <= read for at in arrivals) for read in reads]
    return sum(a == b for a, b in zip(newest, newest[1:], strict=False))


def test_reading_as_pictures_arrive_reuses_none_of_them():
    from armlab.sim.server import draw_rate

    assert _reused_pictures(30) > 100, "the case is not the one that went wrong"
    assert _reused_pictures(draw_rate(30)) == 0
    assert draw_rate(25) == 2 * 25


@pytest.mark.timing
def test_the_recorded_camera_is_drawn_twice_as_often_and_the_table_still_moves():
    pytest.importorskip("mujoco")
    from armlab.hw.sim import build_sim

    device = _sim_device()
    arm, camera = build_sim(device.robot, device.cameras)
    assert camera.cfg.fps == 30
    try:
        arm.connect()
        while arm.overview.latest_timestamp() is None:
            time.sleep(0.01)
        arm.overview.read_latest(1000)
        time.sleep(0.5)
        seen = {name: arm._frames[name][2] for name in ("front", "overview")}
        began, oldest = time.perf_counter(), 0.0
        while (took := time.perf_counter() - began) < 2.0:
            arm.overview.read_latest(1000)  # somebody looks at it
            oldest = max(oldest, time.perf_counter() - arm.overview.latest_timestamp())
            time.sleep(0.005)
        rate = {name: (arm._frames[name][2] - n) / took for name, n in seen.items()}
    finally:
        arm.disconnect(torque_off=True)
    assert rate["front"] > 50
    assert rate["overview"] >= 15 and oldest < 0.2


@pytest.mark.timing
def test_two_recorded_cameras_both_keep_their_rate():
    pytest.importorskip("mujoco")
    from armlab.hw.sim import build_sim

    device = _sim_device()
    first = device.cameras["front"]
    cameras = {"wrist": first, "front": first.model_copy(update={"path": "sim://scene"})}
    arm, _ = build_sim(device.robot, cameras)
    try:
        arm.connect()
        time.sleep(0.5)
        seen, clock = {name: arm._frames[name][2] for name in cameras}, arm.clock
        began = time.perf_counter()
        time.sleep(2.0)
        took = time.perf_counter() - began
        rate = {name: (arm._frames[name][2] - n) / took for name, n in seen.items()}
        speed = (arm.clock[0] - clock[0]) / (arm.clock[1] - clock[1])
    finally:
        arm.disconnect(torque_off=True)
    assert min(rate.values()) > 40, rate  # read 30 times a second
    assert speed > 0.97


def test_two_cameras_are_recorded_in_step_and_both_show_the_new_scene(make_rig):
    rig = make_rig(cameras=("wrist", "front"))
    rig.start(episodes=2)
    for _ in range(2):
        rig.phase("ready")
        rig.next()
        rig.until(lambda s: s.job.phase != "ready")
    rig.closed()
    [ds] = rig.made
    assert len(ds.scenes) == 2 and ds.seen == {"wrist", "front"}
    for scenes, others in zip(ds.scenes, ds.others, strict=True):
        assert len(set(scenes)) == 1 and scenes == others


# --- stops ------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["estop", "sim dies"])
def test_a_stop_keeps_the_earlier_episodes_and_recording_works_again(make_rig, how):
    rig = make_rig()
    rig.start(episodes=3, episode_s=0.6)
    rig.phase("ready")
    rig.next()
    rig.phase("ready")
    rig.next()
    rig.until(lambda s: (s.job.frame or 0) > 2)
    if how == "estop":
        assert isinstance(rig.worker.request_estop("x").result(5), Ack)
        rig.until(lambda s: s.state is State.ESTOP and s.job.dataset is None)
    else:
        os.kill(rig.arm._proc.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        rig.until(lambda s: s.state is State.ERROR and s.job.dataset is None)
        assert "The simulation stopped." in rig.snap().message
    side = rig.side()
    assert side["episodes_saved"] == 1 and len(side["episodes"]) == 1
    assert side["recording_status"] == "complete"
    if how == "estop":
        assert isinstance(rig.cmd(C.ESTOP_RESET), Ack)
    else:
        assert isinstance(rig.cmd(C.CONNECT), Ack)
    rig.until(lambda s: s.state is State.IDLE)
    _record_one(rig, append=True)
    side = rig.side()
    assert side["episodes_saved"] == 2
    assert len({r["sim"]["seed"] for r in side["episodes"]}) == 2


# --- with MuJoCo and LeRobot ------------------------------------------------------------------

# The wrist camera sees the places of these seeds from here.
IN_VIEW = [0, 3, 5, 6]
LOOK = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -60.0,
    "elbow_flex": 40.0,
    "wrist_flex": 75.0,
    "wrist_roll": 0.0,
    "gripper": 60.0,
}


def _red(image):
    r, g, b = (image[..., i].astype(int) for i in range(3))
    return (r > 90) & (r - g > 50) & (r - b > 50)


def test_a_simulated_dataset_is_a_normal_lerobot_dataset(tmp_path, monkeypatch):
    mujoco = pytest.importorskip("mujoco")
    pytest.importorskip("lerobot")
    import numpy as np
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    from armlab import datasets_tools
    from armlab.hw.sim import build_sim
    from armlab.jobs import delete_episodes
    from armlab.sim import scene, units

    class Still(MockArm):
        def _leader_positions(self):
            return dict(LOOK)

    device = _sim_device()
    device.datasets.write_root = str(tmp_path)
    arm, camera = build_sim(device.robot, device.cameras)
    reset, wanted_seeds = arm.reset_scene, iter(IN_VIEW)
    arm.reset_scene = lambda: reset(next(wanted_seeds))
    leader = Still("leader", device.teleop)
    worker = Worker(
        device,
        FAST,
        arm,
        leader,
        camera,
        dataset_factory=build_dataset_factory(device, arm),
        versions=backend_versions(device),
    )
    worker.start()

    def until(pred, timeout=30.0):
        end = time.monotonic() + timeout
        while not pred(worker.snapshot()):
            assert time.monotonic() < end, worker.snapshot().message
            time.sleep(0.01)

    def at_rest():
        before = arm.read_positions()
        time.sleep(0.2)
        now = arm.read_positions()
        return all(abs(p[j] - LOOK[j]) < 2 for p in (before, now) for j in JOINTS)

    def record(n, append=False):
        args = dict(dataset="real", task="t", episodes=n, episode_s=0.5, countdown_s=0)
        reply = worker.submit(Command(type=C.RECORD_START, args={**args, "append": append}))
        assert isinstance(reply.result(30), Ack), reply.result()
        for _ in range(n):
            until(lambda s: s.job.phase == "ready")
            until(lambda s: at_rest())  # the arm is later than its goals, a picture than the arm
            assert isinstance(worker.submit(Command(type=C.RECORD_NEXT)).result(5), Ack)
            until(lambda s: s.job.phase == "recording")
            until(lambda s: s.job.phase != "recording")
        until(lambda s: s.job.dataset is None and s.state is State.IDLE)

    try:
        assert isinstance(worker.submit(Command(type=C.CONNECT)).result(60), Ack)
        record(3)
        path = tmp_path / "real"
        assert datasets_tools.validate(path).ok
        record(1, append=True)
    finally:
        worker.shutdown()

    report = datasets_tools.validate(path)
    assert report.ok and report.episodes == 4
    info = json.loads((path / "meta/info.json").read_text())
    from lerobot.robots.so_follower import SO101Follower

    assert info["robot_type"] == SO101Follower.name and info["fps"] == 30
    names = [f"{j}.pos" for j in JOINTS]
    for key in ("action", "observation.state"):
        assert info["features"][key]["names"] == names and info["features"][key]["shape"] == [6]
    front = info["features"]["observation.images.front"]
    assert front["dtype"] == "video" and front["shape"] == [480, 640, 3]

    side = read_sidecar(path)
    assert side["versions"]["lerobot"] == lerobot_compat.installed_version()
    seeds = [row["sim"]["seed"] for row in side["episodes"]]
    assert seeds == IN_VIEW

    dataset = LeRobotDataset("local/real", root=path, video_backend="pyav")
    starts = np.cumsum([0, *(row["frames"] for row in side["episodes"])])
    for seed, start in zip(seeds, starts[:-1], strict=True):
        row = dataset[int(start)]
        assert row["frame_index"].item() == 0
        seen = (row["observation.images.front"].numpy().transpose(1, 2, 0) * 255).astype(np.uint8)
        model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed))
        data = mujoco.MjData(model)
        state = dict(zip(JOINTS, row["observation.state"].tolist(), strict=True))
        for joint, rad in units.positions_to_radians(state, scene.joint_limits(model)).items():
            data.qpos[model.joint(joint).qposadr[0]] = rad
        mujoco.mj_forward(model, data)
        with mujoco.Renderer(model, 480, 640) as renderer:
            renderer.update_scene(data, camera="wrist_cam")
            wanted = renderer.render()
        a, b = _red(seen), _red(wanted)
        assert b.sum() > 500, "the test needs the cube in view"
        assert (a & b).sum() / (a | b).sum() > 0.7, "the first picture shows the place of the seed"

    ctx = SimpleNamespace(progress=lambda *a: None, log=lambda *a: None)
    delete_episodes.run({"path": str(path), "episodes": [1]}, ctx)
    side = read_sidecar(path)
    assert side["source"] == "sim" and side["sim"]["scene_id"] == scene.compute_scene_id()
    kept = [(r["index"], r["sim"]["seed"], r["source"]) for r in side["episodes"]]
    assert kept == [(i, s, "sim") for i, s in enumerate([seeds[0], seeds[2], seeds[3]])]

    side["recording_status"] = "incomplete"
    write_sidecar(path, side)
    assert datasets_tools.repair(path).status == "repaired"
    after = read_sidecar(path)
    assert after["source"] == "sim" and after["sim"] == side["sim"]
    assert after["episodes"] == side["episodes"]


# --- the panel --------------------------------------------------------------------------------

PANEL = """
  view.connected = view.statusReady = view.operator = true;
  const mode = (sim, state = "RESETTING", phase = "ready") => {
    view.status = { state, sim, camera: {}, job: { phase, dataset: "demo" } };
    view.cfg = { sim, recording_unavailable: null };
    view.page = "record";
  };
  const sent = [];
  view.cmd = (type) => sent.push(type);
"""


def test_the_record_page_of_a_simulated_arm():
    from tests import panel_page
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        PANEL
        + """
      mode(true, "IDLE", null);
      assert.equal(view.recordingUnavailable(), "");
      assert.deepEqual([view.cameraShown(), view.armShown()], [true, false]);
      mode(true);
      assert.equal(view.resetSceneEnabled(), true);
      view.resetScene();
      assert.deepEqual(sent, ["sim_reset"]);
      for (const [state, phase] of [["RESETTING", "countdown"], ["RECORDING", "recording"],
                                    ["SAVING", "saving"], ["RECORDING", "approach"]]) {
        mode(true, state, phase);
        assert.equal(view.resetSceneEnabled(), false, phase);
        view.resetScene();
      }
      mode(true);
      view.operator = false; // a viewer
      assert.equal(view.resetSceneEnabled(), false);
      view.operator = true;
      assert.equal(sent.length, 1);
      mode(false);
      assert.deepEqual([view.cameraShown(), view.armShown()], [true, true]);
      assert.equal(view.resetSceneEnabled(), false);
    """
    )
    button = panel_page.html().split("resetScene()")[1].split("</button>")[0]
    assert 'x-show="isSimMode()"' in button and "resetSceneEnabled()" in button
    assert "T.sim.reset" in button


def test_only_simulated_datasets_carry_the_sim_label():
    from tests import panel_page
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
      const row = (source) => ({ name: "d_" + source, dataset_id: "id" + source, source,
        episodes: 1, frames: 30, fps: 30, cameras: ["front"], recording_status: "complete" });
      view.datasets = [row("sim"), row("real"), row("mock"), row(null)];
      const rows = view.datasetRows();
      assert.deepEqual(rows.map((r) => r.sim), [true, false, false, false]);
      const facts = rows.map((r) => view.datasetDetails(r).some((f) => f.label === T.recordedWith));
      assert.deepEqual(facts, [true, false, false, false]);
      assert.equal(T.simTag, "Sim");
    """)
    html = panel_page.html()
    assert html.count('x-show="d.sim" x-text="T.simTag"') == 2, "the list and the dataset's page"
    assert 'x-show="transferReview.row.sim" x-text="T.simSource"' in html


def test_slow_simulation_is_named_as_the_timing_problem():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
      const slow = { index: 1, frames: 300, dup_frames: 0, missing: 0, realtime_factor: 0.8 };
      assert.equal(T.timingEpisode(slow), "Episode 2: the simulation ran at 80% speed");
      assert.equal(T.timingEpisode({ ...slow, realtime_factor: 1, dup_frames: 30 }),
        "Episode 2: 30 of 300 camera frames repeated");
      const last = (speed) => T.lastEpisode({ ...slow, realtime_factor: speed, timing_ok: false });
      assert(last(0.8).endsWith("the simulation ran at 80% speed"));
      assert(last(null).endsWith("timing problem"));
    """)

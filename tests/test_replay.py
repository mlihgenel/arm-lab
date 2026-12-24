"""A recorded episode played on the simulated arm: reading it, how it moves, what stops it."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from armlab import replay
from armlab.agent.runtime import AgentRuntime
from armlab.config import SafetyConfig
from armlab.hw.base import JOINTS
from armlab.jobs import Store
from armlab.jobs.manager import JobManager
from armlab.protocol import Ack, ErrorCode, ErrorMsg, ReplayStatus, State
from armlab.protocol import CommandType as C
from armlab.recording import dataset_id, write_sidecar
from armlab.web.app import create_app
from tests.test_episodechecks import write_dataset
from tests.test_sim_recording import SimRig
from tests.test_worker import STRICT_SAFETY, Rig

NAMES = [f"{joint}.pos" for joint in JOINTS]
START = [15.0, -80.0, 80.0, 10.0, 0.0, 14.0]


def frames(pan):
    """An episode in which only the base moves."""
    return [[float(value), *START[1:]] for value in pan]


def make_set(path, goals, *, fps=30, names=NAMES, **side):
    write_dataset(path, goals, stats=False, names=names)
    info = path / "meta/info.json"
    info.write_text(json.dumps({**json.loads(info.read_text()), "fps": fps}))
    write_sidecar(path, {"recording_status": "complete", "episodes_saved": len(goals), **side})
    return path


# ------------------------------------------------------------------ reading an episode


def test_an_episode_is_read_with_where_it_came_from(tmp_path):
    sim = {"scene_id": "s1", "mujoco": "3", "gripper_turn": 90}
    rows = [{"index": 1, "sim": {"seed": 7}}, {"index": 0, "sim": {"seed": 5}}]
    path = make_set(
        tmp_path / "cube",
        [frames([1, 2]), frames([15, 20, 25])],
        fps=15,
        source="sim",
        sim=sim,
        episodes=rows,
    )
    found = replay.load(path, 1)
    assert found.goals[:, 0].tolist() == [15, 20, 25] and found.goals.shape == (3, 6)
    assert found.start == dict(zip(JOINTS, START, strict=True))
    assert (found.dataset, found.episode, found.fps, found.source) == ("cube", 1, 15, "sim")
    assert (found.seed, found.scene_id, found.gripper_turn) == (7, "s1", 90)
    assert found.seconds == pytest.approx(2 / 15)
    assert found.id != replay.load(path, 1).id


def test_each_episode_of_a_merged_set_keeps_its_own_source_and_scene(tmp_path):
    side = {
        "source": "mixed",
        "merged": {
            "sources": [
                {"digest": "a", "source": "real"},
                {"digest": "b", "source": "sim", "sim": {"scene_id": "s1", "gripper_turn": 90}},
            ]
        },
    }
    rows = [
        {"index": 0, "source": "real", "from": {"digest": "a", "episode": 0}},
        {"index": 0, "source": "sim", "sim": {"seed": 7}, "from": {"digest": "b", "episode": 0}},
    ]
    found = []
    for i, row in enumerate(rows):
        make_set(tmp_path / str(i), [frames([0, 1])], **side, episodes=[row])
        one = replay.load(tmp_path / str(i), 0)
        found.append((one.source, one.seed, one.scene_id, one.gripper_turn))
        ReplayStatus(source=one.source)
    assert found == [("real", None, None, None), ("sim", 7, "s1", 90)]
    make_set(tmp_path / "bare", [frames([0, 1])], source="mixed")
    assert replay.load(tmp_path / "bare", 0).source is None


def test_an_episode_without_a_place_for_the_cube_is_still_played(tmp_path):
    path = make_set(tmp_path / "a", [frames([1, 2])], source="real")
    found = replay.load(path, 0)
    assert (found.source, found.seed, found.scene_id) == ("real", None, None)
    odd = make_set(tmp_path / "b", [frames([1, 2])], source=3, sim="x", episodes=[1, {"index": 0}])
    assert replay.load(odd, 0).source is None and replay.load(odd, 0).seed is None
    bad = [{"index": 0, "sim": {"seed": -1}}]
    path = make_set(tmp_path / "c", [frames([1, 2])], source="sim", sim={}, episodes=bad)
    assert replay.load(path, 0).seed is None


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"episodes": [frames([]), frames([1, 2])]}, "no episode"),
        ({"episodes": [frames([1])]}, "too short"),
        ({"episodes": [frames([1, float("nan")])]}, "NaN"),
        ({"episodes": [frames([1, float("inf")])]}, "NaN"),
        ({"episode": 1}, "no episode"),
        ({"fps": 0}, "frame rate"),
        ({"fps": float("nan")}, "frame rate"),
        ({"fps": True}, "frame rate"),
        ({"fps": 1000}, "frame rate"),
        ({"names": [*NAMES[1:], NAMES[0]]}, "joints"),
    ],
)
def test_an_episode_that_cannot_be_played_is_refused(tmp_path, change, text):
    change = {"episodes": [frames([1, 2])], "episode": 0, **change}
    episode, episodes = change.pop("episode"), change.pop("episodes")
    path = make_set(tmp_path / "odd", episodes, **change)
    with pytest.raises(ValueError, match=text):
        replay.load(path, episode)


def test_a_missing_frame_and_a_deleted_or_damaged_set_are_refused(tmp_path):
    import pyarrow.parquet as pq

    path = make_set(tmp_path / "set", [frames([1, 2, 3])])
    file = path / "data/chunk-000/file-000.parquet"
    table = pq.read_table(file)
    pq.write_table(table.take([0, 2]), file)
    with pytest.raises(ValueError, match="frames"):
        replay.load(path, 0)
    file.write_bytes(b"not parquet")
    with pytest.raises(ValueError, match="read"):
        replay.load(path, 0)
    with pytest.raises(ValueError, match="read"):
        replay.load(tmp_path / "gone", 0)


def test_reading_needs_no_lerobot(tmp_path):
    path = make_set(tmp_path / "set", [frames([1, 2])])
    code = (
        "import sys; from pathlib import Path; from armlab import replay;"
        f"replay.load(Path({str(path)!r}), 0);"
        "sys.exit(any(name.split('.')[0] in ('lerobot', 'torch') for name in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 0


# ------------------------------------------------------------------ the goals of one replay


def recorded(pan, fps=30):
    return replay.Recorded(
        dataset="set",
        episode=0,
        fps=fps,
        goals=np.array(frames(pan)),
        source="real",
        seed=None,
        scene_id=None,
        gripper_turn=None,
    )


def play(pan, *, fps=30, max_speed=1000.0, hz=60, limit=None):
    """The base's goal of every tick until the end, and how long it took."""
    run = replay.ReplayRun(
        recorded(pan, fps), max_speed=max_speed, position={**recorded(pan).start}, now=100.0
    )
    sent, tick = [], 0
    while run.ended is None and tick < 10_000:
        goal = run.step(100.0 + tick / hz)
        if goal is not None:
            if limit is not None:
                goal["shoulder_pan"] = min(goal["shoulder_pan"], limit)
            run.sent(goal)
            sent.append(goal["shoulder_pan"])
        tick += 1
    return sent, tick / hz, run


def test_goals_between_two_frames_are_interpolated_and_the_last_one_is_reached():
    sent, seconds, run = play([0, 2, 4, 6])
    assert sent[:7] == pytest.approx([0, 1, 2, 3, 4, 5, 6]) and set(sent[7:]) <= {6}
    assert run.ended == "time" and run.problem is None
    assert seconds == pytest.approx(0.1, abs=0.05)


@pytest.mark.parametrize("fps", [10, 15, 50])
def test_it_takes_as_long_as_the_recording_did(fps):
    sent, seconds, _ = play(np.arange(3 * fps + 1), fps=fps)
    assert seconds == pytest.approx(3, abs=0.05)
    assert sent[60] == pytest.approx(fps)  # after one second


def test_a_jump_in_the_recording_is_no_jump_of_the_goal():
    sent, seconds, _ = play([0, 0, 90, 90], max_speed=60)
    assert np.abs(np.diff(sent)).max() <= 1 + 1e-9  # 60 a second at 60 Hz
    assert sent[-1] == pytest.approx(90)  # it still gets there
    assert seconds == pytest.approx(1.5, abs=0.1)


def test_a_late_tick_does_not_make_a_jump():
    run = replay.ReplayRun(
        recorded(np.arange(300)), max_speed=60, position=recorded([0]).start, now=0.0
    )
    run.sent(run.step(0.0))
    before = run.step(0.016)["shoulder_pan"]
    assert run.step(0.4)["shoulder_pan"] - before <= 60 * 0.1 + 1e-9


def test_a_goal_out_of_reach_does_not_keep_it_running():
    _, seconds, run = play([0, 50, 100], limit=40.0)
    assert run.ended == "time" and seconds < 2


def test_it_waits_for_the_cube_and_gives_up_after_a_while():
    placed = []
    run = replay.ReplayRun(
        recorded([0, 10, 20]),
        max_speed=1000,
        position=recorded([0]).start,
        now=0.0,
        ready=lambda: bool(placed),
    )
    assert run.step(0.5) is None and run.phase == "placing" and run.elapsed(0.5) == 0
    placed.append(1)
    assert run.step(0.6)["shoulder_pan"] == 0 and run.phase == "playing"
    placed.clear()  # asked only before it begins
    assert run.step(0.6 + 1 / 30)["shoulder_pan"] == pytest.approx(10)

    run = replay.ReplayRun(
        recorded([0, 1]), max_speed=9, position=recorded([0]).start, now=0.0, ready=lambda: False
    )
    assert run.step(1.0) is None and run.ended is None
    assert run.step(3.1) is None and run.ended == "problem" and "cube" in run.problem


def test_a_failed_replay_gives_no_goal():
    run = replay.ReplayRun(recorded([0, 1]), max_speed=9, position=recorded([0]).start, now=0.0)
    run.fail("why")
    assert run.step(0.1) is None and (run.ended, run.problem) == ("problem", "why")


# ------------------------------------------------------------------ on the arm


def test_a_control_gap_during_a_replay_locks_the_arm():
    rig = Rig(safety=STRICT_SAFETY)
    try:
        rig.cmd(C.CONNECT)
        read, gaps = rig.leader.read_positions, [0.6]

        def late():
            if gaps and rig.worker._state is State.REPLAY:
                time.sleep(gaps.pop())
            return read()

        rig.leader.read_positions = late
        rig.worker._state = State.REPLAY
        assert rig.wait_for(lambda s: s.state is State.ESTOP, timeout=2)
        assert not gaps
    finally:
        rig.close()


@pytest.fixture
def rig(tmp_path):
    r = Rig(write_root=tmp_path / "sets")
    r.worker.set_clients(1)
    r.cmd(C.CONNECT)
    yield r
    r.close()


def load(rig, pan=None, name="set", episode=0, **side):
    """Load an episode the way the panel does; returns its id."""
    root = Path(rig.worker.device.datasets.write_root)
    if not (root / name).exists():
        make_set(root / name, [frames(np.linspace(15, 35, 91) if pan is None else pan)], **side)
    (row,) = [d for d in rig.worker.datasets() if d["name"] == name]
    rig.worker.load_replay(name, row["dataset_id"], episode)
    loaded = rig.worker._episode.id
    assert rig.wait_for(lambda s: s.replay.id == loaded)
    return loaded


def go_to_start(rig, loaded):
    assert isinstance(rig.cmd(C.REPLAY_HOME, replay=loaded), Ack)
    assert rig.state is State.PARKING
    assert rig.wait_for(lambda s: s.state is State.IDLE and s.replay.at_start, timeout=8)


def playing(rig, **kwargs):
    loaded = load(rig, **kwargs)
    go_to_start(rig, loaded)
    assert isinstance(rig.cmd(C.REPLAY_START, replay=loaded), Ack)
    assert rig.state is State.REPLAY
    assert rig.wait_for(lambda s: s.job.phase == "playing" and s.job.elapsed_s > 0.2)
    return loaded


def held(rig):
    goal = dict(rig.follower.goal)
    time.sleep(0.2)
    return rig.follower.goal == goal


def refused(rig, command, code=ErrorCode.BUSY, **args):
    reply = rig.cmd(command, **args)
    return isinstance(reply, ErrorMsg) and reply.code is code


def test_loading_an_episode_leaves_the_arm_alone(rig):
    before = dict(rig.follower.goal)
    load(rig, source="real")
    status = rig.worker.snapshot().replay
    assert (status.dataset, status.episode, status.source) == ("set", 0, "real")
    assert status.seconds == pytest.approx(3) and not status.at_start
    assert rig.follower.goal == before and rig.state is State.IDLE


def test_it_starts_only_from_the_first_pose(rig):
    assert refused(rig, C.REPLAY_HOME, replay="x") and refused(rig, C.REPLAY_START, replay="x")
    loaded = load(rig)
    assert refused(rig, C.REPLAY_START, replay=loaded)  # the arm is somewhere else
    for command in (C.REPLAY_HOME, C.REPLAY_START):
        assert refused(rig, command, ErrorCode.RANGE, replay="another")
    go_to_start(rig, loaded)
    rig.worker.set_clients(0)
    assert refused(rig, C.REPLAY_START, replay=loaded)  # nobody could stop it
    assert rig.state is State.IDLE


def test_an_arm_that_the_table_holds_back_can_start_after_the_move(rig):
    """The first goal can be below the table: the arm goes as far as it can, as in the recording."""
    write = rig.follower.write_goal
    rig.follower.write_goal = lambda goal: write({**goal, "shoulder_pan": 0.0})
    loaded = load(rig, pan=[15, 15, 16])

    def home():
        assert isinstance(rig.cmd(C.REPLAY_HOME, replay=loaded), Ack)

    def idle():
        assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=8)
        return rig.worker.snapshot().replay.at_start

    home()
    rig.worker.request_stop("s").result(timeout=1)
    assert not idle() and refused(rig, C.REPLAY_START, replay=loaded)  # it was not finished
    home()
    assert idle()
    rig.cmd(C.TELEOP_START)
    rig.worker.request_stop("s").result(timeout=1)
    assert not idle()  # it was moved since
    home()
    assert idle()
    other = load(rig)
    assert refused(rig, C.REPLAY_START, replay=other)  # it went to the start of another one
    loaded = other
    home()
    assert idle() and isinstance(rig.cmd(C.REPLAY_START, replay=loaded), Ack)
    assert not idle()


def test_an_arm_that_is_stuck_far_from_the_start_does_not_start(rig):
    """The wall of the bin can be in its way: the episode would be another one from there."""
    write = rig.follower.write_goal
    loaded = load(rig, pan=[60, 60, 61])
    rig.follower.write_goal = lambda goal: write({**goal, "shoulder_pan": 0.0})
    assert isinstance(rig.cmd(C.REPLAY_HOME, replay=loaded), Ack)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=8)
    status = rig.worker.snapshot().replay
    assert not status.at_start and "in its way" in status.message
    assert refused(rig, C.REPLAY_START, replay=loaded)
    rig.follower.write_goal = write
    go_to_start(rig, loaded)
    assert rig.worker.snapshot().replay.message is None


def test_how_the_last_replay_ended_is_forgotten_when_the_arm_connects_again(rig):
    playing(rig)
    assert isinstance(rig.worker.request_stop("s").result(timeout=1), Ack)
    rig.cmd(C.DISCONNECT)
    assert rig.wait_for(lambda s: s.state is State.DISCONNECTED and s.replay.ended == "stop")
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: s.state is State.IDLE)
    status = rig.worker.snapshot().replay
    assert status.id and status.ended is None


def test_it_plays_the_episode_and_holds_at_the_end(rig):
    loaded = playing(rig)
    job = rig.worker.snapshot().job
    assert job.duration_s == pytest.approx(3) and job.timer_running
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=6)
    snap = rig.worker.snapshot()
    assert rig.follower.goal["shoulder_pan"] == pytest.approx(35, abs=1) and held(rig)
    assert snap.torque and snap.replay.ended == "time" and snap.replay.message is None
    assert snap.replay.id == loaded and not snap.replay.at_start  # it can go back and play again


def test_no_joint_is_faster_than_allowed(tmp_path):
    safety = SafetyConfig(worker_tick_timeout_ms=5000, policy_max_speed=20)
    rig = Rig(safety=safety, write_root=tmp_path / "sets")
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        sent, write = [], rig.follower.write_goal

        def note(goal):
            if rig.worker._state is State.REPLAY:
                sent.append((time.perf_counter(), goal["shoulder_pan"]))
            return write(goal)

        rig.follower.write_goal = note
        playing(rig, pan=[15] * 10 + [45, 45])
        assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=6)
        times, goals = np.array(sent).T
        assert np.abs(np.diff(goals)).max() <= 20 * 0.1 + 1e-6
        assert (goals[-1] - goals[0]) / (times[-1] - times[0]) <= 21
        assert goals[-1] == pytest.approx(45, abs=0.1)
    finally:
        rig.close()


def test_a_real_arm_is_never_replayed_on(rig, monkeypatch):
    loaded = load(rig)
    goal = dict(rig.follower.goal)
    monkeypatch.setattr(rig.worker.device.robot, "type", "so101_follower")
    monkeypatch.setattr(rig.worker.device.teleop, "type", "so101_leader")
    for command in (C.REPLAY_HOME, C.REPLAY_START):
        assert refused(rig, command, ErrorCode.UNSUPPORTED, replay=loaded)
    with pytest.raises(RuntimeError, match="simulat"):
        load(rig)
    assert rig.state is State.IDLE and rig.follower.goal == goal


# ------------------------------------------------------------------ what stops it


def test_stop_holds_at_once_with_the_motors_on(rig):
    playing(rig)
    assert isinstance(rig.worker.request_stop("s").result(timeout=1), Ack)
    assert rig.state is State.IDLE and held(rig)
    snap = rig.worker.snapshot()
    assert snap.torque and snap.replay.ended == "stop"


def test_estop_locks(rig):
    loaded = playing(rig)
    assert isinstance(rig.worker.request_estop("e").result(timeout=1), Ack)
    assert rig.state is State.ESTOP and held(rig)
    assert rig.worker.snapshot().replay.ended == "estop"
    assert refused(rig, C.REPLAY_START, replay=loaded)


def test_a_gap_while_it_plays_locks_the_arm(tmp_path):
    rig = Rig(safety=STRICT_SAFETY, write_root=tmp_path / "sets")
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        playing(rig)
        read, gaps = rig.leader.read_positions, [0.6]
        rig.leader.read_positions = lambda: (gaps and time.sleep(gaps.pop()), read())[1]
        assert rig.wait_for(lambda s: s.state is State.ESTOP, timeout=2) and held(rig)
    finally:
        rig.close()


@pytest.mark.parametrize("clients", [0, 1])  # 1: another tab took over at once
def test_it_stops_as_soon_as_the_panel_is_gone(rig, clients):
    playing(rig)
    rig.worker.set_clients(clients)
    rig.worker.client_gone()
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=0.5) and held(rig)
    status = rig.worker.snapshot().replay
    assert status.ended == "problem" and "panel" in status.message


def test_overheating_stops_it(rig):
    playing(rig)
    rig.follower.temp_c = {j: 80.0 for j in JOINTS}
    assert rig.wait_for(lambda s: s.state is State.ERROR, timeout=6)
    assert rig.worker.snapshot().replay.ended == "problem"


def test_other_commands_and_loads_wait_until_it_is_over(rig):
    loaded = playing(rig)
    for command in (
        C.TELEOP_START,
        C.REST_GO,
        C.PARK,
        C.DISCONNECT,
        C.RECORD_START,
        C.POLICY_HOME,
        C.POLICY_START,
        C.REPLAY_HOME,
        C.REPLAY_START,
        C.SIM_RESET,
    ):
        assert refused(rig, command, replay=loaded), command
    with pytest.raises(RuntimeError, match="[Ss]top"):
        load(rig)
    with pytest.raises(RuntimeError, match="[Ss]top"):
        rig.worker.unload_replay()
    assert rig.state is State.REPLAY
    rig.worker.request_stop("s").result(timeout=1)
    rig.worker.unload_replay()
    assert rig.wait_for(lambda s: s.replay.id is None)


def test_it_does_not_start_from_teleop(rig):
    loaded = load(rig)
    rig.cmd(C.TELEOP_START)
    assert refused(rig, C.REPLAY_HOME, replay=loaded)
    assert refused(rig, C.REPLAY_START, replay=loaded)
    assert rig.state is State.TELEOP


# ------------------------------------------------------------------ the dataset


def test_the_set_is_held_while_it_is_read_and_not_needed_afterwards(rig, monkeypatch):
    held_for, read = [], replay.load

    @contextlib.contextmanager
    def guard(name, *, thorough=False):
        held_for.append(name)
        yield True
        held_for.remove(name)

    def look(path, episode):
        assert held_for == ["set"]
        return read(path, episode)

    monkeypatch.setattr(rig.worker, "_dataset_guard", guard)
    monkeypatch.setattr(replay, "load", look)
    playing(rig)
    assert held_for == []
    rig.worker.delete_dataset("set")
    assert not (Path(rig.worker.device.datasets.write_root) / "set").exists()
    assert rig.wait_for(lambda s: s.replay.ended == "time", timeout=6)


def test_a_set_that_is_replaced_before_it_is_held_is_not_loaded(rig, monkeypatch):
    root = Path(rig.worker.device.datasets.write_root)
    load(rig)

    @contextlib.contextmanager
    def guard(name, *, thorough=False):
        (root / name).rename(root / "old")
        make_set(root / name, [frames([1, 2])])
        yield True

    monkeypatch.setattr(rig.worker, "_dataset_guard", guard)
    with pytest.raises(RuntimeError, match="select it again"):
        load(rig)


def test_a_set_that_is_busy_unfinished_or_gone_is_not_loaded(rig, monkeypatch):
    root = Path(rig.worker.device.datasets.write_root)
    load(rig)
    for status in ("in_progress", "incomplete", "invalid"):
        make_set(root / status, [frames([1, 2])])
        write_sidecar(root / status, {"recording_status": status})
        with pytest.raises(ValueError, match="cannot be played"):
            load(rig, name=status)
    with pytest.raises(ValueError, match="no episode"):
        load(rig, episode=9)
    for odd in (-1, True, "0", None, 0.0):
        with pytest.raises(ValueError, match="episode"):
            load(rig, episode=odd)
    with pytest.raises(RuntimeError, match="select it again"):
        rig.worker.load_replay("set", "0" * 64, 0)
    monkeypatch.setattr(
        rig.worker, "_dataset_guard", lambda name, **k: contextlib.nullcontext(False)
    )
    with pytest.raises(RuntimeError, match="working on"):
        load(rig)


# ------------------------------------------------------------------ the simulated scene


@pytest.fixture
def sim(tmp_path):
    rigs = []

    def make(*extra):
        r = SimRig(tmp_path / "datasets", *extra)
        rigs.append(r)
        r.worker.set_clients(1)
        assert isinstance(r.cmd(C.CONNECT), Ack)
        return r

    yield make
    for r in rigs:
        r.worker.shutdown()


def load_sim(rig, seed=7, pan=(15, 16, 17), **scene):
    here = {**rig.arm.scene_info(), **scene}
    row = {"index": 0, "sim": {"seed": seed}}
    name = f"set{len(list(rig.root.glob('*')))}"
    make_set(rig.root / name, [frames(pan)], source="sim", sim=here, episodes=[row])
    (found,) = [d for d in rig.worker.datasets() if d["name"] == name]
    rig.worker.load_replay(name, found["dataset_id"], 0)
    rig.until(lambda s: s.replay.dataset == name)
    return rig.snap().replay.id


def play_sim(rig, loaded):
    assert isinstance(rig.cmd(C.REPLAY_HOME, replay=loaded), Ack)
    rig.until(lambda s: s.state is State.IDLE and s.replay.at_start, timeout=8)
    assert isinstance(rig.cmd(C.REPLAY_START, replay=loaded), Ack)
    rig.until(lambda s: s.state is State.IDLE and s.replay.ended is not None)
    return rig.snap().replay


def test_each_replay_puts_the_cube_where_it_was(sim):
    rig = sim()
    loaded = load_sim(rig)
    for turn in range(1, 3):
        status = play_sim(rig, loaded)
        assert (status.ended, status.notes) == ("time", [])
        assert (rig.arm.scene_seed, rig.arm.scene_resets) == (7, turn)


def test_another_scene_or_gripper_or_place_is_said_and_played(sim):
    rig = sim("--seed-shift", "1")
    loaded = load_sim(rig, scene_id="other", gripper_turn=90)
    assert rig.snap().replay.notes == ["scene", "gripper"]
    status = play_sim(rig, loaded)
    assert status.ended == "time" and status.notes == ["scene", "gripper", "cube"]


def test_a_real_episode_moves_only_the_arm(sim):
    rig = sim()
    make_set(rig.root / "real", [frames([15, 16, 17])], source="real")
    (found,) = rig.worker.datasets()
    rig.worker.load_replay("real", found["dataset_id"], 0)
    rig.until(lambda s: s.replay.dataset == "real")
    assert rig.snap().replay.notes == ["no_objects"]
    assert play_sim(rig, rig.snap().replay.id).ended == "time"
    assert rig.arm.scene_resets == 0


def test_the_arm_waits_until_the_cube_is_there(sim, monkeypatch):
    monkeypatch.setattr(replay, "SCENE_WAIT_S", 0.5)
    rig = sim("--reset-delay", "30")
    status = play_sim(rig, load_sim(rig))
    assert status.ended == "problem" and "cube" in status.message


def test_a_lost_simulation_ends_it(sim):
    rig = sim()
    loaded = load_sim(rig, pan=np.linspace(15, 40, 150))
    rig.cmd(C.REPLAY_HOME, replay=loaded)
    rig.until(lambda s: s.state is State.IDLE and s.replay.at_start, timeout=8)
    rig.cmd(C.REPLAY_START, replay=loaded)
    rig.until(lambda s: s.job.phase == "playing")
    rig.arm._proc.kill()
    rig.until(lambda s: s.state in (State.ERROR, State.ESTOP))
    assert rig.snap().replay.ended in ("problem", "estop")


# ------------------------------------------------------------------ the web routes


@pytest.fixture
def web(rig, tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    jobs = JobManager(Store(tmp_path / "jobs"))
    monkeypatch.setattr(jobs, "_spawn", lambda record: None)
    runtime = AgentRuntime(rig.worker, safety=SafetyConfig())
    runtime.jobs = jobs
    app = create_app(runtime, sessions=None, jobs=jobs)
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def test_the_panel_loads_plays_and_unloads_an_episode(rig, web, monkeypatch):
    path = make_set(Path(rig.worker.device.datasets.write_root) / "set", [frames([15, 16, 17])])
    ask = {"dataset": "set", "dataset_id": dataset_id(path), "episode": 0}
    post = lambda body: web.post("/api/replay/load", json=body)  # noqa: E731
    answer = post(ask)
    assert answer.status_code == 200 and answer.json() == {"ok": True}
    assert rig.wait_for(lambda s: s.replay.dataset == "set")
    for body in ([], {}, {**ask, "path": "/"}, {**ask, "dataset": 3}, {**ask, "dataset_id": None}):
        assert post(body).status_code == 400
    refused = post({**ask, "episode": 5})
    assert refused.status_code == 400 and "no episode 6" in refused.json()["error"]
    assert post({**ask, "dataset_id": "0" * 64}).status_code == 409
    assert web.post("/api/replay/load", content="{").status_code == 400
    assert web.post("/api/replay/unload").status_code == 200
    assert rig.wait_for(lambda s: s.replay.id is None)
    monkeypatch.setattr(rig.worker.device.robot, "type", "so101_follower")
    refused = post(ask)
    assert refused.status_code == 409 and refused.json()["code"] == "unsupported"

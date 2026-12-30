"""The job behind ``armlab sim generate``: what it keeps, whatever ends it."""

from __future__ import annotations

import errno
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("mujoco")

from armlab import datasets_tools, recording  # noqa: E402
from armlab.assistant.scenes import EXAMPLE  # noqa: E402
from armlab.cli import main  # noqa: E402
from armlab.hw.base import JOINTS  # noqa: E402
from armlab.jobs import KINDS, Stopped, Store, lock_dataset, sim_generate  # noqa: E402
from armlab.recording import MockDataset, append_problem, list_datasets, read_sidecar  # noqa: E402
from armlab.sim import generate, scenebuild, scenefile  # noqa: E402

CAMERA = {"type": "sim", "path": "sim://gripper", "width": 64, "height": 48, "fps": 30}
ROBOT = {
    "type": "sim",
    "id": "sim-follower",
    "port": "sim://follower",
    "expected_voltage": [11.0, 13.5],
    "max_relative_target": 10.0,
}


def request(root: Path, **changes) -> dict:
    return {
        "name": "made",
        "write_root": str(root),
        "device": "sim",
        "scene": "pencil",
        "variation": "place",
        "gripper_turn": 270,
        "episodes": 3,
        "seed": 1000,
        "task": "put the pencil in the holder",
        "fps": 30,
        "robot": ROBOT,
        "cameras": {"front": CAMERA},
        "record": {},
        "joint_margin_deg": 3.0,
        "port": 1,
        **changes,
    }


class Context:
    def __init__(self) -> None:
        self.asked = threading.Event()
        self.phases: list[str] = []
        self.lines: list[str] = []

    def stop_when_asked(self) -> threading.Event:
        return self.asked

    def progress(self, fraction, phase) -> None:
        self.phases.append(phase)

    def log(self, line) -> None:
        self.lines.append(line)


@pytest.fixture
def ctx():
    return Context()


@pytest.fixture
def fake(monkeypatch):
    """A generator without physics (seeds in ``bad`` are refused) and a dataset without video."""
    settings = SimpleNamespace(
        bad={}, made=[], ds=None, on_save=lambda n: None, connected=[], drawn=[]
    )

    class Maker:
        def __init__(self, *, between, **options) -> None:
            self.between, self.options = between, options

        def take(self, seed):
            self.between()
            if settings.bad.get(seed) == "task":
                raise generate.Rejected("task", "missed")
            if settings.bad.get(seed) == "plan":
                raise generate.Rejected("plan", 'The arm does not reach "cube".')
            settings.made.append(seed)
            rows = np.full((4, len(JOINTS)), seed, dtype=np.float32)
            settings.options = self.options
            place = (0.2, -0.05)
            return generate.Take(seed, seed + 5, {"start": {}}, rows, rows, np.zeros((4, 1)), place)

        def draw(self, pose, *, camera, size):
            settings.drawn.append(camera)
            return np.zeros((size[1], size[0], 3), dtype=np.uint8)

        def pictures(self, take):
            for n in range(4):
                if n == 2 and settings.bad.get(take.seed) == "picture":
                    raise generate.Rejected("picture", "black")
                yield np.zeros((48, 64, 3), dtype=np.uint8)

        def keep(self, take): ...
        def close(self): ...

    class Files(MockDataset):
        save_delay_s = 0

        def save_episode(self):
            settings.on_save(len(self.episode_lengths))
            super().save_episode()

    def open_dataset(params, path):
        settings.ds = Files(path, "local/x", params["task"], params["fps"])
        return settings.ds

    monkeypatch.setattr(generate, "Generator", Maker)
    monkeypatch.setattr(sim_generate, "open_dataset", open_dataset)
    monkeypatch.setattr(
        sim_generate,
        "arm_connected",
        lambda port: bool(settings.connected and settings.connected.pop()),
    )
    monkeypatch.setattr(sim_generate, "WAIT_S", 0.01)
    monkeypatch.setattr(sim_generate, "LOOK_S", 0.0)
    return settings


def stopped(params, ctx) -> Stopped:
    with pytest.raises(Stopped) as found:
        sim_generate.run(params, ctx)
    return found.value


# ---------------------------------------------------------------- the record


def test_what_is_kept_of_every_episode(fake, ctx, tmp_path):
    fake.bad = {1001: "task", 1002: "picture"}
    result = sim_generate.run(request(tmp_path), ctx)
    assert result["episodes"] == 3 and result["tries"] == 5
    assert result["refused"] == {"task": 1, "picture": 1}
    assert "3 of 3 episodes, 5 tries, 60% kept" in result["message"]
    assert "picture check 1" in result["message"]
    side = read_sidecar(tmp_path / "made")
    assert side["source"] == "sim" and side["recording_status"] == "complete"
    sim = side["sim"]
    assert sim["method"] == "scripted" and sim["variation"] == "place"
    assert sim["scene"] == "pencil" and sim["gripper_turn"] == 270 and sim["mujoco"]
    assert side["calibration"] == {"follower": sim["scene_id"]}
    assert side["generated"] == {"seed": 1000, "tries": 5, "refused": result["refused"]}
    rows = side["episodes"]
    assert [r["index"] for r in rows] == [0, 1, 2]
    assert [r["sim"]["episode_seed"] for r in rows] == [1000, 1003, 1004]
    assert [r["sim"]["seed"] for r in rows] == [1005, 1008, 1009]  # what a replay needs
    assert all(r["source"] == "sim" and r["sim"]["success"] for r in rows)
    assert all(r["sim"]["start_at"] == [0.2, -0.05] for r in rows)
    assert fake.ds.episode_lengths == [4, 4, 4]  # nothing of the refused picture
    [row] = list_datasets(tmp_path, [])
    assert row["source"] == "sim" and row["recording_status"] == "complete"


def test_recordings_are_not_added_to_a_generated_dataset(fake, ctx, tmp_path):
    sim_generate.run(request(tmp_path), ctx)
    side = read_sidecar(tmp_path / "made")
    sim = {k: side["sim"][k] for k in ("scene_id", "mujoco", "gripper_turn")}
    problem = append_problem(
        tmp_path / "made", 30, {"follower": sim["scene_id"]}, source="sim", sim=sim
    )
    assert problem is not None and "generated" in problem


# ---------------------------------------------------------------- a scene of the user

OWN = scenefile.validate(EXAMPLE)


def own_request(root: Path, **changes) -> dict:
    more = {"scene": "desk", "file": scenefile.content(OWN), "task": OWN.task.text}
    return request(root, **{**more, **changes})


def test_a_dataset_says_in_which_scene_of_the_user_it_was_made(fake, ctx, tmp_path):
    table = {**CAMERA, "path": "sim://scene"}
    area = {"x": [0.18, 0.2], "y": [-0.05, 0.0]}
    cameras = {"front": CAMERA, "side": table}
    sim_generate.run(own_request(tmp_path, cameras=cameras, area=area), ctx)
    assert fake.options["file"] == OWN and fake.options["scene"] == "desk"
    assert fake.options["area"] == ((0.18, 0.2), (-0.05, 0.0))
    assert set(fake.drawn) == {scenebuild.SCENE_CAMERA}, "the camera over the table of such a scene"
    side = read_sidecar(tmp_path / "made")
    sim = side["sim"]
    assert sim["file"] == scenefile.content(OWN) and sim["method"] == "planned"
    assert sim["scene"] == "desk" and side["calibration"] == {"follower": sim["scene_id"]}
    assert side["generated"]["area"] == area


def test_it_can_be_merged_with_recordings_of_the_same_scene(fake, ctx, tmp_path):
    from armlab import datasetmerge

    sim_generate.run(own_request(tmp_path), ctx)
    made = read_sidecar(tmp_path / "made")["sim"]
    recorded = {
        "scene": "desk",
        "scene_id": scenebuild.setup("desk", OWN).scene_id(),
        "file": scenefile.content(OWN),
    }
    assert datasetmerge._look(made) == datasetmerge._look(recorded)
    assert datasetmerge._versions({"sim": made}) == datasetmerge._versions({"sim": recorded})


def test_a_task_that_cannot_be_done_ends_soon(fake, ctx, tmp_path):
    fake.bad = {seed: "plan" for seed in range(1000, 1400)}
    end = stopped(own_request(tmp_path, episodes=100), ctx)
    assert end.state == "failed" and end.result["tries"] == sim_generate.HOPELESS == 20
    assert 'The arm does not reach "cube".' in str(end)


def test_only_tries_in_a_row_are_hopeless(fake, ctx, tmp_path):
    fake.bad = {seed: "plan" for seed in range(1000, 1400) if seed % 15}
    end = stopped(own_request(tmp_path, episodes=100), ctx)
    assert end.result["tries"] == 300 and end.result["episodes"] == 20


def test_a_few_episodes_do_not_fail_by_bad_luck(fake, ctx, tmp_path):
    fake.bad = {seed: "plan" for seed in range(1000, 1010)}
    end = sim_generate.run(own_request(tmp_path, episodes=1), ctx)
    assert (end["episodes"], end["tries"]) == (1, 11)


def test_no_try_of_a_few_episodes_reaches_the_places_of_exams(device):
    last = sim_generate.EXAM_FROM - sim_generate.HOPELESS
    assert asked(device, episodes=1, seed=last)["seed"] == last
    with pytest.raises(ValueError, match="seed"):
        asked(device, episodes=1, seed=last + 1)


# ---------------------------------------------------------------- what a job is asked to do


@pytest.fixture
def device(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    from armlab import config, paths

    monkeypatch.setattr("armlab.hw.lerobot_compat.installed_version", lambda: "0.7.1")
    return config.selected_device(paths.resolve_device("sim").path, sim=True)


def asked(device, **changes):
    values = {
        "name": "made",
        "scene": "desk",
        "file": OWN,
        "episodes": 5,
        "variation": "all",
        "seed": 3,
        "gripper_turn": 90,
        "port": 8000,
    }
    return sim_generate.request(device, **{**values, **changes})


def test_the_job_keeps_the_scene_as_it_was(device):
    params = asked(device, area=generate.Area((0.18, 0.2), (-0.05, 0.0)))
    assert json.loads(json.dumps(params)) == params
    assert params["file"] == scenefile.content(OWN) and params["task"] == OWN.task.text
    assert params["area"] == {"x": [0.18, 0.2], "y": [-0.05, 0.0]}
    assert params["episodes"] == 5 and params["gripper_turn"] == 90 and params["port"] == 8000


def test_a_built_in_scene_has_its_own_task_text(device):
    params = asked(device, scene="cube", file=None)
    assert params["file"] is None and params["task"] == sim_generate.TASKS["cube"]
    assert asked(device, scene="cube", file=None, task="tidy up")["task"] == "tidy up"


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"name": "Bad Name"}, "dataset name"),
        ({"episodes": 0}, "from 1 to 500"),
        ({"episodes": 501}, "from 1 to 500"),
        ({"seed": -1}, "seed"),
        ({"seed": 2_000_000_000 - 10}, "seed"),
        ({"task": "something else"}, "the scene says"),
        ({"variation": "much"}, "variation"),
        ({"gripper_turn": 45}, "gripper"),
        ({"area": generate.Area((0.0, 0.9), (-0.05, 0.0))}, "start area"),
        ({"scene": "cube", "file": None, "area": generate.Area((0, 1), (0, 1))}, "area"),
    ],
)
def test_what_cannot_be_made_is_refused_before_a_job_is(device, changes, why):
    with pytest.raises(ValueError, match=why):
        asked(device, **changes)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda d: d.cameras.clear(), "no camera"),
        (lambda d: setattr(d.cameras["front"], "path", "sim://scene"), "sim://gripper"),
        (lambda d: setattr(d.loop, "record_hz", 20), "record_hz 30"),
    ],
)
def test_the_device_must_fit(device, change, why):
    device = device.model_copy(deep=True)
    change(device)
    with pytest.raises(ValueError, match=why):
        asked(device)


# ---------------------------------------------------------------- ends


def test_too_many_refusals_end_the_job_with_what_there_is(fake, ctx, tmp_path):
    fake.bad = {seed: "task" for seed in range(1001, 1100)}
    end = stopped(request(tmp_path), ctx)
    assert end.state == "failed" and "Not finished" in str(end)
    assert "1 of 3 episodes, 20 tries" in str(end)
    assert read_sidecar(tmp_path / "made")["recording_status"] == "complete"


def test_nothing_usable_leaves_no_folder(fake, ctx, tmp_path):
    fake.bad = {seed: "picture" for seed in range(1000, 1100)}
    assert "0 of 3 episodes" in str(stopped(request(tmp_path), ctx))
    assert not (tmp_path / "made").exists()


def test_cancelling_keeps_the_saved_episodes(fake, ctx, tmp_path):
    fake.on_save = lambda n: ctx.asked.set() if n == 1 else None
    end = stopped(request(tmp_path, episodes=10), ctx)
    assert end.state == "cancelled" and "2 of 10 episodes" in str(end)
    side = read_sidecar(tmp_path / "made")
    assert side["recording_status"] == "complete" and side["episodes_saved"] == 2


def test_a_full_disk_keeps_the_saved_episodes(fake, ctx, tmp_path):
    def full(n):
        if n == 2:
            raise OSError(errno.ENOSPC, "No space left on device")

    fake.on_save = full
    end = stopped(request(tmp_path, episodes=10), ctx)
    assert end.state == "failed" and "No space left on device" in str(end)
    side = read_sidecar(tmp_path / "made")
    assert side["recording_status"] == "repaired" and side["episodes_saved"] == 2
    assert len(side["episodes"]) == 2


def test_recovered_episode_keeps_its_metadata_row(fake, ctx, tmp_path, monkeypatch):
    class PersistFailsAfterWrite(MockDataset):
        save_delay_s = 0

        def save_episode(self):
            super().save_episode()
            if len(self.episode_lengths) == 2:
                raise OSError("persist failed after episode was written")

    def open_dataset(params, path):
        fake.ds = PersistFailsAfterWrite(path, "local/x", params["task"], params["fps"])
        return fake.ds

    monkeypatch.setattr(sim_generate, "open_dataset", open_dataset)
    end = stopped(request(tmp_path, episodes=3), ctx)
    assert end.state == "failed" and end.result["episodes"] == 2
    side = read_sidecar(tmp_path / "made")
    assert side["recording_status"] == "repaired" and side["episodes_saved"] == 2
    assert [r["index"] for r in side["episodes"]] == [0, 1]
    assert [r["sim"]["episode_seed"] for r in side["episodes"]] == [1000, 1001]
    assert side["episodes"][1]["sim"]["start_at"] == [0.2, -0.05]


def test_failed_save_without_recovered_episode_adds_no_metadata_row(
    fake, ctx, tmp_path, monkeypatch
):
    class FailsBeforeWrite(MockDataset):
        save_delay_s = 0

        def save_episode(self):
            if len(self.episode_lengths) == 1:
                raise OSError("disk error before episode was written")
            super().save_episode()

    def open_dataset(params, path):
        fake.ds = FailsBeforeWrite(path, "local/x", params["task"], params["fps"])
        return fake.ds

    monkeypatch.setattr(sim_generate, "open_dataset", open_dataset)
    end = stopped(request(tmp_path, episodes=3), ctx)
    assert end.state == "failed" and end.result["episodes"] == 1
    side = read_sidecar(tmp_path / "made")
    assert side["recording_status"] == "repaired" and side["episodes_saved"] == 1
    assert [r["index"] for r in side["episodes"]] == [0]
    assert [r["sim"]["episode_seed"] for r in side["episodes"]] == [1000]


def test_it_stops_before_the_disk_is_full(fake, ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "free_bytes", lambda folder: 10_000)
    end = stopped(request(tmp_path), ctx)
    assert end.state == "failed" and "not enough disk space" in str(end)


def test_it_waits_while_an_arm_is_connected(fake, ctx, tmp_path):
    fake.connected = [True, True, False]
    fake.connected.reverse()
    sim_generate.run(request(tmp_path), ctx)
    assert ctx.phases.count(sim_generate.CONNECTED) == 2


def test_cancelling_works_while_it_waits(fake, ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(sim_generate, "arm_connected", lambda port: True)
    threading.Timer(0.1, ctx.asked.set).start()
    assert stopped(request(tmp_path), ctx).state == "cancelled"


@pytest.mark.parametrize(
    ("status", "agent", "connected"),
    [
        (None, None, False),
        (None, {"port": 5}, True),  # it runs but does not answer
        ({"state": "DISCONNECTED"}, {"port": 5}, False),
        ({"state": "IDLE"}, None, True),
        ({"state": "RECORDING"}, {"port": 5}, True),
        ({"detail": "something else on this port"}, None, False),
    ],
)
def test_when_an_arm_counts_as_connected(monkeypatch, status, agent, connected):
    from armlab.cli import daemon

    monkeypatch.setattr(daemon, "_read_pid", lambda: agent)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout: status)
    assert sim_generate.arm_connected(8000) is connected


# ---------------------------------------------------------------- existing folders


def test_an_existing_name_is_never_written_over(fake, ctx, tmp_path):
    sim_generate.run(request(tmp_path), ctx)
    before = {p: p.read_bytes() for p in (tmp_path / "made").rglob("*") if p.is_file()}
    with pytest.raises(ValueError):
        sim_generate.run(request(tmp_path), ctx)
    assert before == {p: p.read_bytes() for p in (tmp_path / "made").rglob("*") if p.is_file()}


def test_only_its_own_empty_leftover_is_removed(tmp_path):
    def folder(name, side, episodes=0):
        path = tmp_path / name
        (path / "meta").mkdir(parents=True)
        (path / "images").mkdir()
        (path / "images" / "frame.png").write_bytes(b"x")
        (path / "meta/info.json").write_text(json.dumps({"total_episodes": episodes}))
        (path / "meta/armlab.json").write_text(json.dumps(side))
        return path

    mine = {"generated": {}, "recording_status": "in_progress", "episodes_saved": 0}
    left = folder("left", mine)
    keep = [
        folder("recorded", {k: v for k, v in mine.items() if k != "generated"}),
        folder("saved", {**mine, "episodes_saved": 1}, 1),
        folder("counted", mine, 1),
        folder("closed", {**mine, "recording_status": "complete"}),
    ]
    for path in (left, *keep, tmp_path / "missing"):
        sim_generate.clear_leftover(path)
    assert not left.exists() and all(path.is_dir() for path in keep)


# ---------------------------------------------------------------- the real thing


@pytest.fixture
def lerobot():
    from armlab.hw import lerobot_compat

    if problem := lerobot_compat.problem(lerobot_compat.installed_version()):
        pytest.skip(problem)


def test_a_real_dataset_is_valid_and_can_be_replayed(lerobot, ctx, tmp_path, monkeypatch):
    from armlab import replay

    monkeypatch.setattr(sim_generate, "arm_connected", lambda port: False)
    result = sim_generate.run(request(tmp_path, episodes=2, variation="all"), ctx)
    path = tmp_path / "made"
    assert result["episodes"] == 2
    report = datasets_tools.validate(path)
    assert report.ok and report.episodes == 2 and not report.warnings, report
    info = json.loads((path / "meta/info.json").read_text())
    assert info["fps"] == 30 and info["features"]["observation.images.front"]["shape"] == [
        48,
        64,
        3,
    ]
    first = replay.load(path, 0)
    assert first.source == "sim" and first.gripper_turn == 270
    assert first.seed == read_sidecar(path)["episodes"][0]["sim"]["seed"]
    assert "scene" not in info["features"] and set(info["features"]) == {
        "action", "observation.state", "observation.images.front", "timestamp", "frame_index",
        "episode_index", "index", "task_index",
    }  # nothing tells the model where the pencil is  # fmt: skip


def test_a_real_dataset_of_a_scene_of_the_user(lerobot, ctx, tmp_path, monkeypatch):
    from armlab import replay

    monkeypatch.setattr(sim_generate, "arm_connected", lambda port: False)
    table = {**CAMERA, "path": "sim://scene", "width": 96, "height": 64}
    params = own_request(tmp_path, episodes=1, variation="all", gripper_turn=0)
    sim_generate.run({**params, "cameras": {"front": CAMERA, "side": table}}, ctx)
    path = tmp_path / "made"
    report = datasets_tools.validate(path)
    assert report.ok and report.episodes == 1 and not report.warnings, report
    first, sim = replay.load(path, 0), read_sidecar(path)["episodes"][0]["sim"]
    assert first.seed == sim["seed"] and first.scene_id == read_sidecar(path)["sim"]["scene_id"]
    assert sim["start_at"] == pytest.approx(
        scenebuild.places(OWN, sim["seed"])["cube"][:2], abs=0.003
    )


def test_every_camera_is_in_a_generated_dataset(lerobot, ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(sim_generate, "arm_connected", lambda port: False)
    drawn = []
    draw = generate.Generator.draw

    def spy(self, pose, *, camera=generate.CAMERA, size=None):
        drawn.append((camera, size))
        return draw(self, pose, camera=camera, size=size)

    monkeypatch.setattr(generate.Generator, "draw", spy)
    table = {**CAMERA, "path": "sim://scene", "width": 96, "height": 64}
    cameras = {"front": table, "wrist": CAMERA}  # the first one is not the one on the gripper
    sim_generate.run(request(tmp_path, episodes=1, cameras=cameras), ctx)
    report = datasets_tools.validate(tmp_path / "made")
    assert report.ok and not report.warnings, report
    features = json.loads((tmp_path / "made/meta/info.json").read_text())["features"]
    assert features["observation.images.front"]["shape"] == [64, 96, 3]
    assert features["observation.images.wrist"]["shape"] == [48, 64, 3]
    assert ("behind", (96, 64)) in drawn


@pytest.mark.skipif(os.name == "nt", reason="a kill that cannot be caught")
def test_a_killed_run_can_be_repaired(lerobot, tmp_path, monkeypatch):
    """After the first episode is saved, in the middle of the second."""
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    store = Store()
    record = store.new("sim_generate", "made", request(tmp_path / "sets", episodes=20))
    child = subprocess.Popen(
        [sys.executable, "-m", "armlab.jobs.runner", record["id"], str(store.folder)]
    )
    path = tmp_path / "sets" / "made"
    try:
        end = time.monotonic() + 90
        while read_sidecar(path).get("episodes_saved", 0) < 1:
            assert child.poll() is None and time.monotonic() < end, store.log_tail(record["id"])
            time.sleep(0.05)
        time.sleep(0.3)
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(10)
    [row] = list_datasets(tmp_path / "sets", [])
    assert row["recording_status"] == "incomplete"
    kept = read_sidecar(path)["episodes_saved"]
    assert datasets_tools.repair(path).usable
    report = datasets_tools.validate(path)
    assert report.ok and report.episodes >= kept >= 1


def test_a_running_job_is_cancelled_through_its_runner(lerobot, tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    store = Store()
    record = store.new("sim_generate", "made", request(tmp_path / "sets", episodes=20))
    child = subprocess.Popen(
        [sys.executable, "-m", "armlab.jobs.runner", record["id"], str(store.folder)]
    )
    path = tmp_path / "sets" / "made"
    try:
        end = time.monotonic() + 90
        while read_sidecar(path).get("episodes_saved", 0) < 1:
            assert child.poll() is None and time.monotonic() < end, store.log_tail(record["id"])
            time.sleep(0.05)
        store.request_cancel(record["id"])
        assert child.wait(60) == 0
    finally:
        if child.poll() is None:
            child.kill()
    record = store.get(record["id"])
    assert record["state"] == "cancelled" and "of 20 episodes" in record["message"]
    side = read_sidecar(path)
    assert side["recording_status"] == "complete" and side["validation"]["ok"]


# ---------------------------------------------------------------- the command


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    from armlab.cli import daemon

    status = SimpleNamespace(now=None)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=2.0: status.now)
    # The job has a stand-in here: whether LeRobot is in this environment does not matter.
    monkeypatch.setattr("armlab.hw.lerobot_compat.installed_version", lambda: "0.7.1")
    return status


def command(*more) -> list[str]:
    return ["sim", "generate", "--device", "sim", "--name", "made", "--episodes", "2", *more]


def test_the_command_refuses_a_connected_arm_and_a_recording(home, capsys):
    home.now = {"type": "status", "state": "IDLE"}
    assert main(command()) == 2
    assert "disconnect the arm first" in capsys.readouterr().err
    home.now = {"type": "status", "state": "RECORDING", "job": {"dataset": "x"}}
    assert main(command()) == 2
    assert "finish the recording first" in capsys.readouterr().err
    assert Store().list() == []


@pytest.mark.parametrize(
    "more", [["--episodes", "0"], ["--episodes", "501"], ["--seed", "-1"], ["--name", "Bad Name"]]
)
def test_the_command_refuses_bad_values(home, more, capsys):
    try:
        code = main(command(*more))
    except SystemExit as exc:  # argparse
        code = exc.code
    assert code == 2 and Store().list() == []


def test_the_command_refuses_a_taken_or_locked_name(home, tmp_path, capsys):
    taken = tmp_path / "data/datasets/made"
    with lock_dataset(taken):
        assert main(command()) == 2
    assert "another job" in capsys.readouterr().err
    taken.mkdir(parents=True)
    assert main(command()) == 2
    assert Store().list() == []


def test_the_command_says_what_is_missing(home, monkeypatch, capsys):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: False)
    assert main(command()) == 2
    assert config.SIM_INSTALL in capsys.readouterr().err


def test_the_command_runs_the_job_and_shows_how_it_ended(home, monkeypatch, capsys):
    """With a stand-in for the job's process: the record is what the panel's Activity shows."""
    from armlab.jobs.manager import JobManager

    def spawn(self, record):
        record.update(state="failed", message="Not finished: 1 of 2 episodes")
        self.store.write(record)

    monkeypatch.setattr(JobManager, "_spawn", spawn)
    assert main(command("--seed", "7", "--gripper-turn", "270")) == 1
    said = capsys.readouterr()
    assert "Not finished: 1 of 2 episodes" in said.out + said.err
    [record] = Store().list()
    params = record["params"]
    assert record["kind"] == "sim_generate" and record["dataset"] == "made"
    assert params["seed"] == 7 and params["gripper_turn"] == 270
    assert params["scene"] == "pencil" and params["variation"] == "all" and params["fps"] == 30
    assert "sim_generate" in KINDS


def test_the_command_takes_a_scene_of_the_user(home, monkeypatch, capsys):
    from armlab.jobs.manager import JobManager
    from armlab.sim.scenestore import SceneStore

    def spawn(self, record):
        record.update(state="done", message="ok")
        self.store.write(record)

    monkeypatch.setattr(JobManager, "_spawn", spawn)
    assert main(command("--scene", "desk")) == 2
    assert "desk" in capsys.readouterr().err and Store().list() == []
    SceneStore().save("desk", OWN, None)
    assert main(command("--scene", "desk", "--task", "tidy up")) == 2
    assert "the scene says what the task is" in capsys.readouterr().err
    assert main(command("--scene", "desk")) == 0
    [record] = Store().list()
    assert record["params"]["file"] == scenefile.content(OWN)
    assert record["params"]["task"] == OWN.task.text


def test_the_command_says_which_gripper_turn_it_uses(home, monkeypatch, capsys):
    from armlab.jobs.manager import JobManager

    def spawn(self, record):
        record.update(state="done", message="ok")
        self.store.write(record)

    monkeypatch.setattr(JobManager, "_spawn", spawn)
    assert main(command()) == 0
    assert "no saved gripper turn: using 0 degrees" in capsys.readouterr().out


def test_the_command_needs_no_device_file(home, capsys):
    """A computer without arms has none, and the simulated one is there."""
    home.now = {"type": "status", "state": "IDLE"}
    assert main(["sim", "generate", "--name", "made", "--episodes", "2"]) == 2
    assert "disconnect the arm first" in capsys.readouterr().err


def test_seed_help_distinguishes_built_in_scenes(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["sim", "generate", "--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out.lower()
    assert "built-in" in help_text

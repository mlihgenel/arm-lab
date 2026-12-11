"""Saved episodes survive a dying process, with the real LeRobot writer (both lines).

``os._exit`` stands in for SIGKILL or a power cut: no destructor runs, so nothing gets a chance
to write a parquet footer. It behaves the same on Windows.
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from armlab.datasets_tools import INFO_COPY, TRASH, repair, validate
from armlab.recording import LeRobotDatasetBackend, new_sidecar, write_sidecar

pytest.importorskip("lerobot")

SHAPE = (32, 48, 3)
FRAMES = 4


def make_backend(path: Path, *, append: bool = False, shape=SHAPE) -> LeRobotDatasetBackend:
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": shape},
        cameras={"front": object()},
    )
    backend = LeRobotDatasetBackend(
        robot,
        path,
        "local/durable",
        "synthetic frames",
        30,
        vcodec="h264",
        batch_encoding_size=1,
        image_writer_threads_per_camera=1,
        append=append,
    )
    if not append:
        write_sidecar(path, new_sidecar("synthetic frames", "mock", {}, {}))
    return backend


def record(backend: LeRobotDatasetBackend, episode: int) -> None:
    for i in range(FRAMES):
        image = np.full(SHAPE, 40 + 60 * episode, dtype=np.uint8)
        backend.add_frame({"joint.pos": float(i), "front": image}, {"joint": float(episode)})


def set_saved(path: Path, episodes: int) -> None:
    """The worker keeps this count in the sidecar; these tests drive the writer directly."""
    sidecar = json.loads((path / "meta/armlab.json").read_text())
    sidecar.update(episodes_saved=episodes, recording_status="complete")
    write_sidecar(path, sidecar)


def check(path: Path, episodes: int) -> None:
    """LeRobot loads the dataset and every frame belongs to the right episode."""
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = LeRobotDataset("local/durable", root=path, video_backend="pyav")
    assert dataset.num_episodes == episodes
    assert len(dataset) == episodes * FRAMES
    for index in range(len(dataset)):
        row = dataset[index]
        episode = index // FRAMES
        assert row["episode_index"].item() == episode
        assert row["index"].item() == index
        assert row["action"].item() == episode
        brightness = row["observation.images.front"].mean().item() * 255
        assert abs(brightness - (40 + 60 * episode)) < 15
    info = json.loads((path / "meta/info.json").read_text())
    assert info["total_episodes"] == episodes and info["total_frames"] == episodes * FRAMES
    assert info["data_files_size_in_mb"] == 100 and info["video_files_size_in_mb"] == 200


def crash(path: Path, when: str) -> None:
    """Record three episodes in another process, then kill it at ``when`` during the fourth."""
    script = textwrap.dedent(
        f"""
        import os, sys
        from pathlib import Path
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        import test_lerobot_durability as t
        from armlab.hw import lerobot_compat

        backend = t.make_backend(Path({str(path)!r}))
        for episode in range(3):
            t.record(backend, episode)
            backend.save_episode()
        t.record(backend, 3)
        when = {when!r}
        die = lambda *a, **k: os._exit(7)
        if when == "recording":
            die()
        if when == "before-metadata":  # data and video written, episode not yet counted
            backend.ds.meta.save_episode = die
        if when == "before-footer":  # counted in info.json, metadata footer missing
            lerobot_compat.close_episode_files = die
        backend.save_episode()
        """
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert result.returncode == 7, result.stderr


def test_every_saved_episode_is_loadable_before_the_session_ends(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(3):
        record(backend, episode)
        backend.save_episode()
        assert (path / INFO_COPY).is_file()
        report = repair(path, dry_run=True)  # reads every file from disk
        assert report.kept == episode + 1 and report.lost == 0 and not report.moved
    assert len(list(path.glob("data/*/*.parquet"))) == 3
    assert len(list(path.glob("videos/*/*/*.mp4"))) == 3
    backend.close()
    check(path, 3)


@pytest.mark.parametrize("when", ["recording", "before-metadata", "before-footer"])
def test_repair_keeps_the_saved_episodes_after_a_crash(tmp_path, when):
    path = tmp_path / "durable"
    crash(path, when)
    stats_before = (path / "meta/stats.json").read_text()

    preview = repair(path, dry_run=True)
    assert preview.status == "repaired" and preview.kept == 3
    assert (path / "meta/stats.json").read_text() == stats_before
    assert not (path / TRASH).exists()

    report = repair(path)
    assert report.status == "repaired" and report.kept == 3
    assert report.lost == (1 if when == "before-footer" else 0)
    if when != "recording":
        assert any(name.startswith("videos/") for name in report.moved)
    check(path, 3)
    stats = json.loads((path / "meta/stats.json").read_text())
    assert stats["action"]["max"] == [2.0] and stats["action"]["count"] == [3 * FRAMES]
    sidecar = json.loads((path / "meta/armlab.json").read_text())
    assert sidecar["recording_status"] == "repaired" and sidecar["episodes_saved"] == 3
    assert repair(path).status == "ok"  # running it again changes nothing


def test_a_failed_save_is_cleaned_up(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(2):
        record(backend, episode)
        backend.save_episode()
    record(backend, 2)

    def full_disk(*args, **kwargs):
        raise OSError("No space left on device")

    backend.ds.meta.save_episode = full_disk
    with pytest.raises(OSError):
        backend.save_episode()
    backend.close()
    assert backend.recover() == 2
    check(path, 2)


def test_a_damaged_info_file_is_restored_from_the_copy(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    backend.save_episode()
    backend.close()
    (path / "meta/info.json").write_text('{"codebase_ver')  # cut off by a power loss
    assert repair(path).status == "repaired"
    check(path, 1)


def test_a_gap_in_the_middle_is_left_for_a_human(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(3):
        record(backend, episode)
        backend.save_episode()
    backend.close()
    videos = sorted(path.glob("videos/*/*/*.mp4"))
    videos[1].write_bytes(b"")
    report = repair(path)
    assert report.status == "manual" and not report.moved
    assert not (path / TRASH).exists() and len(list(path.glob("videos/*/*/*.mp4"))) == 3


def test_nothing_is_touched_when_no_episode_is_complete(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    backend.ds.save_episode()  # LeRobot alone: the footers are only written by finalize()
    before = sorted(p.relative_to(path).as_posix() for p in path.rglob("*"))
    assert repair(path).status == "empty"
    assert sorted(p.relative_to(path).as_posix() for p in path.rglob("*")) == before
    backend.close()


def test_validate_accepts_good_datasets(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(2):
        record(backend, episode)
        backend.save_episode()
    backend.close()
    set_saved(path, 2)
    report = validate(path)
    assert report.ok and report.episodes == 2, report.problems
    assert json.loads((path / "meta/armlab.json").read_text())["validation"]["ok"] is True


def test_validate_accepts_a_dataset_with_shared_files(tmp_path):
    """LeRobot's normal layout (and arm-lab's before one file per episode)."""
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(3):
        record(backend, episode)
        backend.ds.save_episode()
    backend.close()
    assert len(list(path.glob("videos/*/*/*.mp4"))) == 1
    set_saved(path, 3)
    report = validate(path)
    assert report.ok, report.problems


def test_validate_finds_missing_and_surplus_video_and_bad_numbers(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(2):
        record(backend, episode)
        backend.save_episode()
    backend.add_frame(
        {"joint.pos": float("nan"), "front": np.zeros(SHAPE, dtype=np.uint8)}, {"joint": 0.0}
    )
    backend.save_episode()
    backend.close()
    videos = sorted(path.glob("videos/*/*/*.mp4"))
    videos[0].write_bytes(videos[0].read_bytes()[:200])  # cut off
    videos[1].write_bytes(videos[2].read_bytes())  # 1 frame instead of 4 ...
    report = validate(path)
    text = " | ".join(report.problems)
    assert "episode 0: data or video is missing" in text
    assert "episode 1: data or video is missing" in text
    assert "NaN" in text
    stored = json.loads((path / "meta/armlab.json").read_text())["validation"]
    assert stored["ok"] is False and stored["problems"] == report.problems


def test_validate_finds_surplus_video_frames(tmp_path):
    """The signature of the old re-record bug: more video frames than the episode has."""
    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    record(backend, 0)  # 8 frames
    backend.save_episode()
    record(backend, 1)
    backend.save_episode()
    backend.close()
    videos = sorted(path.glob("videos/*/*/*.mp4"))
    videos[1].write_bytes(videos[0].read_bytes())  # 8 frames for a 4-frame episode
    problems = validate(path).problems
    assert any("has 8 frames, expected 4" in p for p in problems), problems


def test_a_frame_that_was_not_written_fails_the_save(tmp_path):
    from armlab.hw import lerobot_compat

    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    backend.save_episode()
    record(backend, 1)
    lerobot_compat.episode_writer(backend.ds)._wait_image_writer()
    next(path.glob("images/**/frame-*")).unlink()
    with pytest.raises(OSError, match="1 camera frame"):
        backend.save_episode()
    backend.close()
    assert backend.recover() == 1
    check(path, 1)


@pytest.mark.parametrize("shared_files", [False, True], ids=["per-episode", "shared-files"])
def test_more_episodes_can_be_added_to_a_closed_dataset(tmp_path, shared_files):
    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(2):
        record(backend, episode)
        # shared files: how datasets recorded before one-file-per-episode look
        backend.ds.save_episode() if shared_files else backend.save_episode()
    backend.close()
    set_saved(path, 2)

    for episode in (2, 3):  # two sessions of one episode each
        more = make_backend(path, append=True)
        record(more, episode)
        more.save_episode()
        more.close()
        set_saved(path, episode + 1)
        assert validate(path).ok, validate(path).problems
    check(path, 4)


def test_adding_frames_of_another_resolution_is_refused(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    backend.save_episode()
    backend.close()
    set_saved(path, 1)
    with pytest.raises(ValueError, match="observation.images.front differs"):
        make_backend(path, append=True, shape=(64, 96, 3))
    check(path, 1)


class _Ctx:
    def progress(self, fraction, phase):
        pass

    def log(self, line):
        pass


def test_episodes_can_be_deleted(tmp_path):
    from armlab.jobs import delete_episodes

    path = tmp_path / "durable"
    backend = make_backend(path)
    for episode in range(3):
        record(backend, episode)
        backend.save_episode()
    backend.close()
    set_saved(path, 3)
    side = json.loads((path / "meta/armlab.json").read_text())
    side["episodes"] = [{"index": i, "frames": 4, "timing_ok": i != 2} for i in range(3)]
    write_sidecar(path, side)

    with pytest.raises(RuntimeError, match="at least one must remain"):
        delete_episodes.run({"path": str(path), "episodes": [0, 1, 2]}, _Ctx())
    result = delete_episodes.run({"path": str(path), "episodes": [0]}, _Ctx())
    assert result["episodes"] == 2
    assert (tmp_path / ".trash" / result["original"] / "meta/info.json").is_file()
    assert not (tmp_path / ".edit-durable").exists()

    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = LeRobotDataset("local/durable", root=path, video_backend="pyav")
    assert dataset.num_episodes == 2 and len(dataset) == 2 * FRAMES
    assert [dataset[i]["action"].item() for i in (0, FRAMES)] == [1.0, 2.0]
    assert [dataset[i]["episode_index"].item() for i in (0, FRAMES)] == [0, 1]
    after = json.loads((path / "meta/armlab.json").read_text())
    assert [(e["index"], e["timing_ok"]) for e in after["episodes"]] == [(0, True), (1, False)]
    assert after["edits"] == [{"op": "delete_episodes", "episodes": [0]}]
    assert validate(path).ok

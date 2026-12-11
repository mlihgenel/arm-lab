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

from armlab.datasets_tools import INFO_COPY, TRASH, repair
from armlab.recording import LeRobotDatasetBackend, new_sidecar, write_sidecar

pytest.importorskip("lerobot")

SHAPE = (32, 48, 3)
FRAMES = 4


def make_backend(path: Path) -> LeRobotDatasetBackend:
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": SHAPE},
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
    )
    write_sidecar(path, new_sidecar("synthetic frames", "mock", {}, {}))
    return backend


def record(backend: LeRobotDatasetBackend, episode: int) -> None:
    for i in range(FRAMES):
        image = np.full(SHAPE, 40 + 60 * episode, dtype=np.uint8)
        backend.add_frame({"joint.pos": float(i), "front": image}, {"joint": float(episode)})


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

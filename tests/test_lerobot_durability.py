"""Saved episodes survive a dying process, with the real LeRobot writer (both lines).

``os._exit`` stands in for SIGKILL or a power cut: no destructor runs, so nothing gets a chance
to write a parquet footer. It behaves the same on Windows.
"""

import hashlib
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from armlab.datasets_tools import INFO_COPY, TRASH, repair, validate
from armlab.recording import LeRobotDatasetBackend, new_sidecar, write_sidecar

pytest.importorskip("lerobot")

SHAPE = (32, 48, 3)
FRAMES = 4


def make_backend(
    path: Path, *, append: bool = False, shape=SHAPE, streaming=False, two_cameras=False
) -> LeRobotDatasetBackend:
    cameras = {"front": shape, **({"wrist": shape} if two_cameras else {})}
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, **cameras},
        cameras={key: object() for key in cameras},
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
        streaming_encode=streaming,
    )
    if not append:
        write_sidecar(path, new_sidecar("synthetic frames", "mock", {}, {}))
    return backend


def record(backend: LeRobotDatasetBackend, episode: int) -> None:
    for i in range(FRAMES):
        value = 40 + 60 * episode
        observation = {"joint.pos": float(i), "front": np.full(SHAPE, value, dtype=np.uint8)}
        if "observation.images.wrist" in backend.ds.features:
            observation["wrist"] = np.full(SHAPE, 255 - value, dtype=np.uint8)
        backend.add_frame(observation, {"joint": float(episode)})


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


def episode_hashes(path):
    """Immutable per-episode files. Global info, tasks and stats may advance."""
    return {
        file.relative_to(path).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for pattern in ("data/*/*.parquet", "meta/episodes/*/*.parquet", "videos/*/*/*.mp4")
        for file in path.glob(pattern)
    }


def check_two_cameras(path, count):
    import av
    import pyarrow.parquet as pq
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    check(path, count)
    assert validate(path).ok, validate(path).problems
    dataset = LeRobotDataset("local/durable", root=path, video_backend="pyav")
    for index in range(len(dataset)):
        row = dataset[index]
        assert row["frame_index"].item() == index % FRAMES
        assert row["timestamp"].item() == pytest.approx((index % FRAMES) / 30)
        wrist = row["observation.images.wrist"].mean().item() * 255
        assert wrist == pytest.approx(215 - 60 * (index // FRAMES), abs=6)
    rows = [
        row
        for file in sorted(path.glob("meta/episodes/*/*.parquet"))
        for row in pq.read_table(file).to_pylist()
    ]
    for index, row in enumerate(rows):
        assert row["episode_index"] == index
        assert row["dataset_from_index"] == index * FRAMES
        assert row["dataset_to_index"] == (index + 1) * FRAMES
        for key in ("front", "wrist"):
            prefix = f"videos/observation.images.{key}"
            assert row[f"{prefix}/from_timestamp"] == 0
            assert row[f"{prefix}/to_timestamp"] == pytest.approx(FRAMES / 30)
    videos = list(path.glob("videos/*/*/*.mp4"))
    assert len(videos) == 2 * count
    for file in videos:
        with av.open(str(file)) as container:
            assert len(list(container.decode(video=0))) == FRAMES
    stats = json.loads((path / "meta/stats.json").read_text())
    front = np.array([40 + 60 * i for i in range(count)], dtype=np.float64)
    for key, values in (("front", front), ("wrist", 255 - front)):
        camera = stats[f"observation.images.{key}"]
        assert camera["count"] == [count * FRAMES]
        for name, value in (
            ("min", values.min()),
            ("max", values.max()),
            ("mean", values.mean()),
            ("std", values.std()),
        ):
            assert np.array(camera[name]).shape == (3, 1, 1)
            np.testing.assert_allclose(camera[name], value / 255, atol=1e-6)


def test_streaming_mixed_append_two_cameras_keeps_previous_episode_bytes(tmp_path):
    path = tmp_path / "mixed"
    previous = {}
    for episode, streaming in enumerate((False, True, False)):
        backend = make_backend(path, append=episode > 0, streaming=streaming, two_cameras=True)
        try:
            record(backend, episode)
            backend.save_episode()
        finally:
            backend.close()
        set_saved(path, episode + 1)
        hashes = episode_hashes(path)
        assert all(hashes[key] == value for key, value in previous.items())
        assert len(hashes) == 4 * (episode + 1)
        assert not list(path.glob("tmp-armlab-stream-*"))
        check_two_cameras(path, episode + 1)
        previous = hashes


def test_streaming_fsync_flushes_both_early_mtime_videos(tmp_path, monkeypatch):
    from armlab import oscompat

    path = tmp_path / "early"
    backend = make_backend(path, streaming=True, two_cameras=True)
    flushed = set()
    real_flush = oscompat.flush_to_disk

    def flush(path):
        flushed.add(Path(path))
        return real_flush(path)

    monkeypatch.setattr(oscompat, "flush_to_disk", flush)
    try:
        record(backend, 0)
        encoder = backend._streaming.encoder
        encoder.started_at -= 10  # emulate an episode encoded over a longer recording
        early_mtime = encoder.started_at + 1
        original = encoder.prepare_finish

        def backdate(expected):
            original(expected)
            for file in path.glob("tmp-armlab-stream-*/*.mp4"):
                os.utime(file, (early_mtime, early_mtime))

        monkeypatch.setattr(encoder, "prepare_finish", backdate)
        save_start = time.time()
        backend.save_episode()
        videos = set(path.glob("videos/*/*/*.mp4"))
        assert len(videos) == 2 and all(file.stat().st_mtime < save_start - 2 for file in videos)
        assert videos <= flushed
        assert {file.parent for file in videos} <= flushed
        assert (path / INFO_COPY).is_file()
    finally:
        backend.close()


def crash_streaming(path, when):
    script = textwrap.dedent(
        f"""
        import json, os, sys, time
        from pathlib import Path
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        import test_lerobot_durability as t
        from armlab.hw import lerobot_compat
        from armlab import streaming_video

        path = Path({str(path)!r})
        backend = t.make_backend(path, streaming=True, two_cameras=True)
        for index in range(3):
            t.record(backend, index)
            backend.save_episode()
        (path.parent / 'hashes.json').write_text(json.dumps(t.episode_hashes(path)))
        when = {when!r}
        die = lambda *a, **k: os._exit(7)
        def after(method):
            def wrapper(*args, **kwargs):
                method(*args, **kwargs)
                die()
            return wrapper
        if when == 'empty-temp':
            streaming_video.tempfile.mkdtemp = after(streaming_video.tempfile.mkdtemp)
        t.record(backend, 3)
        if when == 'recording':
            for _ in range(3):
                t.record(backend, 3)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if list(path.glob('tmp-armlab-stream-*/*.mp4')):
                    die()
                time.sleep(.01)
            raise AssertionError('encoder did not open any temporary video')
        if when == 'empty-temp':
            time.sleep(5)
            raise AssertionError('empty temporary directory crash was not triggered')
        if when == 'after-flush':
            encoder = backend._streaming.encoder
            encoder.prepare_finish = after(encoder.prepare_finish)
        if when == 'after-first-video':
            writer = lerobot_compat.episode_writer(backend.ds)
            writer._save_episode_video = after(writer._save_episode_video)
        if when == 'before-footer':
            lerobot_compat.close_episode_files = die
        if when == 'after-footer':
            lerobot_compat.close_episode_files = after(lerobot_compat.close_episode_files)
        backend.save_episode()
        raise AssertionError('crash was not triggered')
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 7, result.stderr


@pytest.mark.parametrize(
    "when,kept",
    [
        ("empty-temp", 3),
        ("recording", 3),
        ("after-flush", 3),
        ("after-first-video", 3),
        ("before-footer", 3),
        ("after-footer", 4),
    ],
)
def test_streaming_repair_after_crash_keeps_complete_two_camera_episodes(tmp_path, when, kept):
    path = tmp_path / "crashed"
    crash_streaming(path, when)
    original = json.loads((tmp_path / "hashes.json").read_text())
    preview = repair(path, dry_run=True)
    assert preview.status == "repaired" and preview.kept == kept
    assert not (path / TRASH).exists()
    if when in ("empty-temp", "recording", "after-flush", "after-first-video"):
        assert any(name.startswith("tmp-armlab-stream-") for name in preview.moved)
    if when in ("after-first-video", "before-footer"):
        assert any(name.startswith("videos/") for name in preview.moved)
    report = repair(path)
    assert report.status == "repaired" and report.kept == kept
    assert report.lost == (1 if when == "before-footer" else 0)
    for moved in report.moved:
        assert any((backup / moved).exists() for backup in (path / TRASH).iterdir())
    hashes = episode_hashes(path)
    assert all(hashes[key] == value for key, value in original.items())
    assert not list(path.glob("tmp-armlab-stream-*"))
    check_two_cameras(path, kept)
    assert repair(path).status == "ok"


def test_repair_refuses_a_symlink_named_like_an_empty_streaming_temp(tmp_path):
    path = tmp_path / "durable"
    backend = make_backend(path, streaming=True)
    try:
        record(backend, 0)
        backend.save_episode()
    finally:
        backend.close()
    set_saved(path, 1)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = path / "tmp-armlab-stream-linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("platform does not allow creating directory symlinks")
    report = repair(path)
    assert report.status == "manual" and not report.moved
    assert link.is_symlink() and outside.is_dir()
    assert not (path / TRASH).exists()

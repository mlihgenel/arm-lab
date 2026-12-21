"""Exercise the real writer when the Orin's LeRobot dependencies are installed."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from armlab.hw import lerobot_compat
from armlab.recording import X264_OPTIONS, LeRobotDatasetBackend


@pytest.mark.parametrize("batch_size", [1, 3], ids=["per-episode", "legacy-batch-setting"])
def test_lerobot_h264_dataset_round_trip(tmp_path, batch_size):
    pytest.importorskip("lerobot")
    import av
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    shape = (32, 48, 3)
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": shape},
        cameras={"front": object()},
    )
    path = tmp_path / "synthetic"
    backend = LeRobotDatasetBackend(
        robot,
        path,
        "local/synthetic",
        "synthetic frames",
        30,
        vcodec="h264",
        batch_encoding_size=batch_size,
        image_writer_threads_per_camera=1,
    )
    writer = lerobot_compat.episode_writer(backend.ds)  # the dataset in 0.4, its writer in 0.7
    assert getattr(writer, "batch_encoding_size", getattr(writer, "_batch_encoding_size", 1)) == 1
    for episode, brightness in enumerate((40, 220)):
        for frame_index in range(4):
            image = np.full(shape, brightness, dtype=np.uint8)
            backend.add_frame({"joint.pos": float(frame_index), "front": image}, {"joint": episode})
        backend.save_episode()
    backend.close()

    dataset = LeRobotDataset("local/synthetic", root=path, video_backend="pyav")
    assert len(dataset) == 8 and dataset.num_episodes == 2
    for index in range(8):
        row = dataset[index]
        assert row["episode_index"].item() == index // 4
        assert row["frame_index"].item() == index % 4
        assert row["action"].item() == index // 4
        assert row["observation.state"].item() == index % 4
        assert (row["observation.images.front"].mean().item() > 0.5) == (index >= 4)

    count = 0
    for video in path.glob("videos/**/*.mp4"):
        with av.open(str(video)) as container:
            stream = container.streams.video[0]
            assert stream.codec_context.name == "h264" and stream.average_rate == 30
            count += sum(1 for _ in container.decode(stream))
    assert count == 8

    # LeRobot 0.7 records the encoder settings; 0.4 gets them through the patched encoder.
    info = json.loads((path / "meta/info.json").read_text())["features"]["observation.images.front"]
    if "video.preset" in info.get("info", {}):
        assert info["info"]["video.preset"] == X264_OPTIONS["preset"]


def test_discarded_take_leaves_no_frames_in_the_retake(tmp_path):
    """0.4 kept the PNGs of a discarded take; a shorter re-take was encoded with them."""
    pytest.importorskip("lerobot")
    import av
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    shape = (32, 48, 3)
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": shape},
        cameras={"front": object()},
    )
    path = tmp_path / "retake"
    backend = LeRobotDatasetBackend(
        robot,
        path,
        "local/retake",
        "synthetic frames",
        30,
        vcodec="h264",
        batch_encoding_size=1,
        image_writer_threads_per_camera=1,
    )

    def record(frames: int, brightness: int) -> None:
        for i in range(frames):
            image = np.full(shape, brightness, dtype=np.uint8)
            backend.add_frame({"joint.pos": float(i), "front": image}, {"joint": 0.0})

    record(6, 40)  # a long dark take ...
    backend.discard_episode()
    record(2, 220)  # ... re-recorded as a short bright one
    backend.save_episode()
    record(3, 40)  # still in the buffer when the session closes
    backend.close()

    dataset = LeRobotDataset("local/retake", root=path, video_backend="pyav")
    assert len(dataset) == 2 and dataset.num_episodes == 1
    frames = []
    for video in path.glob("videos/**/*.mp4"):
        with av.open(str(video)) as container:
            stream = container.streams.video[0]
            frames += [f.to_ndarray(format="rgb24").mean() for f in container.decode(stream)]
    assert len(frames) == 2 and min(frames) > 150
    assert not list(path.glob("images/**/*.png"))


def test_the_factory_of_a_real_device_records_and_continues_a_dataset(tmp_path):
    """The path the worker takes on a real arm, down to LeRobot's writer: the factory from
    ``build_dataset_factory``, a new dataset, then the same one with ``append``."""
    pytest.importorskip("lerobot")
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    from armlab.hw.factory import build_dataset_factory
    from armlab.recording import new_sidecar, write_sidecar
    from tests.test_dataset_factory import real_device

    shape = (32, 48, 3)
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": shape},
        cameras={"front": object()},
    )
    factory = build_dataset_factory(real_device(), SimpleNamespace(dev=robot))
    path = tmp_path / "factory"
    for episode, append in enumerate((False, True)):
        backend = factory(path, "local/factory", "synthetic frames", 30, append=append)
        if not append:
            write_sidecar(path, new_sidecar("synthetic frames", "mock", {}, {}))
        for frame in range(4):
            image = np.full(shape, 40 + 100 * episode, dtype=np.uint8)
            backend.add_frame({"joint.pos": float(frame), "front": image}, {"joint": episode})
        backend.save_episode()
        backend.close()

    dataset = LeRobotDataset("local/factory", root=path, video_backend="pyav")
    assert dataset.num_episodes == 2 and len(dataset) == 8


STREAM_SHAPE = (32, 48, 3)


def streaming_backend(path, *, streaming=True, vcodec="h264", append=False):
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={"joint.pos": float},
        observation_features={"joint.pos": float, "front": STREAM_SHAPE, "wrist": STREAM_SHAPE},
        cameras={"front": object(), "wrist": object()},
    )
    return LeRobotDatasetBackend(
        robot,
        path,
        "local/streaming",
        "synthetic frames",
        30,
        vcodec=vcodec,
        batch_encoding_size=1,
        image_writer_threads_per_camera=1,
        streaming_encode=streaming,
        append=append,
    )


def streaming_frame(backend, value, index):
    backend.add_frame(
        {
            "joint.pos": float(index),
            "front": np.full(STREAM_SHAPE, value, dtype=np.uint8),
            "wrist": np.full(STREAM_SHAPE, 255 - value, dtype=np.uint8),
        },
        {"joint": float(index + 1)},
    )


def test_streaming_backend_uses_native_or_legacy_writer_without_png(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    import av
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    from armlab import recording

    def unexpected(*args, **kwargs):
        pytest.fail("the legacy PNG/encoder patch must not run in streaming mode")

    monkeypatch.setattr(recording, "_configure_lerobot_writer", unexpected)
    monkeypatch.setattr(lerobot_compat, "missing_frames", unexpected)
    backend = streaming_backend(tmp_path / "stream")
    try:
        writer = lerobot_compat.episode_writer(backend.ds)
        assert writer.image_writer is None
        monkeypatch.setattr(writer, "_save_image", unexpected)
        for i in range(4):
            streaming_frame(backend, 50 + i * 20, i)
        for key in backend.ds.meta.video_keys:
            assert writer.episode_buffer[key] == [None] * 4
        assert backend.frames_in_buffer() == 4
        assert not (backend.path / "images").exists()
        backend.save_episode()
        assert backend.frames_in_buffer() == 0
        assert not (backend.path / "images").exists()
    finally:
        backend.close()
    assert not list(backend.path.glob("tmp-armlab-stream-*"))
    dataset = LeRobotDataset("local/streaming", root=backend.path, video_backend="pyav")
    for i in range(4):
        row = dataset[i]
        assert row["timestamp"].item() == pytest.approx(i / 30)
        assert row["observation.state"].item() == i
        assert row["action"].item() == i + 1
        assert row["observation.images.front"].mean().item() == pytest.approx(
            (50 + i * 20) / 255, abs=0.03
        )
        assert row["observation.images.wrist"].mean().item() == pytest.approx(
            (205 - i * 20) / 255, abs=0.03
        )
    assert len(dataset) == 4
    videos = sorted(backend.path.glob("videos/**/*.mp4"))
    assert len(videos) == 2
    for video in videos:
        with av.open(str(video)) as container:
            assert len(list(container.decode(video=0))) == 4
    assert backend.validate() == []


@pytest.mark.parametrize("old_quantiles", [True, False], ids=["with-quantiles", "no-quantiles"])
def test_streaming_append_preserves_legacy_stats_and_previous_files(tmp_path, old_quantiles):
    pytest.importorskip("lerobot")
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    path = tmp_path / "append"
    backend = streaming_backend(path, streaming=False)
    try:
        for i in range(4):
            streaming_frame(backend, 40, i)
        backend.save_episode()
    finally:
        backend.close()
    stats_path = path / "meta/stats.json"
    stats = json.loads(stats_path.read_text())
    if not old_quantiles:
        for feature in stats.values():
            for key in list(feature):
                if key.startswith("q"):
                    del feature[key]
        stats_path.write_text(json.dumps(stats))
    previous = {file: file.read_bytes() for file in path.glob("videos/**/*.mp4")}
    backend = streaming_backend(path, append=True)
    try:
        for i in range(4):
            streaming_frame(backend, 200, i + 4)
        backend.save_episode()
    finally:
        backend.close()
    assert all(file.read_bytes() == contents for file, contents in previous.items())
    merged = json.loads(stats_path.read_text())
    for key, expected_mean in (("front", 120), ("wrist", 135)):
        camera = merged[f"observation.images.{key}"]
        assert camera["count"] == [8]
        for statistic in ("min", "max", "mean", "std"):
            assert np.array(camera[statistic]).shape == (3, 1, 1)
        np.testing.assert_allclose(camera["mean"], expected_mean / 255, atol=1e-6)
        np.testing.assert_allclose(camera["std"], 80 / 255, atol=1e-6)
        assert ("q50" in camera) == old_quantiles
    np.testing.assert_allclose(merged["action"]["mean"], [4.5])
    dataset = LeRobotDataset("local/streaming", root=path, video_backend="pyav")
    assert dataset.num_episodes == 2 and len(dataset) == 8
    assert dataset[4]["episode_index"].item() == 1
    assert dataset[4]["observation.images.front"].mean().item() > 0.7
    assert backend.validate() == []


@pytest.mark.parametrize("streaming,vcodec", [(False, "h264"), (True, "libsvtav1")])
def test_streaming_opt_in_keeps_the_png_path_for_default_and_other_codecs(
    tmp_path, streaming, vcodec
):
    pytest.importorskip("lerobot")
    backend = streaming_backend(tmp_path / "png", streaming=streaming, vcodec=vcodec)
    try:
        writer = lerobot_compat.episode_writer(backend.ds)
        assert writer.image_writer is not None
        assert getattr(writer, "_streaming_encoder", None) is None
        streaming_frame(backend, 120, 0)
        writer._wait_image_writer()
        assert len(list(backend.path.glob("images/**/*.png"))) == 2
    finally:
        backend.close()


def test_streaming_persist_includes_video_written_before_save(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    from armlab import datasets_tools
    from armlab.streaming_video import EpisodeVideoEncoder

    started = []
    persisted = []
    original_start = EpisodeVideoEncoder.start_episode
    original_persist = datasets_tools.persist

    def start(self, *args, **kwargs):
        original_start(self, *args, **kwargs)
        started.append(self.started_at)

    def persist(path, *, since):
        persisted.append(since)
        return original_persist(path, since=since)

    monkeypatch.setattr(EpisodeVideoEncoder, "start_episode", start)
    monkeypatch.setattr(datasets_tools, "persist", persist)
    backend = streaming_backend(tmp_path / "persist")
    try:
        streaming_frame(backend, 120, 0)
        backend.save_episode()
    finally:
        backend.close()
    assert persisted == started and len(started) == 1


def test_streaming_discard_resets_partial_first_frame_and_can_retake(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    from armlab.streaming_video import EpisodeVideoEncoder, StreamingEncodeError

    backend = streaming_backend(tmp_path / "retake")
    original = EpisodeVideoEncoder.feed_frame

    def fail_second_camera(self, key, image):
        if key.endswith("wrist"):
            raise StreamingEncodeError("test encoder failure")
        return original(self, key, image)

    try:
        monkeypatch.setattr(EpisodeVideoEncoder, "feed_frame", fail_second_camera)
        with pytest.raises(StreamingEncodeError, match="test encoder failure"):
            streaming_frame(backend, 10, 0)
        assert backend.frames_in_buffer() == 0
        backend.discard_episode()
        monkeypatch.setattr(EpisodeVideoEncoder, "feed_frame", original)
        streaming_frame(backend, 220, 0)
        backend.save_episode()
        # Discard again on close even when the first frame never increments size.
        monkeypatch.setattr(EpisodeVideoEncoder, "feed_frame", fail_second_camera)
        with pytest.raises(StreamingEncodeError):
            streaming_frame(backend, 10, 0)
    finally:
        backend.close()
    assert not list(backend.path.glob("tmp-armlab-stream-*"))
    assert not (backend.path / "images").exists()
    assert backend.validate() == []


def test_streaming_preflight_failure_never_writes_episode_parquet(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    from armlab.streaming_video import EpisodeVideoEncoder, StreamingEncodeError

    def fail(*args, **kwargs):
        raise StreamingEncodeError("test preflight failure")

    monkeypatch.setattr(EpisodeVideoEncoder, "prepare_finish", fail)
    backend = streaming_backend(tmp_path / "failed")
    try:
        streaming_frame(backend, 50, 0)
        with pytest.raises(StreamingEncodeError, match="test preflight failure"):
            backend.save_episode()
        assert not list(backend.path.glob("data/**/*.parquet"))
        assert not list(backend.path.glob("videos/**/*.mp4"))
        assert backend.ds.meta.total_episodes == 0
    finally:
        backend.close()
    assert not list(backend.path.glob("tmp-armlab-stream-*"))


def test_streaming_close_timeout_guards_repair_and_next_session(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    import threading

    from armlab import datasets_tools, streaming_video

    entered, release = threading.Event(), threading.Event()
    original = streaming_video._write_frame

    def stalled(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    def unexpected_repair(*args, **kwargs):
        pytest.fail("repair must wait for the video owner to exit")

    monkeypatch.setattr(streaming_video, "_write_frame", stalled)
    monkeypatch.setattr(streaming_video, "CLOSE_TIMEOUT_S", 0.01)
    monkeypatch.setattr(datasets_tools, "repair", unexpected_repair)
    backend = streaming_backend(tmp_path / "blocked")
    try:
        streaming_frame(backend, 50, 0)
        assert entered.wait(2)
        with pytest.raises(streaming_video.StreamingEncodeError, match="close timed out"):
            backend.close()
        assert backend.recover() is None
        with pytest.raises(streaming_video.StreamingEncodeError, match="still closing"):
            streaming_backend(tmp_path / "next")
        assert not (tmp_path / "next").exists()
    finally:
        release.set()
        monkeypatch.setattr(streaming_video, "CLOSE_TIMEOUT_S", 5)
        backend.close()
    assert not list(backend.path.glob("tmp-armlab-stream-*"))
    new = streaming_backend(tmp_path / "next")
    new.close()


def test_after_the_preload_recording_loads_no_library(tmp_path):
    """The worker opens the dataset between two control ticks: an import there stops the arm
    for seconds and the panel reports a dead worker. Connect has to have done them all."""
    pytest.importorskip("lerobot")
    code = """
import sys
from types import SimpleNamespace
from pathlib import Path
import numpy as np
from armlab.hw.factory import build_dataset_factory
from armlab.recording import new_sidecar, write_sidecar
from tests.test_dataset_factory import real_device

robot = SimpleNamespace(
    name="so101_follower",
    action_features={"joint.pos": float},
    observation_features={"joint.pos": float, "front": (32, 48, 3)},
    cameras={"front": object()},
)
factory = build_dataset_factory(real_device(), SimpleNamespace(dev=robot))
assert "lerobot" not in sys.modules
factory.preload()
before = set(sys.modules)
path = Path(sys.argv[1])
image = np.zeros((32, 48, 3), dtype=np.uint8)
late = set()
for append in (False, True):
    backend = factory(path, "local/d", "task", 30, append=append)
    if not append:
        write_sidecar(path, new_sidecar("task", "mock", {}, {}))
    backend.add_frame({"joint.pos": 1.0, "front": image}, {"joint": 1.0})
    late |= set(sys.modules) - before
    backend.save_episode()
    backend.close()
    before = set(sys.modules)
heavy = ("lerobot.datasets", "lerobot.processor", "lerobot.configs", "lerobot.utils")
new_roots = {"torch", "datasets", "pyarrow", "av", "pandas"}
print("LATE", sorted(m for m in late if m.startswith(heavy) or m in new_roots))
"""
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "d")],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    assert "LATE []" in out.stdout, out.stdout[-3000:]

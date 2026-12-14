"""Exercise the real writer when the Orin's LeRobot dependencies are installed."""

import json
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

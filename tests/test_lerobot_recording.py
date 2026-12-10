"""Exercise the real writer when the Orin's LeRobot dependencies are installed."""

from types import SimpleNamespace

import numpy as np
import pytest

from armlab.recording import LeRobotDatasetBackend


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
    assert backend.ds.batch_encoding_size == 1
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

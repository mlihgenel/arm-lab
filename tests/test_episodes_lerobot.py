"""The reader and the clips against a dataset written by the installed LeRobot."""

from __future__ import annotations

import numpy as np
import pytest

from armlab import clips, episodes

pytest.importorskip("lerobot")
av = pytest.importorskip("av")

LENGTHS = (20, 30)


def grey(episode: int, frame: int) -> int:
    return 40 + episode * 120 + frame * 2


def write_dataset(root):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    video = {"dtype": "video", "shape": (96, 128, 3), "names": ["height", "width", "channels"]}
    vector = {"dtype": "float32", "shape": (2,), "names": ["a.pos", "b.pos"]}
    features = {"observation.images.front": video, "action": vector, "observation.state": vector}
    dataset = LeRobotDataset.create(
        "local/episodes", fps=30, features=features, root=root, use_videos=True
    )
    for episode, length in enumerate(LENGTHS):
        for i in range(length):
            dataset.add_frame(
                {
                    "observation.images.front": np.full((96, 128, 3), grey(episode, i), np.uint8),
                    "action": np.array([episode, i], np.float32),
                    "observation.state": np.zeros(2, np.float32),
                    "task": "pick",
                }
            )
        dataset.save_episode()
    dataset.finalize()
    return root


def test_each_clip_holds_its_own_episode(tmp_path):
    root = write_dataset(tmp_path / "ds")
    assert [e["length"] for e in episodes.list_episodes(root)["episodes"]] == list(LENGTHS)
    assert episodes.episode_detail(root, 1)["action"][-1] == [1.0, 29.0]
    for episode, length in enumerate(LENGTHS):
        segment = episodes.video_segment(root, episode, "front")
        clip = clips.ClipMaker(tmp_path / "cache").get("id", segment, recording=lambda: False)
        with av.open(str(clip)) as video:
            got = [float(np.mean(f.to_ndarray(format="rgb24"))) for f in video.decode(video=0)]
        assert len(got) == length
        assert abs(got[0] - grey(episode, 0)) < 6 and abs(got[-1] - grey(episode, length - 1)) < 6

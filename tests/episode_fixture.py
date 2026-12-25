"""A small hand-built LeRobot v3 dataset: episodes share one video file per camera, and every
frame of that file has its own grey level, so a test can tell which frame it got."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

av = pytest.importorskip("av")
pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

FPS = 30
SIZE = (128, 96)
JOINTS = ["shoulder_pan.pos", "gripper.pos"]
CAMERAS = ["front", "wrist"]


def grey(index: int, camera: str = "front") -> int:
    """Grey level of frame ``index`` of the shared video (distinct for neighbours)."""
    return 16 + (index * 7 + (100 if camera == "wrist" else 0)) % 208


def _video(path: Path, frames: int, camera: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", FPS, options={"crf": "10", "g": "10"})
        stream.width, stream.height, stream.pix_fmt = *SIZE, "yuv420p"
        for i in range(frames):
            image = np.full((SIZE[1], SIZE[0], 3), grey(i, camera), np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())


def make_dataset(root: Path, lengths=(20, 30, 10), *, sidecar: bool = True) -> Path:
    (root / "meta/episodes/chunk-000").mkdir(parents=True)
    (root / "data/chunk-000").mkdir(parents=True)
    total = sum(lengths)
    vector = {"dtype": "float32", "shape": [len(JOINTS)], "names": JOINTS}
    info = {
        "codebase_version": "v3.0",
        "fps": FPS,
        "total_episodes": len(lengths),
        "total_frames": total,
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
        "features": {
            **{f"observation.images.{c}": {"dtype": "video"} for c in CAMERAS},
            "action": vector,
            "observation.state": vector,
        },
    }
    (root / "meta/info.json").write_text(json.dumps(info), encoding="utf-8")
    rows, data, start = [], [], 0
    for index, length in enumerate(lengths):
        row = {
            "episode_index": index,
            "tasks": [f"task {index}"],
            "length": length,
            "data/chunk_index": 0,
            "data/file_index": 0,
        }
        for camera in CAMERAS:
            prefix = f"videos/observation.images.{camera}/"
            row |= {
                prefix + "chunk_index": 0,
                prefix + "file_index": 0,
                prefix + "from_timestamp": start / FPS,
                prefix + "to_timestamp": (start + length) / FPS,
            }
        rows.append(row)
        for frame in range(length):
            data.append(
                {
                    "episode_index": index,
                    "timestamp": frame / FPS,
                    "action": [float(index), float(frame)],
                    "observation.state": [float(index), float(frame) + 0.5],
                }
            )
        start += length
    pq.write_table(pa.Table.from_pylist(rows), root / "meta/episodes/chunk-000/file-000.parquet")
    pq.write_table(pa.Table.from_pylist(data), root / "data/chunk-000/file-000.parquet")
    for camera in CAMERAS:
        _video(root / f"videos/observation.images.{camera}/chunk-000/file-000.mp4", total, camera)
    if sidecar:
        side = {"episodes": [{"index": 0, "timing_ok": True}, {"index": 1, "timing_ok": False}]}
        (root / "meta/armlab.json").write_text(json.dumps(side), encoding="utf-8")
    return root

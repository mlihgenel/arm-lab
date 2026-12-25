"""Which LeRobot releases arm-lab supports, and on which Python (docs/install.md).

Two lines are supported, because LeRobot 0.5+ needs Python 3.12 while some edge devices
(JetPack 6 on a Jetson Orin) are tied to Python 3.10:

- the 0.4 line: LeRobot 0.4.4 or newer 0.4.x, on Python 3.10 or newer,
- the 0.7 line: LeRobot 0.7.x, on Python 3.12 or newer.

The ``lerobot`` extra of arm-lab picks the line from the Python version. LeRobot does not run
on Python 3.14 yet (its config parser, draccus, fails there: huggingface/lerobot#4509), so real
arms need Python 3.13 or older; the mock device and ``armlab connect`` work on any version.

The version table below never imports LeRobot: ``doctor`` and the agent use it before LeRobot
is loaded. The adapters further down (motor bus, dataset writer) are called only once LeRobot
is loaded; they hold every difference between the two lines that arm-lab touches, so the
backend and the recorder have no version branches of their own (findings: LeRobot 0.4.4 vs
0.7.0 on the motor bus, feature helpers, video encoder settings and the episode writer).
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import inspect
import json
import logging
import re
import shutil
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from armlab.streaming_video import EpisodeVideoEncoder, StreamingEncodeError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Line:
    name: str  # "0.4" | "0.7"
    min_version: tuple[int, int, int]  # inclusive
    max_version: tuple[int, int]  # exclusive (major, minor)
    min_python: tuple[int, int]
    motor_sdk_module: str  # the Feetech driver LeRobot uses on this line
    motor_sdk_pip: str


LINES = (
    Line("0.4", (0, 4, 4), (0, 5), (3, 10), "scservo_sdk", "feetech-servo-sdk"),
    Line("0.7", (0, 7, 0), (0, 8), (3, 12), "rustypot", "rustypot"),
)
MAX_PYTHON = (3, 13)  # newest Python LeRobot runs on (see the module docstring)
RECOMMENDED_PYTHON = "3.12"
INSTALL_HINT = "pip install 'arm-lab[lerobot] @ git+https://github.com/mlihgenel/arm-lab.git'"


def _release(version: str) -> tuple[int, int, int] | None:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version)  # "0.7.0rc1" -> (0, 7, 0)
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def line_for(version: str | None) -> Line | None:
    """The supported line a LeRobot version belongs to, or None (unsupported or not installed)."""
    if not version:
        return None
    rel = _release(version)
    if rel is None:
        return None
    for line in LINES:
        if line.min_version <= rel and rel[:2] < line.max_version:
            return line
    return None


def installed_version() -> str | None:
    try:
        return importlib.metadata.version("lerobot")
    except importlib.metadata.PackageNotFoundError:
        return None


def supported_text() -> str:
    a, b = LINES
    return (
        f"LeRobot {a.name}.x (>= {'.'.join(map(str, a.min_version))}) on Python "
        f"{a.min_python[0]}.{a.min_python[1]}+, or LeRobot {b.name}.x on Python "
        f"{b.min_python[0]}.{b.min_python[1]}-{MAX_PYTHON[0]}.{MAX_PYTHON[1]}"
    )


def problem(version: str | None, python: tuple[int, int] | None = None) -> str | None:
    """Why this LeRobot cannot drive the arms here, or None when it can.

    Used by ``doctor`` and before the first connect, so the user gets one clear sentence
    instead of an import error from deep inside LeRobot.
    """
    py = python or sys.version_info[:2]
    if py > MAX_PYTHON:
        return (
            f"LeRobot does not run on Python {py[0]}.{py[1]} yet; use Python "
            f"{RECOMMENDED_PYTHON} (or 3.10/3.11 for the LeRobot 0.4 line) for real arms"
        )
    if version is None:
        return f"LeRobot is not installed in this Python environment: {INSTALL_HINT}"
    line = line_for(version)
    if line is None:
        return f"LeRobot {version} is not supported; supported: {supported_text()}"
    if py < line.min_python:  # pip should not allow it, but a source checkout might
        return f"LeRobot {version} needs Python {line.min_python[0]}.{line.min_python[1]}+"
    return None


# ---------------------------------------------------------------- motor bus
# 0.4: FeetechMotorsBus on the Feetech SDK; the serial port lives in ``bus.port_handler``
#      (``is_open``, ``is_using``, ``ser``).
# 0.7: SerialMotorsBus on rustypot; ``bus._bus`` is the open rustypot Bus, or None when closed.
# Everything else armlab calls on the bus (connect, disconnect(disable_torque=), sync_read /
# sync_write with normalize=False and the same register names, calibration) is the same.


def port_is_open(bus: Any) -> bool:
    """The serial port is open, even if a failed disconnect left the bus half closed."""
    if getattr(bus, "_armlab_unreleased_port", None) is not None:
        return True
    ph = getattr(bus, "port_handler", None)
    if ph is not None:
        return bool(ph.is_open or getattr(getattr(ph, "ser", None), "is_open", False))
    return getattr(bus, "_bus", None) is not None


def force_close(bus: Any) -> bool:
    """Close the port without talking to the motors (the USB device may be gone)."""
    # LeRobot clears its connection fields even when close fails. Keep the old handle
    # until we can actually retry its close; a cleared logical flag is no release proof.
    pending = getattr(bus, "_armlab_unreleased_port", None)
    ph = getattr(bus, "port_handler", None)
    if ph is not None:
        serial = pending if pending is not None else getattr(ph, "ser", None)
        released = True
        try:
            if serial is not None:
                serial.close()
                released = getattr(serial, "is_open", False) is not True
        except Exception as exc:  # noqa: BLE001 - the device may already be gone
            log.debug("closing a dead port: %s", exc)
            released = getattr(serial, "is_open", None) is False
        ph.is_open = False
        ph.is_using = False
        bus._armlab_unreleased_port = None if released else serial
        return released
    raw = pending if pending is not None else getattr(bus, "_bus", None)
    released = True
    if raw is not None:
        try:
            raw.close()
        except Exception as exc:  # noqa: BLE001
            log.debug("closing a dead port: %s", exc)
            released = False
        bus._bus = None  # 0.7's own _close() keeps it set when close() raises
    bus._armlab_unreleased_port = None if released else raw
    return released


# ---------------------------------------------------------------- dataset writer


def feature_helpers() -> tuple[Any, Any]:
    """``(build_dataset_frame, combine_feature_dicts)``: moved to lerobot.utils in 0.5+."""
    try:
        from lerobot.utils.feature_utils import build_dataset_frame, combine_feature_dicts
    except ImportError:  # 0.4
        from lerobot.datasets.utils import build_dataset_frame, combine_feature_dicts
    return build_dataset_frame, combine_feature_dicts


def encoder_kwargs(vcodec: str, x264_options: dict[str, str]) -> dict[str, Any]:
    """Video settings for ``LeRobotDataset.create``.

    0.7 takes an encoder config with ``preset`` and free codec options, so the x264 settings go
    straight in. 0.4 only takes ``vcodec`` and ignores the preset for h264; there the recorder
    patches LeRobot's encoder instead (``needs_encoder_patch``).
    """
    try:
        from lerobot.configs.video import RGBEncoderConfig
    except ImportError:  # 0.4
        return {"vcodec": vcodec}
    if vcodec != "h264":
        return {"rgb_encoder": RGBEncoderConfig(vcodec=vcodec)}
    opts = dict(x264_options)
    preset = opts.pop("preset", None)
    return {"rgb_encoder": RGBEncoderConfig(vcodec="h264", preset=preset, extra_options=opts)}


def needs_encoder_patch(create_kwargs: dict[str, Any]) -> bool:
    return "vcodec" in create_kwargs


def episode_writer(dataset: Any) -> Any:
    """The object holding ``episode_buffer`` and ``_save_image``: the dataset itself in 0.4,
    ``dataset.writer`` in 0.7 (None once the dataset is finalized). 0.4 also has a
    ``writer`` attribute, but it is its parquet writer, so test for the buffer instead."""
    return dataset if "episode_buffer" in vars(dataset) else dataset.writer


class StreamingDatasetWriter:
    """Bind an encoder to one dataset, including pre-streaming LeRobot 0.4 checkouts.

    New releases already know how to save a video from a streaming encoder. The
    older 0.4 writer uses the same parquet, video and metadata methods but needs
    its frame buffer and episode statistics prepared here. Neither path installs
    a process-wide LeRobot patch.
    """

    _unreleased: set[EpisodeVideoEncoder] = set()
    _release_lock = threading.Lock()

    @classmethod
    def ensure_available(cls) -> None:
        with cls._release_lock:
            cls._unreleased = {encoder for encoder in cls._unreleased if not encoder.released}
            if cls._unreleased:
                raise StreamingEncodeError("Previous streaming encoder is still closing")

    def __init__(
        self,
        dataset: Any,
        video_shapes: dict[str, tuple[int, int, int]],
        x264_options: dict[str, str],
    ) -> None:
        self.dataset = dataset
        self.writer = episode_writer(dataset)
        if self.writer is None:
            raise StreamingEncodeError("Unsupported LeRobot streaming writer")
        self.native = hasattr(self.writer, "_streaming_encoder")
        if self.writer is dataset:  # 0.4
            self._new_buffer = dataset.create_episode_buffer
        else:  # 0.7
            self._new_buffer = self.writer._create_episode_buffer
        if not self.native:
            if (
                self.writer is not dataset
                or not all(
                    callable(getattr(dataset, method, None))
                    for method in ("_save_episode_data", "_save_episode_video")
                )
                or "temp_path" not in inspect.signature(dataset._save_episode_video).parameters
            ):
                raise StreamingEncodeError("Unsupported LeRobot streaming writer")
            from lerobot.datasets.utils import validate_episode_buffer, validate_frame

            self._validate_buffer = validate_episode_buffer
            self._validate_frame = validate_frame
        self.ensure_available()
        self.encoder = EpisodeVideoEncoder(dataset.fps, video_shapes, x264_options, dataset.root)
        if self.native:
            self.writer._streaming_encoder = self.encoder

    def add_frame(self, frame: dict) -> None:
        if self.native:
            self.dataset.add_frame(frame)
            return

        # Before LeRobot's streaming hook, add_frame always mkdirs a PNG directory
        # on the control thread. Keep the same validation and buffer format, and
        # pass the RGB arrays directly to the encoder instead.
        import torch

        dataset = self.dataset
        for key, value in frame.items():
            if isinstance(value, torch.Tensor):
                frame[key] = value.numpy()
        self._validate_frame(frame, dataset.features)
        if dataset.episode_buffer is None:
            dataset.episode_buffer = self._new_buffer()
        buffer = dataset.episode_buffer
        index = buffer["size"]
        if index == 0:
            self.encoder.start_episode(list(dataset.meta.video_keys), dataset.root)
        for key in dataset.meta.video_keys:
            self.encoder.feed_frame(key, frame[key])

        buffer["frame_index"].append(index)
        buffer["timestamp"].append(index / dataset.fps)
        buffer["task"].append(frame.pop("task"))
        for key, value in frame.items():
            buffer[key].append(None if dataset.features[key]["dtype"] == "video" else value)
        buffer["size"] += 1

    def save_episode(self) -> None:
        # Finish and verify all camera videos before LeRobot writes anything.
        buffer = self.writer.episode_buffer
        self.encoder.prepare_finish(buffer.get("size", 0) if buffer else 0)
        if self.native:
            save_episode(self.dataset)
            return
        self._save_legacy_episode(buffer)

    def _save_legacy_episode(self, buffer: dict) -> None:
        """The non-video part of 0.4 save_episode, using its original write methods."""
        import numpy as np
        from lerobot.datasets.compute_stats import compute_episode_stats

        dataset = self.dataset
        meta = dataset.meta
        features = dataset.features
        self._validate_buffer(buffer, meta.total_episodes, features)
        length = buffer["size"]
        index = buffer["episode_index"]
        tasks = list(set(buffer["task"]))
        meta.save_episode_tasks(tasks)

        data = {key: buffer[key] for key in features}
        data["index"] = np.arange(meta.total_frames, meta.total_frames + length)
        data["episode_index"] = np.full(length, index)
        data["task_index"] = np.array([meta.get_task_index(task) for task in buffer["task"]])
        non_video_features = {
            key: feature for key, feature in features.items() if feature["dtype"] != "video"
        }
        for key, feature in non_video_features.items():
            if key in ("index", "episode_index", "task_index"):
                continue
            stacked = np.stack(data[key])
            # A one-element numeric feature is serialized as a scalar by LeRobot.
            if tuple(feature["shape"]) == (1,) and feature["dtype"] != "string":
                stacked = stacked.reshape(length)
            data[key] = stacked

        stats = compute_episode_stats(
            {key: data[key] for key in non_video_features}, non_video_features
        )
        videos = self.encoder.finish_episode()
        for key, (_, video_stats) in videos.items():
            stats[key] = {
                name: value if name == "count" else value.reshape(3, 1, 1) / 255.0
                for name, value in video_stats.items()
            }
        metadata = dataset._save_episode_data(data)
        for key in meta.video_keys:
            temp_path, _ = videos[key]
            metadata.update(dataset._save_episode_video(key, index, temp_path=temp_path))
        meta.save_episode(index, length, tasks, stats, metadata)
        self.writer.episode_buffer = self._new_buffer()

    def discard_episode(self) -> None:
        # No directory scans, disk work or join on the control thread. Always
        # reset the buffer, even when the first frame failed partway through.
        self.encoder.cancel_episode()
        self.writer.episode_buffer = self._new_buffer()

    def close(self) -> None:
        try:
            self.discard_episode()
        finally:
            # We own the encoder's lifetime. Finalize can close the parquet
            # writers independently, even if an encoder thread is stuck.
            if self.native:
                self.writer._streaming_encoder = None
            try:
                self.encoder.close()
            finally:
                if not self.encoder.released:
                    with self._release_lock:
                        self._unreleased.add(self.encoder)


def discard_episode_buffer(dataset: Any) -> None:
    """``dataset.clear_episode_buffer()`` that also removes the take's frame files on 0.4.

    0.4 deletes the temporary PNGs of image features only, not of video features. The next take
    reuses the same episode folder, so a shorter re-take would be encoded together with the
    discarded take's remaining frames. 0.7 deletes every camera's folder itself.
    """
    if episode_writer(dataset) is not dataset:  # 0.7
        dataset.clear_episode_buffer()
        return
    buffer = dataset.episode_buffer
    index = None if buffer is None else buffer["episode_index"]
    dataset.clear_episode_buffer()  # waits for the image writer before deleting
    if index is None:
        return
    for key in dataset.meta.camera_keys:
        shutil.rmtree(dataset._get_image_file_dir(int(index), key), ignore_errors=True)


def open_for_append(
    path: Any, repo_id: str, image_writer_threads: int, video: dict, *, streaming: bool = False
) -> Any:
    """Reopen a finalized dataset to add episodes. The next save starts new files.

    LeRobot would try the Hugging Face Hub for a dataset with missing files, so call this only
    for a dataset that passed ``datasets_tools.validate``.
    """
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    if hasattr(LeRobotDataset, "resume"):  # 0.7
        return LeRobotDataset.resume(
            repo_id,
            root=path,
            image_writer_processes=0,
            image_writer_threads=image_writer_threads,
            batch_encoding_size=1,
            **video,
        )
    dataset = LeRobotDataset(repo_id, root=path, batch_encoding_size=1, **video)
    if not streaming:
        dataset.start_image_writer(num_processes=0, num_threads=image_writer_threads)
    dataset.episode_buffer = dataset.create_episode_buffer()
    return dataset


def delete_episodes(path: Any, repo_id: str, episodes: list[int], target: Any) -> None:
    """LeRobot's ``delete_episodes``: writes the remaining episodes to ``target``.

    Videos holding several episodes must be re-encoded; the 0.4 tool does that with another
    codec than arm-lab records with, so there only one-video-per-episode datasets are accepted.
    """
    from lerobot.datasets.dataset_tools import delete_episodes as delete
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = LeRobotDataset(repo_id, root=path)
    if not hasattr(LeRobotDataset, "resume"):  # 0.4
        total = dataset.meta.total_episodes
        for key in dataset.meta.video_keys:
            files = {str(dataset.meta.get_video_file_path(i, key)) for i in range(total)}
            if len(files) != total:
                raise RuntimeError(
                    "episodes share video files (recorded by an older version): deleting would "
                    "re-encode them with another codec on LeRobot 0.4"
                )
    delete(dataset, episodes, output_dir=target, repo_id=repo_id)


MERGE_NEEDS = "Merging needs LeRobot 0.7. Do it on the computer you train from."


def merge_problem() -> str | None:
    """Why this LeRobot cannot merge datasets, or None. 0.4 has no way to keep one file per
    episode, which repair and deleting episodes need. Does not import LeRobot."""
    version = installed_version()
    if version is None:
        return f"LeRobot is not installed in this Python environment: {INSTALL_HINT}"
    line = line_for(version)
    return None if line is not None and line.name == "0.7" else MERGE_NEEDS


def merge_datasets(paths: list[Any], repo_id: str, target: Any) -> None:
    """LeRobot's ``aggregate_datasets``: the episodes of ``paths``, in this order, in a new dataset
    at ``target``. Data and videos keep their files. Only for datasets that passed
    ``datasets_tools.validate``: LeRobot would ask the Hugging Face Hub for missing files."""
    if problem := merge_problem():
        raise RuntimeError(problem)
    from lerobot.datasets.aggregate import aggregate_datasets

    aggregate_datasets(
        [f"local/{path.name}" for path in paths],
        repo_id,
        roots=list(paths),
        aggr_root=target,
        concatenate_videos=False,
        concatenate_data=False,
    )
    _one_metadata_file_per_episode(target)


def _one_metadata_file_per_episode(root: Any) -> None:
    """LeRobot packs the episode rows into one file but leaves the file numbers of the originals in
    them, and could not merge its own result again. Write them the way arm-lab records them."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    files = sorted(root.glob("meta/episodes/chunk-*/file-*.parquet"))
    table = pa.concat_tables([pq.ParquetFile(file).read() for file in files])
    for file in files:
        file.unlink()
    per_chunk = json.loads((root / "meta/info.json").read_text(encoding="utf-8"))["chunks_size"]
    for number in range(len(table)):
        chunk, file = divmod(number, per_chunk)
        row = table.slice(number, 1)
        for name, value in (("chunk", chunk), ("file", file)):
            place = row.column_names.index(f"meta/episodes/{name}_index")
            old = row.schema.field(place)
            row = row.set_column(place, old, pa.array([value], old.type))
        path = root / f"meta/episodes/chunk-{chunk:03d}/file-{file:03d}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(row, path)


def missing_frames(dataset: Any) -> int:
    """Camera frames of the buffered episode that are not on disk.

    LeRobot's image writer threads only log a failed write (a full disk, for example), and the
    video would then be encoded from fewer frames than the episode has.
    """
    writer = episode_writer(dataset)
    buffer = writer.episode_buffer
    if not buffer or not buffer.get("size"):
        return 0
    writer._wait_image_writer()
    index = int(buffer["episode_index"])
    missing = 0
    for key in dataset.meta.video_keys:
        folder = writer._get_image_file_dir(index, key)
        missing += max(0, buffer["size"] - sum(1 for _ in folder.glob("frame-*")))
    return missing


# ---------------------------------------------------------------- durable episodes
# A parquet file is unreadable until its footer is written, and LeRobot appends several episodes
# to the same data, metadata and video files, writing the footers only in finalize(). So a power
# cut loses the whole session, and appending a video rewrites the file holding earlier episodes.
# arm-lab gives every episode its own files, through LeRobot's own file rotation (a size limit
# that the previous file always exceeds), and closes them right after the save.

DEFAULT_DATA_FILE_MB = 100  # LeRobot's own defaults, kept in meta/info.json
DEFAULT_VIDEO_FILE_MB = 200
_ALWAYS_ROTATE_MB = 1e-9  # LeRobot requires a positive limit


def _set_file_limits(info: Any, data_mb: float, video_mb: float) -> None:
    values = {"data_files_size_in_mb": data_mb, "video_files_size_in_mb": video_mb}
    for key, value in values.items():
        if isinstance(info, dict):  # 0.4; 0.7 has a dataclass
            info[key] = value
        else:
            setattr(info, key, value)


def _file_limits(info: Any) -> tuple[float, float]:
    get = info.__getitem__ if isinstance(info, dict) else lambda key: getattr(info, key)
    return get("data_files_size_in_mb"), get("video_files_size_in_mb")


@contextlib.contextmanager
def one_file_per_episode(dataset: Any) -> Iterator[None]:
    """Make the ``save_episode()`` inside start new files. After a successful save the normal
    limits are written back to meta/info.json."""
    info = dataset.meta.info
    before = _file_limits(info)
    _set_file_limits(info, _ALWAYS_ROTATE_MB, _ALWAYS_ROTATE_MB)
    try:
        yield
    finally:
        _set_file_limits(info, *before)
    try:
        from lerobot.datasets.io_utils import write_info
    except ImportError:  # 0.4
        from lerobot.datasets.utils import write_info
    write_info(info, dataset.meta.root)


def save_episode(dataset: Any) -> None:
    """``dataset.save_episode()`` encoding the cameras one after the other.

    Both lines (0.4 and 0.7) default to ``parallel_encoding=True``: with several cameras they
    encode in a process pool, where a spawned worker loses arm-lab's x264 patch and a forked one
    inherits our threads (deadlock risk).
    """
    dataset.save_episode(parallel_encoding=False)


def close_episode_files(dataset: Any) -> None:
    """Write the parquet footers of the saved episodes without finalizing the dataset.

    Only safe when every save runs inside ``one_file_per_episode``: LeRobot would otherwise
    reopen the closed file for the next episode and overwrite it.
    """
    if episode_writer(dataset) is dataset:  # 0.4
        dataset._close_writer()
    else:
        dataset.writer.close_writer()
    dataset.meta._close_writer()  # flushes the buffered episode rows first


# ---------------------------------------------------------------- follower


def send_action(robot: Any, action: dict[str, float]) -> dict[str, float]:
    """``robot.send_action`` without LeRobot's "every camera is open" requirement.

    LeRobot counts the robot as connected only while all its cameras are, and refuses to send
    otherwise, so a dropped or reconnecting camera would stop the arm. The goal itself only needs
    the motor bus, which raises on its own when it is closed. Both lines wrap the method with
    ``functools.wraps``, which keeps the undecorated function.
    """
    raw = getattr(type(robot).send_action, "__wrapped__", None)
    return raw(robot, action) if raw is not None else robot.send_action(action)

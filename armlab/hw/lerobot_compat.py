"""Which LeRobot releases arm-lab works with, and on which Python (docs/install.md).

LeRobot 0.7, from 0.7.1 on, on Python 3.12 or 3.13. LeRobot does not run on Python 3.14 yet (its
config parser, draccus, fails there: huggingface/lerobot#4509), so real arms need an older one; the
mock device and ``armlab connect`` work on any. arm-lab 0.2 was the last one for LeRobot 0.4 and
Python 3.10. What was recorded with it is still read, trained on and merged.

The version check never imports LeRobot: ``doctor`` and the agent use it before LeRobot is loaded.
The functions further down are called only once it is loaded. They hold what arm-lab does with
LeRobot's inner parts (motor bus, dataset writer), which another release may change.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import json
import logging
import re
import sys
import threading
from collections.abc import Iterator
from typing import Any

from armlab import installation
from armlab.streaming_video import EpisodeVideoEncoder, StreamingEncodeError

log = logging.getLogger(__name__)


MIN_VERSION, BELOW = (0, 7, 1), (0, 8)
MIN_PYTHON, MAX_PYTHON = (3, 12), (3, 13)  # the newest one LeRobot runs on (see above)
MOTOR_DRIVER = "rustypot"  # the module and the package LeRobot talks to Feetech servos with
RECOMMENDED_PYTHON = "3.12"
INSTALL_HINT = installation.how_to_add("lerobot")


def _release(version: str) -> tuple[int, int, int] | None:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version)  # "0.7.0rc1" -> (0, 7, 0)
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def fits(version: str) -> bool:
    release = _release(version)
    return release is not None and MIN_VERSION <= release and release[:2] < BELOW


def installed_version() -> str | None:
    try:
        return importlib.metadata.version("lerobot")
    except importlib.metadata.PackageNotFoundError:
        return None


def _dotted(numbers: tuple[int, ...]) -> str:
    return ".".join(map(str, numbers))


def problem(version: str | None, python: tuple[int, int] | None = None) -> str | None:
    """Why this LeRobot cannot drive the arms here, or None when it can.

    Used by ``doctor`` and before the first connect, so the user gets one clear sentence
    instead of an import error from deep inside LeRobot.
    """
    py = python or sys.version_info[:2]
    if py > MAX_PYTHON:
        return (
            f"LeRobot does not run on Python {_dotted(py)} yet; use Python "
            f"{RECOMMENDED_PYTHON} for real arms"
        )
    if version is None:
        return f"LeRobot is not installed in this Python environment: {INSTALL_HINT}"
    if not fits(version):
        return (
            f"LeRobot {version} is not supported; arm-lab needs {_dotted(MIN_VERSION)} or a newer "
            f"{_dotted(MIN_VERSION[:2])}.x"
        )
    if py < MIN_PYTHON:  # pip should not allow it, but a source checkout might
        return f"LeRobot {version} needs Python {_dotted(MIN_PYTHON)}+"
    return None


# ---------------------------------------------------------------- motor bus
# SerialMotorsBus on rustypot; ``bus._bus`` is the open rustypot Bus, or None when closed.


def port_is_open(bus: Any) -> bool:
    """The serial port is open, even if a failed disconnect left the bus half closed."""
    if getattr(bus, "_armlab_unreleased_port", None) is not None:
        return True
    return getattr(bus, "_bus", None) is not None


def force_close(bus: Any) -> bool:
    """Close the port without talking to the motors (the USB device may be gone)."""
    # LeRobot clears its connection fields even when close fails. Keep the old handle
    # until we can actually retry its close; a cleared logical flag is no release proof.
    pending = getattr(bus, "_armlab_unreleased_port", None)
    raw = pending if pending is not None else getattr(bus, "_bus", None)
    released = True
    if raw is not None:
        try:
            raw.close()
        except Exception as exc:  # noqa: BLE001
            log.debug("closing a dead port: %s", exc)
            released = False
        bus._bus = None  # LeRobot's own _close() keeps it set when close() raises
    bus._armlab_unreleased_port = None if released else raw
    return released


# ---------------------------------------------------------------- dataset writer


def encoder_kwargs(vcodec: str, x264_options: dict[str, str]) -> dict[str, Any]:
    """Video settings for ``LeRobotDataset.create``: an encoder config with ``preset`` and free
    codec options."""
    from lerobot.configs.video import RGBEncoderConfig

    if vcodec != "h264":
        return {"rgb_encoder": RGBEncoderConfig(vcodec=vcodec)}
    opts = dict(x264_options)
    preset = opts.pop("preset", None)
    return {"rgb_encoder": RGBEncoderConfig(vcodec="h264", preset=preset, extra_options=opts)}


class StreamingDatasetWriter:
    """Puts arm-lab's encoder in the place of LeRobot's streaming encoder, for one dataset."""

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
        self.writer = dataset.writer
        if not hasattr(self.writer, "_streaming_encoder"):
            raise StreamingEncodeError("Unsupported LeRobot streaming writer")
        self.ensure_available()
        self.encoder = EpisodeVideoEncoder(dataset.fps, video_shapes, x264_options, dataset.root)
        self.writer._streaming_encoder = self.encoder

    def add_frame(self, frame: dict) -> None:
        self.dataset.add_frame(frame)

    def save_episode(self) -> None:
        # Finish and verify all camera videos before LeRobot writes anything.
        buffer = self.writer.episode_buffer
        self.encoder.prepare_finish(buffer.get("size", 0) if buffer else 0)
        save_episode(self.dataset)

    def discard_episode(self) -> None:
        # No directory scans, disk work or join on the control thread. Always
        # reset the buffer, even when the first frame failed partway through.
        self.encoder.cancel_episode()
        self.writer.episode_buffer = self.writer._create_episode_buffer()

    def close(self) -> None:
        try:
            self.discard_episode()
        finally:
            # We own the encoder's lifetime. Finalize can close the parquet
            # writers independently, even if an encoder thread is stuck.
            self.writer._streaming_encoder = None
            try:
                self.encoder.close()
            finally:
                if not self.encoder.released:
                    with self._release_lock:
                        self._unreleased.add(self.encoder)


def open_for_append(path: Any, repo_id: str, image_writer_threads: int, video: dict) -> Any:
    """Reopen a finalized dataset to add episodes. The next save starts new files.

    LeRobot would try the Hugging Face Hub for a dataset with missing files, so call this only
    for a dataset that passed ``datasets_tools.validate``.
    """
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    return LeRobotDataset.resume(
        repo_id,
        root=path,
        image_writer_processes=0,
        image_writer_threads=image_writer_threads,
        batch_encoding_size=1,
        **video,
    )


def delete_episodes(path: Any, repo_id: str, episodes: list[int], target: Any) -> None:
    """LeRobot's ``delete_episodes``: writes the remaining episodes to ``target``."""
    from lerobot.datasets.dataset_tools import delete_episodes as delete
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    delete(LeRobotDataset(repo_id, root=path), episodes, output_dir=target, repo_id=repo_id)


def merge_datasets(paths: list[Any], repo_id: str, target: Any) -> None:
    """LeRobot's ``aggregate_datasets``: the episodes of ``paths``, in this order, in a new dataset
    at ``target``. Data and videos keep their files. Only for datasets that passed
    ``datasets_tools.validate``: LeRobot would ask the Hugging Face Hub for missing files."""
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
    writer = dataset.writer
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
    info.data_files_size_in_mb, info.video_files_size_in_mb = data_mb, video_mb


@contextlib.contextmanager
def one_file_per_episode(dataset: Any) -> Iterator[None]:
    """Make the ``save_episode()`` inside start new files. After a successful save the normal
    limits are written back to meta/info.json."""
    from lerobot.datasets.io_utils import write_info

    info = dataset.meta.info
    before = (info.data_files_size_in_mb, info.video_files_size_in_mb)
    _set_file_limits(info, _ALWAYS_ROTATE_MB, _ALWAYS_ROTATE_MB)
    try:
        yield
    finally:
        _set_file_limits(info, *before)
    write_info(info, dataset.meta.root)


def save_episode(dataset: Any) -> None:
    """``dataset.save_episode()`` encoding the cameras one after the other.

    LeRobot defaults to ``parallel_encoding=True``: with several cameras it encodes in a process
    pool, where a forked worker inherits our threads (deadlock risk).
    """
    dataset.save_episode(parallel_encoding=False)


def close_episode_files(dataset: Any) -> None:
    """Write the parquet footers of the saved episodes without finalizing the dataset.

    Only safe when every save runs inside ``one_file_per_episode``: LeRobot would otherwise
    reopen the closed file for the next episode and overwrite it.
    """
    dataset.writer.close_writer()
    dataset.meta._close_writer()  # flushes the buffered episode rows first


# ---------------------------------------------------------------- follower


def send_action(robot: Any, action: dict[str, float]) -> dict[str, float]:
    """``robot.send_action`` without LeRobot's "every camera is open" requirement.

    LeRobot counts the robot as connected only while all its cameras are, and refuses to send
    otherwise, so a dropped or reconnecting camera would stop the arm. The goal itself only needs
    the motor bus, which raises on its own when it is closed. LeRobot wraps the method with
    ``functools.wraps``, which keeps the undecorated function.
    """
    raw = getattr(type(robot).send_action, "__wrapped__", None)
    return raw(robot, action) if raw is not None else robot.send_action(action)

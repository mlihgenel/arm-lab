"""Exercise streaming video with real synthetic RGB frames and controlled encoder stalls."""

import importlib
import threading
import time
from fractions import Fraction

import numpy as np
import pytest

av = pytest.importorskip("av")

SHAPE = (32, 48, 3)
OPTIONS = {"preset": "veryfast", "threads": "2"}


def module():
    assert importlib.util.find_spec("armlab.streaming_video") is not None
    return importlib.import_module("armlab.streaming_video")


def make_encoder(tmp_path, shapes=None):
    return module().EpisodeVideoEncoder(30, shapes or {"front": SHAPE}, OPTIONS, tmp_path)


def image(value, shape=SHAPE):
    frame = np.empty(shape, dtype=np.uint8)
    frame[:] = value
    return frame


def finish(encoder, count):
    encoder.prepare_finish(count)
    return encoder.finish_episode()


def read_video(path):
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        assert stream.codec_context.name == "h264"
        assert stream.codec_context.pix_fmt == "yuv420p"
        assert stream.average_rate == 30
        assert stream.start_time == 0
        frames = list(container.decode(stream))
        assert stream.duration * stream.time_base == Fraction(len(frames), 30)
        assert [frame.pts * frame.time_base for frame in frames] == [
            Fraction(i, 30) for i in range(len(frames))
        ]
        keyframes = [i for i, frame in enumerate(frames) if frame.key_frame]
        assert keyframes[0] == 0
        assert max(np.diff([*keyframes, len(frames)])) <= 2
        return np.array([frame.to_ndarray(format="rgb24") for frame in frames])


def test_h264_round_trip_two_cameras_and_owned_frame_copies(tmp_path):
    encoder = make_encoder(tmp_path, {"front": SHAPE, "wrist": SHAPE})
    try:
        encoder.start_episode(["front", "wrist"], tmp_path, depth_video_keys=[])
        assert encoder.started_at <= time.time()
        frame = image(0)
        for i in range(6):
            frame[:] = 25 + 35 * i
            encoder.feed_frame("front", frame)
            frame[:] = 220 - 30 * i
            encoder.feed_frame("wrist", frame)
            frame[:] = 0
        results = finish(encoder, 6)
        front, wrist = (results[key][0] for key in ("front", "wrist"))
        assert front.parent != wrist.parent
        assert front.parent.parent == wrist.parent.parent == tmp_path
        assert front.parent.name.startswith("tmp")
        for path, expected in (
            (front, [25, 60, 95, 130, 165, 200]),
            (wrist, [220, 190, 160, 130, 100, 70]),
        ):
            frames = read_video(path)
            assert frames.shape == (6, *SHAPE)
            np.testing.assert_allclose(frames.mean(axis=(1, 2, 3)), expected, atol=5)
        assert not list(tmp_path.rglob("*.png"))
    finally:
        encoder.close()
    assert not list(tmp_path.iterdir())


def test_histogram_stats_are_rgb_spatial_samples_and_frame_count(tmp_path):
    shape = (480, 640, 3)
    encoder = make_encoder(tmp_path, {"front": shape})
    try:
        encoder.start_episode(["front"], tmp_path)
        samples = []
        for index in range(3):
            frame = image([15, 40, 80], shape)
            frame[::4, ::4] = [index * 30, 100 + index * 10, 250 - index * 50]
            samples.append(frame[::4, ::4].reshape(-1, 3))
            encoder.feed_frame("front", frame)
        path, stats = finish(encoder, 3)["front"]
        bitstream = path.read_bytes()
        for option in (b"keyint=2", b"crf=30.0", b"threads=2", b"subme=2", b"ref=1"):
            assert option in bitstream
        data = np.concatenate(samples).astype(np.float64)
        for key, expected in (
            ("min", data.min(axis=0)),
            ("max", data.max(axis=0)),
            ("mean", data.mean(axis=0)),
            ("std", data.std(axis=0)),
        ):
            assert stats[key].shape == (3,)
            np.testing.assert_allclose(stats[key], expected, atol=1e-10)
        np.testing.assert_array_equal(stats["count"], [3])
        for quantile in (1, 10, 50, 90, 99):
            np.testing.assert_allclose(
                stats[f"q{quantile:02d}"], np.quantile(data, quantile / 100, axis=0)
            )
    finally:
        encoder.close()


def test_queue_full_fails_without_waiting_and_cancels_episode(tmp_path, monkeypatch):
    streaming = module()
    entered, release = threading.Event(), threading.Event()
    original = streaming._write_frame

    def stalled(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(streaming, "_write_frame", stalled)
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        frame = image(40)
        encoder.feed_frame("front", frame)
        assert entered.wait(2)
        for _ in range(30):
            encoder.feed_frame("front", frame)
        start = time.perf_counter()
        with pytest.raises(streaming.StreamingEncodeError, match="queue full"):
            encoder.feed_frame("front", frame)
        assert time.perf_counter() - start < 1 / 60
        with pytest.raises(streaming.StreamingEncodeError, match="queue full"):
            encoder.prepare_finish(31)
    finally:
        release.set()
        encoder.close()
    assert not list(tmp_path.iterdir())


def test_cancel_and_immediate_retake_while_old_encoder_is_stalled(tmp_path, monkeypatch):
    streaming = module()
    entered, release = threading.Event(), threading.Event()
    original = streaming._write_frame

    def stalled(*args):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(streaming, "_write_frame", stalled)
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(10))
        assert entered.wait(2)
        for _ in range(30):
            encoder.feed_frame("front", image(10))
        start = time.perf_counter()
        encoder.cancel_episode()
        encoder.cancel_episode()
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(210))
        encoder.feed_frame("front", image(220))
        assert time.perf_counter() - start < 1 / 60
        release.set()
        path, stats = finish(encoder, 2)["front"]
        frames = read_video(path)
        np.testing.assert_allclose(frames.mean(axis=(1, 2, 3)), [210, 220], atol=5)
        assert list(tmp_path.rglob("*.mp4")) == [path]
        np.testing.assert_array_equal(stats["count"], [2])
        encoder.cancel_episode()  # LeRobot 0.4 calls this after consuming the result.
        assert path.exists()
    finally:
        release.set()
        encoder.close()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("operation", ["_write_frame", "_flush_video"])
def test_worker_error_is_reported_without_paths_or_partial_results(
    tmp_path, monkeypatch, operation
):
    streaming = module()

    def fail(*args):
        raise OSError(f"cannot access {tmp_path / 'private'}")

    monkeypatch.setattr(streaming, operation, fail)
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(25))
        with pytest.raises(streaming.StreamingEncodeError, match="encoder failed") as error:
            encoder.prepare_finish(1)
        assert str(tmp_path) not in str(error.value)
        with pytest.raises(streaming.StreamingEncodeError):
            encoder.finish_episode()
    finally:
        encoder.close()
    assert not list(tmp_path.iterdir())


def test_missing_camera_frame_rejects_whole_episode(tmp_path):
    streaming = module()
    encoder = make_encoder(tmp_path, {"front": SHAPE, "wrist": SHAPE})
    try:
        encoder.start_episode(["front", "wrist"], tmp_path)
        encoder.feed_frame("front", image(25))
        with pytest.raises(streaming.StreamingEncodeError, match="frame count"):
            encoder.prepare_finish(1)
    finally:
        encoder.close()
    assert not list(tmp_path.iterdir())


def test_frame_shape_dtype_and_budget_are_checked(tmp_path):
    streaming = module()
    with pytest.raises(streaming.StreamingEncodeError, match="memory budget"):
        make_encoder(tmp_path, {"front": (4096, 4096, 3)})
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        with pytest.raises(streaming.StreamingEncodeError, match="RGB frame"):
            encoder.feed_frame("front", image(20).astype(np.float32))
        with pytest.raises(streaming.StreamingEncodeError):
            encoder.prepare_finish(1)
    finally:
        encoder.close()


def test_memory_budget_limits_combined_camera_queues(tmp_path, monkeypatch):
    streaming = module()
    monkeypatch.setattr(streaming, "FRAME_MEMORY_BUDGET", 8 * int(np.prod(SHAPE)))
    entered, release = threading.Event(), threading.Event()
    original = streaming._write_frame

    def stalled(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(streaming, "_write_frame", stalled)
    encoder = make_encoder(tmp_path, {"front": SHAPE, "wrist": SHAPE})
    try:
        encoder.start_episode(["front", "wrist"], tmp_path)
        encoder.feed_frame("front", image(30))
        assert entered.wait(2)
        for _ in range(2):
            encoder.feed_frame("front", image(30))
        with pytest.raises(streaming.StreamingEncodeError, match="queue full"):
            encoder.feed_frame("front", image(30))
    finally:
        release.set()
        encoder.close()


def test_timed_out_encoder_cannot_be_replaced_or_repaired_until_released(tmp_path, monkeypatch):
    streaming = module()
    monkeypatch.setattr(streaming, "FINISH_TIMEOUT_S", 0.03)
    monkeypatch.setattr(streaming, "CLOSE_TIMEOUT_S", 0.03)
    monkeypatch.setattr(streaming, "CANCEL_TIMEOUT_S", 0.01)
    entered, release = threading.Event(), threading.Event()
    original = streaming._write_frame

    def stalled(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(streaming, "_write_frame", stalled)
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(30))
        assert entered.wait(2)
        with pytest.raises(streaming.StreamingEncodeError, match="finish timed out"):
            encoder.prepare_finish(1)
        encoder.cancel_episode()
        monkeypatch.setattr(streaming, "CANCEL_TIMEOUT_S", 0)
        with pytest.raises(streaming.StreamingEncodeError, match="unavailable"):
            encoder.start_episode(["front"], tmp_path)
        with pytest.raises(streaming.StreamingEncodeError, match="close timed out"):
            encoder.close()
        assert not encoder.released
        assert list(tmp_path.iterdir())  # still owned by the blocked encoder thread
    finally:
        release.set()
        monkeypatch.setattr(streaming, "CLOSE_TIMEOUT_S", 5)
        encoder.close()
    assert encoder.released
    assert not list(tmp_path.iterdir())


def test_completed_video_can_be_moved_before_the_next_episode(tmp_path):
    encoder = make_encoder(tmp_path)
    try:
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(40))
        first = finish(encoder, 1)["front"][0]
        saved = tmp_path / "saved.mp4"
        first.rename(saved)
        first.parent.rmdir()
        original = saved.read_bytes()
        encoder.start_episode(["front"], tmp_path)
        encoder.feed_frame("front", image(220))
        second = finish(encoder, 1)["front"][0]
        assert second.parent != first.parent
        np.testing.assert_allclose(read_video(second).mean(), 220, atol=5)
    finally:
        encoder.close()
    assert saved.read_bytes() == original
    assert list(tmp_path.iterdir()) == [saved]

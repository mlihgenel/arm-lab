import io
import subprocess
import sys
import threading
import time
from dataclasses import replace

import pytest

from armlab import clips, episodes
from tests.episode_fixture import grey, make_dataset

av = pytest.importorskip("av")


@pytest.mark.parametrize(
    ("frames", "count", "wanted"), [(100, 4, [0, 33, 66, 99]), (3, 8, [0, 1, 2]), (100, 1, [99])]
)
def test_moments(frames, count, wanted):
    from armlab import stills

    assert stills.moments(frames, count) == wanted


def test_shared_video(tmp_path):
    from armlab import stills

    root = make_dataset(tmp_path / "ds", lengths=(20, 3))
    segment = episodes.video_segment(root, 1, "front")
    maker = stills.Stills(lambda: False)
    try:
        found = maker.take(segment, 8)
        assert len(found) == 3
        for i, (seconds, jpeg) in enumerate(found):
            assert seconds == pytest.approx(i / segment.fps)
            with av.open(io.BytesIO(jpeg), format="mjpeg") as source:
                frame = next(source.decode(video=0))
                assert (frame.width, frame.height) == (128, 96)
                assert abs(frame.to_ndarray(format="rgb24").mean() - grey(20 + i)) < 4
        for file in (tmp_path / "missing", tmp_path / "bad"):
            if file.name == "bad":
                file.write_text("not video")
            with pytest.raises(episodes.EpisodeError, match=clips.UNREADABLE):
                maker.take(replace(segment, file=file), 1)
    finally:
        maker.close()
    with pytest.raises(episodes.EpisodeError, match=clips.CLOSED):
        maker.take(segment, 1)


@pytest.mark.parametrize("closing", [False, True])
def test_running_child_is_reaped(tmp_path, monkeypatch, closing):
    from armlab import stills

    segment = episodes.video_segment(make_dataset(tmp_path / "ds"), 0, "front")
    recording = threading.Event()
    maker = stills.Stills(recording.is_set)
    recording.set()
    with pytest.raises(episodes.EpisodeError, match="Pictures are taken"):
        maker.take(segment, 1)
    recording.clear()
    children = []

    def start(*args, **kwargs):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"], stdout=subprocess.PIPE
        )
        children.append(child)
        return child

    monkeypatch.setattr(maker, "_start", start)
    errors = []

    def take():
        try:
            maker.take(segment, 1)
        except episodes.EpisodeError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=take)
    thread.start()
    try:
        until = time.monotonic() + 3
        while not children and time.monotonic() < until:
            time.sleep(0.01)
        assert children
        if closing:
            maker.close()
        else:
            recording.set()
        thread.join(2)
        assert not thread.is_alive()
        assert children[0].poll() is not None
        assert errors and (clips.CLOSED if closing else "Pictures are taken") in errors[0]
    finally:
        maker.close()
        thread.join(3)


@pytest.mark.parametrize(
    ("width", "height", "expected"), [(1024, 768, (512, 384)), (768, 1024, (384, 512))]
)
def test_large_pictures_keep_aspect_ratio(tmp_path, width, height, expected):
    import numpy as np

    from armlab import stills

    file = tmp_path / "large.mp4"
    with av.open(str(file), "w") as out:
        stream = out.add_stream("libx264", 30)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        out.mux(
            stream.encode(
                av.VideoFrame.from_ndarray(
                    np.zeros((height, width, 3), dtype=np.uint8), format="rgb24"
                )
            )
        )
        out.mux(stream.encode())
    maker = stills.Stills(lambda: False)
    try:
        [(seconds, picture)] = maker.take(episodes.Segment(file, 0, 1 / 30, 1, 30), 1)
        assert seconds == 0
        with av.open(io.BytesIO(picture), format="mjpeg") as source:
            frame = next(source.decode(video=0))
            assert (frame.width, frame.height) == expected
    finally:
        maker.close()


def test_three_requests_wait_and_read_their_own_frames(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from armlab import stills

    root = make_dataset(tmp_path / "ds", lengths=(4, 5, 6))
    maker = stills.Stills(lambda: False)
    original = maker._start
    children = []
    together = threading.Barrier(3)

    def start(segment, at):
        assert all(child.poll() is not None for child in children)
        child = original(segment, at)
        children.append(child)
        return child

    monkeypatch.setattr(maker, "_start", start)

    def take(index):
        segment = episodes.video_segment(root, index, "front")
        together.wait(timeout=5)
        return maker.take(segment, 1)

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            found = list(pool.map(take, range(3)))
        assert len(children) == 3
        for index, (last, length) in enumerate(((3, 4), (8, 5), (14, 6))):
            [(seconds, jpeg)] = found[index]
            assert seconds == pytest.approx((length - 1) / 30)
            with av.open(io.BytesIO(jpeg), format="mjpeg") as source:
                frame = next(source.decode(video=0))
                assert abs(frame.to_ndarray(format="rgb24").mean() - grey(last)) < 4
    finally:
        maker.close()


@pytest.mark.parametrize("reason", ["recording", "close", "timeout"])
def test_waiting_request_can_end_before_its_turn(tmp_path, monkeypatch, reason):
    from concurrent.futures import ThreadPoolExecutor

    from armlab import stills

    segment = episodes.video_segment(make_dataset(tmp_path / "ds"), 0, "front")
    recording = threading.Event()
    maker = stills.Stills(recording.is_set)
    started = threading.Event()
    waiting = threading.Event()
    children = []
    check = maker._check

    def start(*args):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"], stdout=subprocess.PIPE
        )
        children.append(child)
        started.set()
        return child

    def checked():
        if threading.current_thread().name == "waiting":
            waiting.set()
        check()

    monkeypatch.setattr(maker, "_start", start)
    monkeypatch.setattr(maker, "_check", checked)
    if reason == "timeout":
        monkeypatch.setattr(stills, "WAIT_S", 0.15, raising=False)

    def queued():
        threading.current_thread().name = "waiting"
        return maker.take(segment, 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        active = pool.submit(maker.take, segment, 1)
        try:
            assert started.wait(3)
            pending = pool.submit(queued)
            assert waiting.wait(3)
            time.sleep(0.03)
            assert not pending.done()
            if reason == "recording":
                recording.set()
                expected = stills.RECORDING
            elif reason == "close":
                maker.close()
                expected = clips.CLOSED
            else:
                expected = "Other pictures are still being prepared. Ask again in a moment."
            with pytest.raises(episodes.EpisodeError, match=expected):
                pending.result(timeout=2)
            assert len(children) == 1
            if reason == "timeout":
                assert not active.done()
        finally:
            maker.close()
        with pytest.raises(episodes.EpisodeError):
            active.result(timeout=2)
        assert children[0].poll() is not None


def test_missing_av_explanation_reaches_parent(tmp_path, monkeypatch):
    from armlab import stills
    from armlab.hw.lerobot_compat import INSTALL_HINT

    segment = episodes.video_segment(make_dataset(tmp_path / "ds"), 0, "front")
    real = stills.oscompat.module_command
    code = """
import builtins, sys
from armlab import stills
original = builtins.__import__
def no_av(name, *args, **kwargs):
    if name == "av":
        raise ImportError("no av")
    return original(name, *args, **kwargs)
builtins.__import__ = no_av
sys.exit(stills.main())
"""

    def command(name):
        if name == "armlab.stills":
            return [sys.executable, "-c", code]
        return real(name)

    monkeypatch.setattr(stills.oscompat, "module_command", command)
    maker = stills.Stills(lambda: False)
    try:
        with pytest.raises(episodes.EpisodeError) as error:
            maker.take(segment, 1)
        assert str(error.value) == f"Video needs LeRobot's packages: {INSTALL_HINT}"
    finally:
        maker.close()

"""One episode cut out of a shared video file, frame for frame."""

from __future__ import annotations

import os
import sys
import threading

import numpy as np
import pytest

from armlab import clips, episodes
from tests.episode_fixture import grey, make_dataset

av = pytest.importorskip("av")


def idle() -> bool:
    return False


def busy() -> bool:
    return True


@pytest.fixture
def root(tmp_path):
    return make_dataset(tmp_path / "ds")


def levels(path) -> list[float]:
    with av.open(str(path)) as video:
        return [float(np.mean(f.to_ndarray(format="rgb24"))) for f in video.decode(video=0)]


@pytest.mark.parametrize(
    "index,camera,first", [(0, "front", 0), (1, "front", 20), (2, "wrist", 50)]
)
def test_a_clip_holds_exactly_its_episodes_frames(root, tmp_path, index, camera, first):
    segment = episodes.video_segment(root, index, camera)
    clip = clips.ClipMaker(tmp_path / "cache").get("id", segment, recording=idle)
    got = levels(clip)
    assert len(got) == segment.frames
    for i, level in enumerate(got):
        assert abs(level - grey(first + i, camera)) < 3, (i, level)


def test_a_clip_with_missing_frames_is_refused_and_leaves_nothing(root, tmp_path):
    segment = episodes.video_segment(root, 2, "front")
    short = episodes.Segment(segment.file, segment.start, segment.end, 11, segment.fps)
    maker = clips.ClipMaker(tmp_path / "cache")
    with pytest.raises(episodes.EpisodeError, match="10 frames instead of 11"):
        maker.get("id", short, recording=idle)
    assert list((tmp_path / "cache").iterdir()) == []


def test_recording_serves_a_made_clip_and_makes_no_new_one(root, tmp_path):
    maker = clips.ClipMaker(tmp_path / "cache")
    made = episodes.video_segment(root, 0, "front")
    path = maker.get("id", made, recording=idle)
    assert maker.get("id", made, recording=busy) == path
    with pytest.raises(episodes.EpisodeError, match="recording"):
        maker.get("id", episodes.video_segment(root, 1, "front"), recording=busy)


def test_a_changed_video_file_makes_a_new_clip(root, tmp_path):
    maker = clips.ClipMaker(tmp_path / "cache")
    segment = episodes.video_segment(root, 0, "front")
    first = maker.get("id", segment, recording=idle)
    os.utime(segment.file, ns=(1, 1))
    assert maker.get("id", segment, recording=idle) != first


def test_a_new_selection_stops_the_running_encode(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    started = threading.Event()
    real = maker._command

    def command(segment, part):
        if segment.frames == 20:  # the first choice never finishes by itself
            started.set()
            return [sys.executable, "-c", "import time; time.sleep(60)"]
        return real(segment, part)

    monkeypatch.setattr(maker, "_command", command)
    failed = []

    def first():
        try:
            maker.get("id", episodes.video_segment(root, 0, "front"), recording=idle)
        except episodes.EpisodeError as exc:
            failed.append(str(exc))

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(5)
    assert maker.get("id", episodes.video_segment(root, 1, "front"), recording=idle).is_file()
    thread.join(10)
    assert not thread.is_alive() and "another episode" in failed[0]


def test_the_oldest_clips_go_when_the_cache_is_full(root, tmp_path):
    cache = tmp_path / "cache"
    old = clips.ClipMaker(cache).get("id", episodes.video_segment(root, 0, "front"), recording=idle)
    os.utime(old, (1, 1))
    new = clips.ClipMaker(cache, max_bytes=1).get(
        "id", episodes.video_segment(root, 1, "front"), recording=idle
    )
    assert new.is_file() and not old.exists()


def size(path) -> tuple[int, int]:
    with av.open(str(path)) as video:
        return video.streams.video[0].width, video.streams.video[0].height


def test_a_small_video_is_not_enlarged(root, tmp_path):
    clip = clips.ClipMaker(tmp_path / "cache").get(
        "id", episodes.video_segment(root, 2, "front"), recording=idle
    )
    assert size(clip) == (128, 96)


def test_a_width_change_makes_a_new_clip(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    segment = episodes.video_segment(root, 2, "front")
    first = maker.get("id", segment, recording=idle)
    monkeypatch.setattr(clips, "WIDTH", 64)
    second = maker.get("id", segment, recording=idle)
    assert second != first and size(second) == (64, 48) and size(first) == (128, 96)


def test_every_moment_of_a_clip_is_near_a_whole_picture(tmp_path):
    """A browser goes to a moment by decoding from the last whole picture."""
    source = tmp_path / "still.mp4"  # nothing moves: the encoder sees no reason for a whole picture
    with av.open(str(source), "w") as out:
        stream = out.add_stream("libx264", 30)
        stream.width, stream.height, stream.pix_fmt = 128, 96, "yuv420p"
        for _ in range(70):
            image = np.full((96, 128, 3), 90, np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    segment = episodes.Segment(source, 0.0, 70 / 30, 70, 30.0)
    clip = clips.ClipMaker(tmp_path / "cache").get("id", segment, recording=idle)
    with av.open(str(clip)) as video:
        whole = [i for i, f in enumerate(video.decode(video=0)) if f.key_frame]
    assert whole[0] == 0 and max(np.diff([*whole, 70])) <= 15


def _fetch(maker, segment, results, errors):
    def run():
        try:
            results.append(maker.get("id", segment, recording=idle))
        except episodes.EpisodeError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_the_cameras_of_one_episode_do_not_stop_each_other(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    results, errors = [], []
    front = _fetch(maker, episodes.video_segment(root, 0, "front"), results, errors)
    assert _wait_for(started.exists)
    wrist = _fetch(maker, episodes.video_segment(root, 0, "wrist"), results, errors)
    assert _wait_for(lambda: maker.waiting == 1)
    assert len(starts) == 1  # one at a time
    release.touch()
    front.join(10)
    wrist.join(10)
    assert errors == [] and len(set(results)) == 2 and all(p.is_file() for p in results)


def test_another_episode_also_stops_the_cameras_that_wait(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    results, errors, chosen = [], [], []
    old = [_fetch(maker, episodes.video_segment(root, 0, "front"), results, errors)]
    assert _wait_for(started.exists)
    old.append(_fetch(maker, episodes.video_segment(root, 0, "wrist"), results, errors))
    assert _wait_for(lambda: maker.waiting == 1)
    new = _fetch(maker, episodes.video_segment(root, 1, "front"), chosen, errors)
    for thread in old:
        thread.join(10)
    release.touch()
    new.join(10)
    assert results == [] and len(errors) == 2 and all("another episode" in e for e in errors)
    assert len(chosen) == 1 and len(starts) == 2  # nothing was made for the one that waited


def test_nothing_starts_after_the_agent_closes(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, _ = _hold_encode(maker, tmp_path, monkeypatch)
    results, errors = [], []
    threads = [_fetch(maker, episodes.video_segment(root, 0, "front"), results, errors)]
    assert _wait_for(started.exists)
    threads.append(_fetch(maker, episodes.video_segment(root, 0, "wrist"), results, errors))
    assert _wait_for(lambda: maker.waiting == 1)
    maker.close()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert results == [] and len(errors) == 2 and len(starts) == 1
    with pytest.raises(episodes.EpisodeError):
        maker.get("id", episodes.video_segment(root, 1, "front"), recording=idle)
    assert len(starts) == 1


def test_a_recording_that_starts_meanwhile_stops_the_one_that_waits(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    results, errors = [], []
    recording = threading.Event()
    front = _fetch(maker, episodes.video_segment(root, 0, "front"), results, errors)
    assert _wait_for(started.exists)

    def wrist():
        try:
            maker.get("id", episodes.video_segment(root, 0, "wrist"), recording=recording.is_set)
        except episodes.EpisodeError as exc:
            errors.append(str(exc))

    second = threading.Thread(target=wrist)
    second.start()
    assert _wait_for(lambda: maker.waiting == 1)
    recording.set()
    release.touch()
    front.join(10)
    second.join(10)
    assert len(results) == 1 and len(starts) == 1 and "recording" in errors[0]


def _hold_encode(maker, tmp_path, monkeypatch):
    """Pause the child encode until ``release`` is called; track how many started."""
    starts: list = []
    started = tmp_path / "started"
    release = tmp_path / "release"
    real = maker._command

    def command(segment, part):
        starts.append(part)
        script = (
            "import pathlib, sys, time\n"
            "from armlab import clips\n"
            f"pathlib.Path({str(started)!r}).touch()\n"
            f"while not pathlib.Path({str(release)!r}).exists():\n"
            "    time.sleep(0.01)\n"
            "sys.exit(clips.main(sys.argv[1:]))\n"
        )
        return [sys.executable, "-c", script, *real(segment, part)[3:]]

    monkeypatch.setattr(maker, "_command", command)
    return starts, started, release


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_same_clip_requested_twice_shares_the_running_encode(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    segment = episodes.video_segment(root, 0, "front")
    results: list = []
    errors: list[str] = []

    def fetch():
        try:
            results.append(maker.get("id", segment, recording=idle))
        except episodes.EpisodeError as exc:
            errors.append(str(exc))

    first = threading.Thread(target=fetch)
    second = threading.Thread(target=fetch)
    first.start()
    assert _wait_for(started.exists)
    second.start()
    assert _wait_for(lambda: maker.waiting == 1)
    release.touch()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert errors == []
    assert len(starts) == 1
    assert len(results) == 2 and results[0] == results[1] and results[0].is_file()


def test_same_clip_requested_twice_reports_the_same_failure(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    segment = episodes.video_segment(root, 2, "front")
    short = episodes.Segment(segment.file, segment.start, segment.end, 11, segment.fps)
    errors: list[str] = []

    def fetch():
        try:
            maker.get("id", short, recording=idle)
        except episodes.EpisodeError as exc:
            errors.append(str(exc))

    first = threading.Thread(target=fetch)
    second = threading.Thread(target=fetch)
    first.start()
    assert _wait_for(started.exists)
    second.start()
    assert _wait_for(lambda: maker.waiting == 1)
    release.touch()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert len(starts) == 1
    assert len(errors) == 2 and errors[0] == errors[1] and "10 frames instead of 11" in errors[0]
    assert list((tmp_path / "cache").iterdir()) == []


def test_same_clip_unexpected_error_hides_internal_paths(root, tmp_path, monkeypatch):
    maker = clips.ClipMaker(tmp_path / "cache")
    starts, started, release = _hold_encode(maker, tmp_path, monkeypatch)
    segment = episodes.video_segment(root, 0, "front")

    def boom(src, dst):
        raise OSError(f"cannot rename {src} to {dst}")

    monkeypatch.setattr(clips.os, "replace", boom)
    first_exc: list[BaseException] = []
    second_exc: list[BaseException] = []

    def run(bucket):
        try:
            maker.get("id", segment, recording=idle)
        except BaseException as exc:
            bucket.append(exc)

    first = threading.Thread(target=run, args=(first_exc,))
    second = threading.Thread(target=run, args=(second_exc,))
    first.start()
    assert _wait_for(started.exists)
    second.start()
    assert _wait_for(lambda: maker.waiting == 1)
    release.touch()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert isinstance(first_exc[0], OSError)
    assert isinstance(second_exc[0], episodes.EpisodeError)
    assert str(tmp_path) not in str(second_exc[0])
    assert str(second_exc[0]) == "The video could not be read."

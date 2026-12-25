"""One episode cut out of a shared video file, frame for frame."""

from __future__ import annotations

import os
import sys
import time

import numpy as np
import pytest

from armlab import clips, episodes
from tests.episode_fixture import grey, make_dataset

av = pytest.importorskip("av")


@pytest.fixture
def root(tmp_path):
    return make_dataset(tmp_path / "ds")


@pytest.fixture
def new_maker(tmp_path):
    """Makers that are closed again."""
    made = []

    def new(recording=lambda: False, **options):
        made.append(clips.ClipMaker(tmp_path / "cache", recording, **options))
        return made[-1]

    yield new
    for maker in made:
        maker.close()


def levels(path) -> list[float]:
    with av.open(str(path)) as video:
        return [float(np.mean(f.to_ndarray(format="rgb24"))) for f in video.decode(video=0)]


def size(path) -> tuple[int, int]:
    with av.open(str(path)) as video:
        return video.streams.video[0].width, video.streams.video[0].height


def wait_for(predicate, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while not (found := predicate()):
        assert time.monotonic() < deadline, "it did not happen"
        time.sleep(0.01)
    return found


def made(maker, segment, dataset="id"):
    """Ask until it is there, as the panel does."""
    return wait_for(lambda: maker.ask(dataset, segment))


def error(maker, segment, dataset="id") -> str:
    def refused():
        try:
            maker.ask(dataset, segment)
        except episodes.EpisodeError as exc:
            return str(exc)

    return wait_for(refused)


class Held:
    """Encodes that start and then wait until ``release``."""

    def __init__(self, maker, folder, monkeypatch) -> None:
        self.folder = folder / "held"
        self.folder.mkdir()
        self.starts: list = []
        real = maker._command

        def command(segment, part):
            self.starts.append(segment)
            script = (
                "import pathlib, sys, time\n"
                "from armlab import clips\n"
                f"folder = pathlib.Path({str(self.folder)!r})\n"
                f"(folder / 'started{len(self.starts)}').touch()\n"
                "while not (folder / 'release').exists():\n"
                "    time.sleep(0.01)\n"
                "sys.exit(clips.main(sys.argv[1:]))\n"
            )
            return [sys.executable, "-c", script, *real(segment, part)[3:]]

        monkeypatch.setattr(maker, "_command", command)

    def started(self, count=1) -> bool:
        return (self.folder / f"started{count}").exists()

    def release(self) -> None:
        (self.folder / "release").touch()


@pytest.mark.parametrize(
    "index,camera,first", [(0, "front", 0), (1, "front", 20), (2, "wrist", 50)]
)
def test_a_clip_holds_exactly_its_episodes_frames(root, new_maker, index, camera, first):
    segment = episodes.video_segment(root, index, camera)
    got = levels(made(new_maker(), segment))
    assert len(got) == segment.frames
    for i, level in enumerate(got):
        assert abs(level - grey(first + i, camera)) < 3, (i, level)


def test_a_clip_with_missing_frames_is_refused_and_leaves_nothing(root, new_maker, tmp_path):
    segment = episodes.video_segment(root, 2, "front")
    short = episodes.Segment(segment.file, segment.start, segment.end, 11, segment.fps)
    assert "10 frames instead of 11" in error(new_maker(), short)
    assert list((tmp_path / "cache").iterdir()) == []


def test_a_failure_is_told_once_and_then_tried_again(root, new_maker, tmp_path, monkeypatch):
    maker = new_maker()
    segment = episodes.video_segment(root, 0, "front")
    real = maker._command
    broken = [sys.executable, "-c", "print('It broke.'); raise SystemExit(1)"]
    monkeypatch.setattr(maker, "_command", lambda *_: broken)
    assert error(maker, segment) == "It broke."
    monkeypatch.setattr(maker, "_command", real)
    assert made(maker, segment).is_file()


def test_a_changed_video_width_or_frame_rate_makes_a_new_clip(root, new_maker, monkeypatch):
    maker = new_maker()
    segment = episodes.video_segment(root, 2, "front")
    found = [made(maker, segment)]
    os.utime(segment.file, ns=(1, 1))
    found.append(made(maker, segment))
    monkeypatch.setattr(clips, "WIDTH", 64)
    found.append(made(maker, segment))
    assert [size(path) for path in found] == [(128, 96), (128, 96), (64, 48)]
    values = (segment.file, segment.start, segment.end, segment.frames)
    assert maker._key("id", episodes.Segment(*values, 30.0)) != maker._key(
        "id", episodes.Segment(*values, 60.0)
    )
    assert len(set(found)) == 3


def test_every_moment_of_a_clip_is_near_a_whole_picture(new_maker, tmp_path):
    """A browser goes to a moment by decoding from the last whole picture."""
    source = tmp_path / "still.mp4"  # nothing moves: the encoder sees no reason for a whole picture
    with av.open(str(source), "w") as out:
        stream = out.add_stream("libx264", 30)
        stream.width, stream.height, stream.pix_fmt = 128, 96, "yuv420p"
        for _ in range(70):
            image = np.full((96, 128, 3), 90, np.uint8)
            out.mux(stream.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        out.mux(stream.encode())
    clip = made(new_maker(), episodes.Segment(source, 0.0, 70 / 30, 70, 30.0))
    with av.open(str(clip)) as video:
        whole = [i for i, f in enumerate(video.decode(video=0)) if f.key_frame]
    assert whole[0] == 0 and max(np.diff([*whole, 70])) <= 15


def test_the_oldest_clips_go_when_the_cache_is_full(root, new_maker):
    old = made(new_maker(), episodes.video_segment(root, 0, "front"))
    os.utime(old, (1, 1))
    new = made(new_maker(max_bytes=1), episodes.video_segment(root, 1, "front"))
    wait_for(lambda: not old.exists())  # just after the new one is there
    assert new.is_file()


def test_a_clip_that_was_just_asked_for_is_not_pruned(root, new_maker):
    """Its answer may not have been sent yet."""
    maker = new_maker(max_bytes=1)
    first = made(maker, episodes.video_segment(root, 0, "front"))
    second = made(maker, episodes.video_segment(root, 1, "front"))
    maker._prune(keep=second)
    assert first.is_file()
    os.utime(first, (time.time() - 120,) * 2)
    maker._prune(keep=second)
    assert not first.exists()


def test_a_clip_asked_for_while_old_ones_are_pruned_stays(root, new_maker, monkeypatch):
    maker = new_maker(max_bytes=1)
    segment = episodes.video_segment(root, 0, "front")
    first = made(maker, segment)
    second = made(maker, episodes.video_segment(root, 1, "front"))
    os.utime(first, (time.time() - 120,) * 2)
    files = list(maker.cache.iterdir())

    def looked_through(_folder):
        yield from files
        assert maker.ask("id", segment) == first  # after its time was read

    monkeypatch.setattr(type(maker.cache), "iterdir", looked_through)
    maker._prune(keep=second)
    assert first.is_file()


def test_a_clip_runs_at_the_exact_rate_of_the_recording(root, new_maker):
    whole = episodes.video_segment(root, 1, "front")
    fps = 30000 / 1001
    clip = made(new_maker(), episodes.Segment(whole.file, whole.start, whole.end, 30, fps))
    with av.open(str(clip)) as video:
        times = [float(f.pts * f.time_base) for f in video.decode(video=0)]
    assert times == pytest.approx([i / fps for i in range(30)], abs=1e-4)


def test_asking_never_waits_for_the_encode(root, new_maker, tmp_path, monkeypatch):
    """A request that waited would hold one of the few connections a browser has to the agent,
    and the emergency stop needs one."""
    maker = new_maker()
    held = Held(maker, tmp_path, monkeypatch)
    segment = episodes.video_segment(root, 0, "front")
    assert maker.ask("id", segment) is None
    wait_for(held.started)
    began = time.monotonic()
    for _ in range(50):
        assert maker.ask("id", segment) is None
    assert time.monotonic() - began < 1
    assert len(held.starts) == 1  # and one encode serves all who ask
    held.release()
    assert made(maker, segment).is_file()


def test_the_cameras_of_an_episode_take_turns(root, new_maker, tmp_path, monkeypatch):
    maker = new_maker()
    held = Held(maker, tmp_path, monkeypatch)
    pair = [episodes.video_segment(root, 0, camera) for camera in ("front", "wrist")]
    assert [maker.ask("id", segment) for segment in pair] == [None, None]
    wait_for(held.started)
    time.sleep(0.2)
    assert len(held.starts) == 1
    held.release()
    assert len({made(maker, segment) for segment in pair}) == 2


def test_a_clip_nobody_asks_for_any_more_gives_way(root, new_maker, tmp_path, monkeypatch):
    monkeypatch.setattr(clips, "FORGOTTEN_S", 0.3)
    maker = new_maker()
    held = Held(maker, tmp_path, monkeypatch)
    front, wrist = (episodes.video_segment(root, 0, camera) for camera in ("front", "wrist"))
    chosen = episodes.video_segment(root, 1, "front")
    maker.ask("id", front)
    wait_for(held.started)
    maker.ask("id", wrist)
    wait_for(lambda: maker.ask("id", chosen) or held.started(2))  # only this one is still wanted
    held.release()
    assert made(maker, chosen).is_file()
    assert [segment.frames for segment in held.starts] == [20, 30]  # wrist never began
    assert made(maker, front).is_file()  # and it can be asked for again


def test_a_clip_that_is_still_wanted_is_not_stopped_by_another(
    root, new_maker, tmp_path, monkeypatch
):
    """Two tabs with an episode each: both get theirs."""
    monkeypatch.setattr(clips, "FORGOTTEN_S", 0.5)
    maker = new_maker()
    held = Held(maker, tmp_path, monkeypatch)
    pair = [episodes.video_segment(root, index, "front") for index in (0, 1)]
    began = time.monotonic()
    while (passed := time.monotonic() - began) < 1.2:
        assert maker.ask("id", pair[0]) is None
        if passed > 0.3:  # the second tab is opened later
            assert maker.ask("id", pair[1]) is None
        time.sleep(0.02)
    assert len(held.starts) == 1
    held.release()
    assert all(made(maker, segment).is_file() for segment in pair)


def test_the_last_clip_is_finished_when_nobody_waits_for_another(
    root, new_maker, tmp_path, monkeypatch
):
    monkeypatch.setattr(clips, "FORGOTTEN_S", 0.2)
    maker = new_maker()
    maker.ask("id", episodes.video_segment(root, 0, "front"))
    wait_for(lambda: list((tmp_path / "cache").glob("*.mp4")))


def test_while_recording_only_a_clip_that_is_there_is_shown(root, new_maker):
    recording = []
    maker = new_maker(lambda: bool(recording))
    ready = episodes.video_segment(root, 0, "front")
    path = made(maker, ready)
    recording.append(True)
    assert maker.ask("id", ready) == path
    with pytest.raises(episodes.EpisodeError, match="recording"):
        maker.ask("id", episodes.video_segment(root, 1, "front"))


def test_a_recording_that_begins_stops_the_encode(root, new_maker, tmp_path, monkeypatch):
    recording = []
    maker = new_maker(lambda: bool(recording))
    held = Held(maker, tmp_path, monkeypatch)
    maker.ask("id", episodes.video_segment(root, 0, "front"))
    maker.ask("id", episodes.video_segment(root, 0, "wrist"))
    wait_for(held.started)
    recording.append(True)
    wait_for(lambda: not list((tmp_path / "cache").iterdir()) and maker._child is None)
    held.release()
    time.sleep(0.2)
    assert len(held.starts) == 1 and list((tmp_path / "cache").iterdir()) == []


def test_nothing_runs_after_the_agent_closes(root, new_maker, tmp_path, monkeypatch):
    maker = new_maker()
    held = Held(maker, tmp_path, monkeypatch)
    for camera in ("front", "wrist"):
        maker.ask("id", episodes.video_segment(root, 0, camera))
    wait_for(held.started)
    child = maker._child
    began = time.monotonic()
    maker.close()
    assert time.monotonic() - began < 3
    assert child.poll() is not None and not maker._thread.is_alive()
    assert len(held.starts) == 1 and list((tmp_path / "cache").iterdir()) == []
    with pytest.raises(episodes.EpisodeError):
        maker.ask("id", episodes.video_segment(root, 1, "front"))


@pytest.mark.parametrize("where", ["replace", "Popen"])
def test_an_unexpected_error_hides_internal_paths_and_is_not_the_end(
    root, new_maker, tmp_path, monkeypatch, where
):
    maker = new_maker()
    segment = episodes.video_segment(root, 0, "front")

    def boom(*_args, **_options):
        raise OSError(f"cannot do it in {tmp_path}")

    with monkeypatch.context() as patched:
        patched.setattr(clips.os if where == "replace" else clips.subprocess, where, boom)
        assert error(maker, segment) == "The video could not be read."
    assert made(maker, segment).is_file()


def test_a_computer_that_refuses_a_low_priority_still_makes_clips(root, tmp_path, monkeypatch):
    def refuse(_):
        raise PermissionError("not permitted")

    monkeypatch.setattr(clips.os, "nice", refuse, raising=False)
    segment = episodes.video_segment(root, 0, "front")
    out = tmp_path / "out.mp4"
    values = (segment.file, out, segment.start, segment.end, segment.frames, segment.fps, 640)
    assert clips.main([*map(str, values)]) == 0 and len(levels(out)) == 20

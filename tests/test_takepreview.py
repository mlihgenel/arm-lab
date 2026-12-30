"""The small pictures of the take that waits for a decision."""

from __future__ import annotations

import json
import struct
import threading
import time

import pytest
from fastapi.testclient import TestClient

from armlab.agent.runtime import AgentRuntime
from armlab.protocol import Ack, CommandType, State
from armlab.takepreview import TakePreview, pack
from armlab.web.app import create_app
from tests.test_recording import setup, short_episodes, wait_phase  # noqa: F401
from tests.test_worker_review import begin, take

C = CommandType


@pytest.fixture(autouse=True)
def pictures(monkeypatch):
    monkeypatch.setattr("armlab.preview.encode_jpeg", lambda *_, **__: b"jpeg")


def test_a_long_take_is_thinned_evenly():
    kept = TakePreview(max_frames=600)
    for n in range(10_000):
        kept.add(str(n).encode(), n / 30)
    times, frames = kept.read()
    assert len(times) == len(frames) <= 601  # the newest one comes on top
    assert (frames[0], frames[-1]) == (b"0", b"9999")
    numbers = [int(frame) for frame in frames]
    assert {b - a for a, b in zip(numbers[:-1], numbers[1:-1], strict=False)} == {32}
    assert times == [pytest.approx(n / 30) for n in numbers]


def test_large_pictures_are_thinned_by_their_size():
    kept = TakePreview(max_frames=600, max_bytes=1000)
    for n in range(500):
        kept.add(bytes(100), n)
    times, frames = kept.read()
    assert sum(map(len, frames)) <= 1100 and times[0] == 0 and times[-1] == 499


def test_a_short_take_is_kept_whole_and_an_empty_one_is_empty():
    kept = TakePreview()
    assert kept.read() == ([], [])
    kept.add(b"a", 0.0)
    kept.add(b"b", 0.1)
    assert kept.read() == ([0.0, 0.1], [b"a", b"b"])


def test_the_pictures_of_a_waiting_take_are_there_until_the_decision(setup):  # noqa: F811
    rig, _, _ = setup
    begin(rig, episode_s=0.6)
    take(rig)
    token = rig.worker.snapshot().job.phase_token
    times, frames = rig.worker.take_preview(token)
    assert len(frames) >= 5 and set(frames) == {b"jpeg"}
    assert 0 <= times[0] < 0.3 and times == sorted(times) and times[-1] < 0.9
    assert rig.worker.take_preview("another") is None
    count = len(frames)
    time.sleep(0.2)
    assert len(rig.worker.take_preview(token)[1]) == count, "the table is not part of the take"
    assert not rig.worker._preview_enc.watched(), "nobody watches now: nothing is encoded"
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert rig.worker.take_preview(token) is None
    assert rig.worker._take_preview is None, "its memory is free again"


@pytest.mark.parametrize("how", ["estop", "again", "stop"])
def test_every_end_of_an_episode_stops_collecting(setup, how):  # noqa: F811
    rig, _, _ = setup
    begin(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) > 5)
    assert rig.worker._preview_enc.watched()
    if how == "estop":
        rig.worker.request_estop("e").result(2)
    elif how == "stop":
        rig.worker.request_stop("s").result(2)
    else:
        rig.cmd(C.RECORD_RERECORD)
    assert rig.wait_for(lambda s: s.state is not State.RECORDING)
    assert not rig.worker._preview_enc.watched()
    assert rig.worker._take_preview is None


@pytest.mark.timing
def test_the_control_thread_never_collects(setup, monkeypatch):  # noqa: F811
    rig, _, _ = setup
    names = set()
    real = TakePreview.add

    def slow(kept, jpeg, at):
        names.add(threading.current_thread().name)
        time.sleep(0.1)
        real(kept, jpeg, at)

    monkeypatch.setattr(TakePreview, "add", slow)
    begin(rig, episode_s=0.8)
    take(rig)
    assert names == {"armlab-preview"}
    assert rig.worker.snapshot().job.take.timing_ok


def test_no_pictures_without_review_or_with_the_preview_off(setup):  # noqa: F811
    rig, _, _ = setup
    begin(rig, episode_s=30, review=False)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    assert not rig.worker._preview_enc.watched()
    rig.worker.request_stop("s").result(2)
    assert rig.wait_for(lambda s: s.job.dataset is None)
    rig.worker.device.preview.during_recording = "off"
    begin(rig, dataset="other")
    take(rig)
    assert rig.worker.take_preview(rig.worker.snapshot().job.phase_token) == ([], [])


def unpack(data: bytes):
    parts, at = [], 0
    while at < len(data):
        (size,) = struct.unpack_from(">I", data, at)
        parts.append(data[at + 4 : at + 4 + size])
        at += 4 + size
    return json.loads(parts[0]), parts[1:]


def test_the_format_that_the_panel_reads():
    assert unpack(pack([0.0, 0.5], [b"one", b""])) == ({"times": [0.0, 0.5]}, [b"one", b""])


def test_the_route_gives_the_take_and_refuses_an_old_token(setup):  # noqa: F811
    rig, _, _ = setup
    client = TestClient(
        create_app(AgentRuntime(worker=rig.worker), sessions=None), base_url="http://localhost"
    )
    assert client.get("/api/record/take", params={"token": "x"}).status_code == 409
    begin(rig, episode_s=0.4)
    take(rig)
    token = rig.worker.snapshot().job.phase_token
    found = client.get("/api/record/take", params={"token": token})
    assert found.status_code == 200
    assert found.headers["content-type"] == "application/octet-stream"
    assert "no-store" in found.headers["cache-control"]
    head, frames = unpack(found.content)
    assert len(head["times"]) == len(frames) > 2
    rig.cmd(C.RECORD_RERECORD)
    assert client.get("/api/record/take", params={"token": token}).status_code == 409
    assert client.get("/api/record/take").status_code == 409

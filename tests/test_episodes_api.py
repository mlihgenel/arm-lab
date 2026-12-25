"""The episode routes: what a paired tab may read, and what is refused."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from armlab.recording import dataset_id
from armlab.web.app import create_app
from armlab.web.sessions import PANEL_HEADER, PanelSessions
from armlab.worker import Worker
from tests.episode_fixture import make_dataset
from tests.test_panel_sessions import ORIGIN, issue, tab
from tests.test_web_app import FakeWorker


class Datasets(FakeWorker):
    """A fake worker with the real folder lookup, on a temporary write root."""

    def __init__(self, root) -> None:
        super().__init__()
        self.device = SimpleNamespace(datasets=SimpleNamespace(write_root=root, read_roots=[]))
        self.recording: str | None = None
        self._calib: dict = {}
        self._rec = None

    datasets = Worker.datasets
    dataset_path = Worker.dataset_path

    def recording_dataset(self):
        return self.recording


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    make_dataset(tmp_path / "data" / "pick")
    worker, sessions = Datasets(tmp_path / "data"), PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        viewer = tab(client, issue(client, sessions))
        ident = dataset_id(tmp_path / "data" / "pick")
        yield SimpleNamespace(client=client, worker=worker, viewer=viewer, id=ident, key=sessions)


def get(env, path, **params):
    return env.client.get(path, params={"dataset_id": env.id, **params}, headers=env.viewer)


def test_a_viewer_lists_opens_and_plays_an_episode(env):
    assert get(env, "/api/episodes").json()["total"] == 3
    assert get(env, "/api/episodes", offset=2).json()["episodes"][0]["index"] == 2
    assert get(env, "/api/episodes", offset=1, around=2).json()["offset"] == 0  # its page
    assert get(env, "/api/episodes/1").json()["joints"]
    first = get(env, "/api/episodes/1/clip", camera="front")
    assert (first.status_code, first.json()) == (202, {"preparing": True})
    clip = first
    for _ in range(500):
        clip = get(env, "/api/episodes/1/clip", camera="front")
        if clip.status_code != 202:
            break
        time.sleep(0.02)
    assert clip.status_code == 200 and clip.headers["content-type"] == "video/mp4"
    assert clip.headers["cache-control"] == "no-store" and clip.content[4:8] == b"ftyp"


def test_episode_reads_need_the_tab_not_only_the_cookie(env):
    path = "/api/episodes/0/clip"
    params = {"dataset_id": env.id, "camera": "front"}
    assert env.client.get(path, params=params).status_code == 403
    assert env.client.get(path, params=params, headers={PANEL_HEADER: "x"}).status_code == 403


def test_unknown_dataset_episode_camera_and_offset_are_refused(env):
    other = env.client.get("/api/episodes", params={"dataset_id": "no"}, headers=env.viewer)
    assert other.status_code == 404
    assert get(env, "/api/episodes/9").status_code == 400
    assert get(env, "/api/episodes/0/clip", camera="../x").status_code == 400
    assert get(env, "/api/episodes", offset=-1).status_code == 422


def test_the_dataset_being_recorded_is_refused(env):
    env.worker.recording = "pick"
    reply = get(env, "/api/episodes")
    assert reply.status_code == 409 and "recorded" in reply.json()["error"]


def test_recording_another_dataset_allows_reading_but_no_new_video(env):
    env.worker.recording = "other"
    assert get(env, "/api/episodes/0").status_code == 200
    reply = get(env, "/api/episodes/0/clip", camera="front")
    assert reply.status_code == 400 and "recording" in reply.json()["error"]


def test_only_the_new_panel_may_play_its_downloaded_clips(env):
    def policy(path):
        return env.client.get(path, headers=env.viewer).headers["content-security-policy"]

    assert "media-src 'self' blob:" in policy("/next")
    assert "media-src" not in policy("/")


def test_every_frame_can_be_asked_for_as_plain_numbers(env):
    reply = get(env, "/api/episodes/1/frames")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    assert reply.headers["content-type"] == "application/octet-stream"
    rows = np.frombuffer(reply.content, "<f4").reshape(30, 1 + 2 * 2)
    assert rows[7].tolist() == pytest.approx([7 / 30, 1.0, 7.0, 1.0, 7.5])
    assert get(env, "/api/episodes/9/frames").status_code == 400


def test_an_answer_never_names_a_folder_of_the_computer(env, tmp_path):
    for path, extra in [("", {}), ("/0", {}), ("/9", {}), ("/0/clip", {"camera": "no"})]:
        assert str(tmp_path) not in get(env, "/api/episodes" + path, **extra).text


def test_a_linked_dataset_folder_is_not_opened(env, tmp_path):
    outside = make_dataset(tmp_path / "elsewhere" / "other")
    try:
        (tmp_path / "data" / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this computer makes no links")
    (row,) = [row for row in env.worker.datasets() if row["name"] == "linked"]
    assert row["linked"]
    with pytest.raises(FileNotFoundError):
        env.worker.dataset_path(row["dataset_id"])


def test_the_agent_stops_a_running_encode_when_it_closes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    app = create_app(Datasets(tmp_path), sessions=PanelSessions())
    closed = []
    close = app.state.clips.close
    monkeypatch.setattr(app.state.clips, "close", lambda: (closed.append(True), close()))
    with TestClient(app, base_url=ORIGIN):
        assert closed == []
    assert closed == [True]

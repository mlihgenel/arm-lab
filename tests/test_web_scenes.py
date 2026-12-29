"""What the Scenes page asks for: read, save, copy, throw away and check a scene."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab.sim import scenefile
from armlab.sim.scenestore import SceneConflict, SceneNotFound, SceneStore
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_web_app import FakeWorker

DESK = scenefile.parse(
    (Path(__file__).parent / "fixtures/scenes/tidy-desk.yaml").read_text(encoding="utf-8")
)
FAR = {
    "code": "reach",
    "object": "block",
    "message": "The arm does not get to it.",
    "blocking": True,
}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    return SceneStore()


@pytest.fixture
def client(store):
    sessions = PanelSessions()
    with TestClient(create_app(FakeWorker(), sessions=sessions), base_url=ORIGIN) as client:
        client.headers.update(headers := tab(client, issue(client, sessions)))
        with socket_for(client, headers) as socket:
            assert client.post("/api/session/take").status_code == 200
            wait_role(socket, True)
            yield client


def changed(**values) -> dict:
    return {**scenefile.content(DESK), **values}


def row(client, name):
    return {row["name"]: row for row in client.get("/api/scenes").json()["scenes"]}[name]


def test_a_scene_is_made_opened_and_saved_again(client, store):
    made = client.post("/api/scenes/desk/save", json={"scene": changed(), "expected": None})
    assert made.status_code == 200
    opened = client.get("/api/scenes/desk").json()
    assert opened == {
        "name": "desk",
        "builtin": False,
        "scene": scenefile.content(DESK),
        "revision": made.json()["revision"],
        "made_by": None,
    }
    body = {"scene": changed(title="Other"), "expected": opened["revision"]}
    again = client.post("/api/scenes/desk/save", json=body)
    assert again.status_code == 200 and again.json()["revision"] != opened["revision"]
    assert store.get("desk").title == "Other"


def test_a_newer_version_is_not_overwritten(client, store):
    first = store.save("desk", DESK, None)
    store.save("desk", scenefile.validate(changed(title="By hand")), first)
    for expected in (first, None):
        reply = client.post(
            "/api/scenes/desk/save", json={"scene": changed(), "expected": expected}
        )
        assert reply.status_code == 409 and reply.json()["code"] == "changed"
    assert store.get("desk").title == "By hand"


@pytest.mark.parametrize(
    "body", [[], {}, {"scene": 3, "expected": None}, {"scene": changed()}, {"expected": None}]
)
def test_a_bad_save_is_refused_and_says_why(client, store, body):
    reply = client.post("/api/scenes/desk/save", json=body)
    assert reply.status_code == 400 and reply.json()["error"]
    assert not store.file("desk").exists()


def test_a_bad_revision_is_refused(client, store):
    reply = client.post("/api/scenes/desk/save", json={"scene": changed(), "expected": 3})
    assert reply.status_code == 400


@pytest.mark.parametrize("name", ["cube", "nul", "Desk", "a b"])
def test_no_scene_gets_a_reserved_name(client, name):
    reply = client.post(f"/api/scenes/{name}/save", json={"scene": changed(), "expected": None})
    assert reply.status_code == 400 and "name" in reply.json()["error"]


def test_a_scene_may_be_called_check(client, store):
    body = {"scene": changed(), "expected": None}
    assert client.post("/api/scenes/check/save", json=body).status_code == 200
    assert client.get("/api/scenes/check").json()["name"] == "check"
    assert client.post("/api/scenes/check/trash").status_code == 200


def test_copies_get_free_names(client, store):
    assert client.post("/api/scenes/cube/copy").json()["name"] == "cube-copy"
    assert client.post("/api/scenes/cube/copy").json()["name"] == "cube-copy-2"
    assert store.get("cube-copy").look == "studio"
    long = "a" * 40
    store.save(long, DESK, None)
    name = client.post(f"/api/scenes/{long}/copy").json()["name"]
    assert name == "a" * 35 + "-copy"
    assert client.post("/api/scenes/kitchen/copy").status_code == 404


def test_a_name_taken_by_a_file_that_cannot_be_read_is_not_free(store):
    store.folder.mkdir(parents=True)
    (store.folder / "cube-copy.yaml").write_text("title: [")
    assert store.free_name("cube-copy") == "cube-copy-2"


def test_the_trash_keeps_it_and_the_list_does_not(client, store):
    store.save("desk", DESK, None)
    assert client.post("/api/scenes/desk/trash").status_code == 200
    assert client.get("/api/scenes/desk").status_code == 404
    assert len(list((store.folder / ".trash").iterdir())) == 1
    assert client.post("/api/scenes/desk/trash").status_code == 404
    assert client.post("/api/scenes/cube/trash").status_code == 400


def test_a_broken_file_cannot_be_opened_but_thrown_away(client, store):
    store.folder.mkdir(parents=True)
    (store.folder / "broken.yaml").write_text("title: [")
    opened = client.get("/api/scenes/broken")
    assert opened.status_code == 422 and "line" in opened.json()["error"]
    assert client.post("/api/scenes/broken/copy").status_code == 422
    assert client.post("/api/scenes/broken/trash").status_code == 200


def test_only_the_tab_with_control_changes_anything(client, store):
    store.save("desk", DESK, None)
    client.post("/api/session/release")
    body = {"scene": changed(title="x"), "expected": None}
    for path, sent in (("desk/save", body), ("desk/copy", {}), ("desk/trash", {})):
        assert client.post(f"/api/scenes/{path}", json=sent).status_code == 403
    assert store.get("desk").title == DESK.title
    assert client.get("/api/scenes/desk").status_code == 200


def test_the_list_tells_when_a_scene_was_changed(client, store):
    store.save("desk", DESK, None)
    assert row(client, "desk")["modified"] == pytest.approx(store.file("desk").stat().st_mtime)
    assert row(client, "cube")["modified"] is None


# ---------------------------------------------------------------- the kept check


def answer(monkeypatch, *problems):
    from armlab.web import scenechecks

    told = {
        "ok": not any(problem["blocking"] for problem in problems),
        "problems": list(problems),
        "reach_map": [],
        "speed": 5.0,
        "picture": "x" * 1000,
    }
    monkeypatch.setattr(scenechecks.SceneCheck, "run", lambda self, params: told)


def test_a_check_is_kept_for_the_version_that_was_checked(client, store, monkeypatch):
    revision = store.save("desk", DESK, None)
    assert row(client, "desk")["check"] is None
    answer(monkeypatch, FAR)
    assert client.post("/api/scenes/check", json={"scene": changed()}).status_code == 200
    kept = {"ok": False, "problems": [FAR]}
    assert row(client, "desk")["check"] == kept
    store.save("desk", scenefile.validate(changed(title="Other")), revision)
    assert row(client, "desk")["check"] is None  # another version
    assert "x" * 50 not in "".join(f.read_text() for f in (store.folder / ".checks").iterdir())


def test_a_check_with_the_soft_contact_of_before_does_not_count(store):
    revision = store.save("desk", DESK, None)
    store.keep_check(revision, {"ok": False, "problems": []})
    (file,) = (store.folder / ".checks").iterdir()
    kept = json.loads(file.read_text())
    file.write_text(json.dumps({**kept, "version": 1}))
    assert store.kept_check(revision) is None


def test_a_check_of_an_older_program_does_not_count(client, store, monkeypatch):
    revision = store.save("desk", DESK, None)
    store.keep_check(revision, {"ok": True, "problems": []})
    assert store.kept_check(revision) == {"ok": True, "problems": [], "view": None}
    monkeypatch.setattr("armlab.sim.scenestore.CHECK_VERSION", 999)
    assert store.kept_check(revision) is None


@pytest.mark.parametrize("text", ["", "[", "[]", "3", '{"version": 1, "ok": "yes"}'])
def test_a_damaged_check_does_not_count(store, text):
    revision = store.save("desk", DESK, None)
    store.keep_check(revision, {"ok": False, "problems": []})
    (file,) = (store.folder / ".checks").iterdir()
    file.write_text(text)
    assert store.kept_check(revision) is None
    assert {row.name for row in store.list()} == {"cube", "pencil", "desk"}


def test_a_check_that_cannot_be_kept_is_still_told(client, store, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")

    answer(monkeypatch)
    monkeypatch.setattr(SceneStore, "keep_check", full)
    reply = client.post("/api/scenes/check", json={"scene": changed()})
    assert reply.status_code == 200 and reply.json()["report"]["ok"]


def test_errors_of_the_store_have_their_types(store):
    with pytest.raises(SceneNotFound):
        store.trash("desk")
    store.save("desk", DESK, None)
    with pytest.raises(SceneConflict):
        store.save("desk", DESK, None)
    json.dumps([vars(row) for row in store.list()], allow_nan=False)


def test_the_panel_shows_what_the_gripper_camera_misses_as_it_is_turned(
    store, monkeypatch, tmp_path
):
    from armlab import paths
    from armlab.agent.runtime import AgentRuntime
    from armlab.sim import settings
    from armlab.web import scenechecks

    turned = {"turn": 270, "share": 0.72, "x": [0.18, 0.22], "y": [-0.12, 0.0]}
    view = {"object": "block", "turns": [{"turn": 0, "share": 1.0}, turned]}
    told = {"ok": True, "problems": [], "reach_map": [], "picture": None, "view": view}
    monkeypatch.setattr(scenechecks.SceneCheck, "run", lambda self, params: told)
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    store.save("desk", DESK, None)
    entry, sessions = paths.resolve_device("sim"), PanelSessions()
    app = create_app(AgentRuntime(FakeWorker(), entry=entry), sessions=sessions)
    with TestClient(app, base_url=ORIGIN) as client:
        client.headers.update(headers := tab(client, issue(client, sessions)))
        with socket_for(client, headers) as socket:
            assert client.post("/api/session/take").status_code == 200
            wait_role(socket, True)

            def both():
                asked = client.post("/api/scenes/check", json={"scene": changed()})
                answered, listed = asked.json()["report"], row(client, "desk")["check"]
                assert "view" not in answered and "view" not in listed
                assert answered["problems"] == listed["problems"] and listed["ok"] is True
                return [problem["code"] for problem in listed["problems"]]

            assert both() == []
            settings.save(paths.sim_settings_file(entry), gripper_turn=270)
            assert both() == ["unseen"]

"""An AI app builds a simulated scene: what it is told, and what it cannot overwrite."""

import asyncio
import dataclasses
import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab.assistant import scenes
from armlab.assistant.keys import Key
from armlab.assistant.registry import Registry
from armlab.jobs.manager import Refused
from armlab.sim import scenefile, solids
from armlab.sim.scenestore import SceneStore
from armlab.web.app import create_app
from tests.test_web_app import FakeWorker

DESK = scenefile.content(
    scenefile.parse(
        (Path(__file__).parent / "fixtures/scenes/tidy-desk.yaml").read_text(encoding="utf-8")
    )
)
FAR = {"code": "reach", "object": "block", "message": "Move the area closer.", "blocking": True}
REPORT = {
    "ok": False,
    "problems": [FAR],
    "reach_map": [
        {"x": 0.12, "y": -0.1, "ok": True},
        {"x": 0.31, "y": 0.18, "ok": True},
        {"x": 0.5, "y": 0.4, "ok": False},
        {"x": 0.6, "y": 0.4, "ok": False},
    ],
    "speed": 4.123,
    "picture": "QUJD",
}


class Checker:
    def __init__(self, report=REPORT):
        self.report, self.asked = report, []

    def run(self, params):
        self.asked.append(params)
        if isinstance(self.report, Exception):
            raise self.report
        return self.report


@pytest.fixture(autouse=True)
def fast_computer(monkeypatch):
    """What is said about a scene does not depend on the computer that runs the tests."""
    monkeypatch.setattr("armlab.sim.scenecheck.FAST_ENOUGH", 0)


@pytest.fixture
def store(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    return SceneStore()


@pytest.fixture
def lab(store):
    checker = Checker()
    registry = Registry(scenes.tools(checker, scenes.MadeBy()))

    def ask(name, /, access="act", **arguments):
        return asyncio.run(registry.call(name, arguments, Key("k1", "Claude", access, 1.0))).reply

    return ask, checker


def changed(**values) -> dict:
    return {**DESK, **values}


# ---------------------------------------------------------------- what can be built


def test_the_shapes_come_from_the_code(lab, monkeypatch):
    found = lab[0]("scene_shapes", access="look")["result"]
    assert found["objects"].keys() == scenefile.OBJECTS.keys()
    assert found["containers"].keys() == scenefile.CONTAINERS.keys()
    assert found["objects"]["box"]["longest_side"] == 0.30
    bigger = dataclasses.replace(scenefile.OBJECTS["box"], largest=0.25)
    monkeypatch.setitem(scenefile.OBJECTS, "box", bigger)
    assert lab[0]("scene_shapes")["result"]["objects"]["box"]["longest_side"] == 0.25


def test_the_example_can_be_done(lab):
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    example = scenefile.validate(lab[0]("scene_shapes")["result"]["example"])
    assert scenecheck.check(example)["problems"] == []


def test_what_can_be_made_freely_is_told(lab):
    told = lab[0]("scene_shapes", access="look")["result"]
    parts = told["parts_of_a_custom_object"]
    assert set(parts["shapes"]) == set(solids.SHAPES)
    assert str(scenefile.MAX_SOLIDS) in parts["limits"]
    assert str(scenefile.MAX_SOLIDS_IN_ALL) in parts["limits"]
    assert "enabled" in told["light"]["sources"] and "daylight" not in json.dumps(told).lower()
    assert str(scenefile.MAX_LIGHTS) in told["light"]["sources"]
    assert "fixed" in told and "color" in told["table"]
    # What stands there as an example is one.
    data = {**DESK, "light": told["light"]["example"], "objects": told["custom_examples"]}
    data["task"] = {**DESK["task"], "put": told["custom_examples"][0]["id"]}
    made = scenefile.validate(data)
    assert made.light.sources and all(part.parts for part in made.objects)


def test_the_examples_of_custom_objects_can_be_held(lab):
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    told = lab[0]("scene_shapes")["result"]
    for thing in told["custom_examples"]:
        data = json.loads(json.dumps(told["example"]))
        data["containers"][0]["inner"] = [0.16, 0.14]
        data["objects"] = [{**thing, "start": {"x": 0.22, "y": -0.08}}]
        data["task"]["put"] = thing["id"]
        found = scenecheck.check(scenefile.validate(data))
        assert found["problems"] == [], thing["id"]


def test_the_list_tells_whose_scene_it_is_and_whether_it_can_be_used(lab, store):
    ask, _ = lab
    ask("scene_save", name="desk", scene=DESK)
    store.save("mine", scenefile.validate(changed(title="Mine")), None)
    (store.folder / "broken.yaml").write_text("title: [", encoding="utf-8")
    rows = {row["name"]: row for row in ask("scene_list", access="look")["result"]["scenes"]}
    assert rows["cube"]["builtin"] is True and rows["cube"]["ready"] is True
    assert rows["desk"]["made_by"] == "Claude" and rows["desk"]["ready"] is None
    assert rows["mine"]["made_by"] is None and rows["mine"]["title"] == "Mine"
    assert "line" in rows["broken"]["problem"] and rows["broken"]["ready"] is False


def test_a_scene_that_was_read_can_be_saved_under_a_new_name(lab, store):
    ask, _ = lab
    for name in ("cube", "pencil"):  # they have a look that no file may have
        found = ask("scene_read", name=name, access="look")["result"]
        assert found["builtin"] is True and found["revision"] is None
        assert ask("scene_save", name=f"my-{name}", scene=found["scene"])["ok"] is True
    found = ask("scene_read", name="my-cube")["result"]
    assert found["revision"] == scenefile.revision(store.get("my-cube"))
    assert ask("scene_read", name="kitchen")["error"].startswith('There is no scene "kitchen".')


# ---------------------------------------------------------------- the check


def test_the_check_is_short_and_shows_a_picture(lab, store):
    ask, checker = lab
    reply = ask("scene_check", scene=DESK, access="look")
    assert reply["result"] == {
        "ok": False,
        "problems": [FAR],
        "reach": 0.5,
        "reachable_x_m": [0.12, 0.31],
        "reachable_y_m": [-0.1, 0.18],
        "gripper_camera": None,
        "speed": 4.1,
        "revision": scenefile.revision(scenefile.validate(DESK)),
    }
    assert reply["image"] == {"mime": "image/jpeg", "data": "QUJD"}
    assert reply["link"] == "/#/scenes" and checker.asked == [{"scene": DESK}]
    assert not list(store.folder.glob("*.yaml"))  # it saves nothing


def test_what_was_built_of_parts_is_shown_from_near(lab):
    ask, checker = lab
    checker.report = {**REPORT, "closer": "TkVBUg=="}
    assert ask("scene_check", scene=DESK)["image"]["data"] == "TkVBUg=="


def test_a_check_without_a_place_or_a_picture(lab):
    ask, checker = lab
    checker.report = {**REPORT, "reach_map": [], "speed": None, "picture": None}
    reply = ask("scene_check", scene=DESK)
    assert reply["image"] is None and reply["result"]["reach"] is None
    assert reply["result"]["reachable_x_m"] is None and reply["result"]["speed"] is None


@pytest.mark.parametrize(
    "failure, said",
    [(ImportError("mujoco"), "MuJoCo"), (Refused("Checking this scene takes too long."), "long")],
)
def test_a_check_that_cannot_be_made(lab, failure, said):
    ask, checker = lab
    checker.report = failure
    reply = ask("scene_check", scene=DESK)
    assert reply["ok"] is False and said in reply["error"]


def test_a_wrong_scene_names_the_field(lab):
    ask, checker = lab
    for tool, more in (("scene_check", {}), ("scene_save", {"name": "desk"})):
        reply = ask(tool, scene=changed(look="mars"), **more)
        assert "look" in reply["error"] and "scene_shapes" in reply["error"]
    assert not checker.asked


def test_one_check_at_a_time(lab):
    ask, checker = lab
    begun, go_on = threading.Event(), threading.Event()

    def slow(params):
        begun.set()
        go_on.wait(5)
        return REPORT

    checker.run = slow
    first = []
    thread = threading.Thread(target=lambda: first.append(ask("scene_check", scene=DESK)))
    thread.start()
    try:
        assert begun.wait(5)
        assert "already being checked" in ask("scene_check", scene=DESK)["error"]
    finally:
        go_on.set()
        thread.join()
    assert first[0]["result"]["reach"] == 0.5


def test_the_check_of_a_person_and_of_an_app_do_not_end_each_other(store):
    pytest.importorskip("mujoco")
    app = create_app(FakeWorker(), sessions=None)
    with TestClient(app, base_url="http://localhost") as client:
        secret = app.state.assistant.keys.make("Claude", "look")[1]
        answers = {}

        def person():
            answers["person"] = client.post("/api/scenes/check", json={"scene": DESK}).json()

        def ai_app():
            answers["app"] = client.post(
                "/api/assistant/call",
                json={"name": "scene_check", "arguments": {"scene": DESK}},
                headers={"Authorization": f"Bearer {secret}"},
            ).json()

        threads = [threading.Thread(target=work) for work in (person, ai_app)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert answers["person"]["report"]["ok"] is True
    assert answers["app"]["result"]["ok"] is True


# ---------------------------------------------------------------- saving


def test_a_new_scene_is_saved_and_says_whether_it_was_checked(lab, store):
    ask, checker = lab
    saved = ask("scene_save", name="desk", scene=DESK)
    assert saved["result"] == {
        "name": "desk",
        "revision": scenefile.revision(store.get("desk")),
        "ready": None,
    }
    ask("scene_check", scene=DESK)
    again = ask("scene_save", name="desk", scene=DESK, expected=saved["result"]["revision"])
    assert again["result"]["ready"] is False
    checker.report = {**REPORT, "ok": True, "problems": []}
    ask("scene_check", scene=DESK)
    assert ask("scene_list")["result"]["scenes"][2]["ready"] is True


def test_a_key_that_may_look_saves_nothing(lab, store):
    reply = lab[0]("scene_save", name="desk", scene=DESK, access="look")
    assert reply["ok"] is False and not store.file("desk").exists()


@pytest.mark.parametrize("name", ["cube", "pencil", "nul", "Desk", "../desk", "a/b", ""])
def test_names_that_no_scene_can_have(lab, store, name):
    reply = lab[0]("scene_save", name=name, scene=DESK)
    assert reply["ok"] is False and "name" in reply["error"]
    assert not store.folder.exists() or not list(store.folder.glob("*.yaml"))


def test_a_scene_that_is_there_is_not_replaced_unseen(lab, store):
    ask, _ = lab
    mine = store.save("desk", scenefile.validate(changed(title="Mine")), None)
    refused = ask("scene_save", name="desk", scene=DESK)["error"]
    assert "already" in refused and "ask the person" in refused
    store.save("desk", scenefile.validate(changed(title="Mine again")), mine)
    refused = ask("scene_save", name="desk", scene=DESK, expected=mine)["error"]
    assert "Read it again" in refused
    assert store.get("desk").title == "Mine again"


def test_the_maker_is_forgotten_when_a_person_changes_the_scene(lab, store):
    revision = lab[0]("scene_save", name="desk", scene=DESK)["result"]["revision"]
    with TestClient(create_app(FakeWorker(), sessions=None), base_url="http://localhost") as client:

        def made_by():
            rows = client.get("/api/scenes").json()["scenes"]
            return {row["name"]: row["made_by"] for row in rows}

        assert made_by() == {"cube": None, "pencil": None, "desk": "Claude"}
        assert client.get("/api/scenes/desk").json()["made_by"] == "Claude"
        assert client.get("/api/scenes/cube").json()["made_by"] is None
        store.save("desk", scenefile.validate(changed(title="Mine")), revision)
        assert made_by()["desk"] is None


def test_agents_that_save_at_once_do_not_lose_each_others_makers(store, monkeypatch):
    """Two agents of one computer: each has its own ``MadeBy``."""
    names = [f"desk-{n}" for n in range(4)]
    revisions = {name: store.save(name, scenefile.validate(DESK), None) for name in names}
    read = scenes.MadeBy._read

    def slow(self):
        rows = read(self)
        time.sleep(0.05)
        return rows

    monkeypatch.setattr(scenes.MadeBy, "_read", slow)
    threads = [
        threading.Thread(target=scenes.MadeBy().note, args=(name, revisions[name], "Claude"))
        for name in names
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert scenes.MadeBy().all(store.list()) == dict.fromkeys(names, "Claude")


def test_saving_a_scene_unchanged_does_not_make_it_the_apps(lab, store):
    revision = store.save("mine", scenefile.validate(DESK), None)
    assert lab[0]("scene_save", name="mine", scene=DESK, expected=revision)["ok"] is True
    assert scenes.MadeBy().of("mine", revision) is None


def test_a_key_that_someone_wrote_into_a_scene_is_not_told(lab, store):
    secret = "armlab_" + "aB3-_" * 8 + "xyz"
    store.save("desk", scenefile.validate(changed(title=f"Desk {secret}")), None)
    assert secret not in str(lab[0]("scene_read", name="desk"))
    assert secret not in str(lab[0]("scene_list"))


def test_a_late_note_of_an_older_version_does_not_replace_the_newest(store):
    old = store.save("desk", scenefile.validate(DESK), None)
    new = store.save("desk", scenefile.validate(changed(title="Newer")), old)
    made = scenes.MadeBy()
    made.note("desk", new, "Codex")
    made.note("desk", old, "Claude")
    assert made.of("desk", new) == "Codex"


@pytest.mark.parametrize("text", ["{", "[]", '{"desk": 3}', '{"desk": {"revision": 1}}'])
def test_a_damaged_list_of_makers_does_not_matter(lab, store, text):
    lab[0]("scene_save", name="desk", scene=DESK)
    (store.folder / scenes.MADE).write_text(text, encoding="utf-8")
    assert scenes.MadeBy().of("desk", "x") is None
    assert lab[0]("scene_save", name="two", scene=DESK)["ok"] is True
    assert json.loads((store.folder / scenes.MADE).read_text(encoding="utf-8"))["two"]


def test_the_check_says_what_the_gripper_camera_sees_as_it_is_turned(store):
    from armlab import paths
    from armlab.sim import settings

    row = {"turn": 270, "share": 0.72, "x": [0.18, 0.22], "y": [-0.12, 0.0]}
    straight = {"turn": 0, "share": 1.0, "x": [0.18, 0.26], "y": [-0.12, 0.0]}
    view = {"object": "block", "turns": [straight, row]}
    checker = Checker({**REPORT, "ok": True, "problems": [], "view": view})
    entry = paths.resolve_device("sim")
    runtime = SimpleNamespace(entry=entry)
    registry = Registry(scenes.tools(checker, scenes.MadeBy(), runtime))

    def ask():
        key = Key("k1", "Claude", "act", 1.0)
        return asyncio.run(registry.call("scene_check", {"scene": DESK}, key)).reply["result"]

    assert ask()["problems"] == [] and ask()["gripper_camera"]["seen_share"] == 1.0
    settings.save(paths.sim_settings_file(entry), gripper_turn=270)
    found = ask()
    assert [p["code"] for p in found["problems"]] == ["unseen"] and found["ok"] is True
    assert found["gripper_camera"] == {
        "gripper_turn": 270,
        "seen_share": 0.72,
        "seen_from_x_m": [0.18, 0.22],
        "seen_from_y_m": [-0.12, 0.0],
    }
    guide = scenes._shapes()
    assert "unseen" in guide["what_a_check_says"] and "gripper" in guide["cameras"]


def test_the_guidance_knows_every_kind_of_problem(lab):
    """It comes with scene_shapes: apps cut long instructions, and never cut an answer this size."""
    source = (Path(scenefile.__file__).parent / "scenecheck.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'_problem\(\s*"([a-z]+)"', source))
    assert len(codes) >= 8
    guide = lab[0]("scene_shapes")["result"]["what_a_check_says"]
    assert codes - guide.keys() == set()


def test_scene_save_card_rejects_invalid_or_existing_name_before_showing(store):
    from armlab.agent.runtime import AgentRuntime
    from armlab.protocol import State, StatusSnapshot

    store.save("desk", scenefile.validate(DESK), None)
    draft = {**DESK, "title": "Edited"}
    rev = scenefile.revision(scenefile.validate(draft))
    worker = FakeWorker()
    worker.snapshot = lambda: StatusSnapshot(
        sim=True,
        state=State.IDLE,
        sim_scene="cube",
        sim_scene_revision=rev,
        sim_scene_trying=True,
        sim_scene_previous="cube",
        sim_scene_undo="tok1",
    )
    registry = Registry(scenes.tools(Checker(), scenes.MadeBy(), AgentRuntime(worker)))
    panel = Key("panel", "Assistant", "act", 1.0, via="panel")

    bad = asyncio.run(
        registry.call("scene_save", {"name": "BAD NAME!!", "scene": draft, "keep": True}, panel)
    )
    assert bad.card is None and bad.reply["ok"] is False

    existing = asyncio.run(
        registry.call("scene_save", {"name": "desk", "scene": draft, "keep": True}, panel)
    )
    assert existing.card is None and existing.reply["ok"] is False
    assert "already" in existing.reply["error"].lower()

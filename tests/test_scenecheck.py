"""Whether a person can do the task of a scene in the simulation, before they record in it."""

from __future__ import annotations

import base64
import json
import math
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from armlab.sim import scene, scenefile
from armlab.sim.scenestore import SceneStore

FILES = sorted((Path(__file__).parent / "fixtures/scenes").glob("*.yaml"))
SCENES = {file.stem: scenefile.parse(file.read_text(encoding="utf-8")) for file in FILES}


@pytest.fixture(autouse=True)
def fast_computer(monkeypatch):
    """What is said about a scene does not depend on the computer that runs the tests."""
    monkeypatch.setattr("armlab.sim.scenecheck.FAST_ENOUGH", 0)


def changed(change, name: str = "tidy-desk") -> scenefile.SceneFile:
    data = scenefile.content(SCENES[name])
    change(data)
    return scenefile.validate(data)


def report(file: scenefile.SceneFile, **options) -> dict:
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    found = scenecheck.check(file, **options)
    assert found["ok"] is not any(problem["blocking"] for problem in found["problems"])
    json.dumps(found, allow_nan=False)
    told = [(problem["code"], problem["object"]) for problem in found["problems"]]
    assert len(told) == len(set(told)), "each thing is said once"
    return found


def problems(change, **options) -> dict[tuple[str, str | None], dict]:
    found = report(changed(change), **options)["problems"]
    return {(problem["code"], problem["object"]): problem for problem in found}


def block(**values):
    return lambda data: data["objects"][0].update(values)


def test_a_good_scene_has_nothing_to_say():
    found = report(SCENES["tidy-desk"])
    assert found["ok"] and found["problems"] == []
    assert len(found["reach_map"]) >= 40 and all(point["ok"] for point in found["reach_map"])
    assert found["speed"] > 0
    assert base64.b64decode(found["picture"]).startswith(b"\xff\xd8")


@pytest.mark.parametrize("name", scene.SCENES)
def test_the_built_in_scenes_pass(name, tmp_path):
    assert report(SceneStore(tmp_path).get(name))["ok"]


@pytest.mark.parametrize("name", SCENES)
def test_the_examples_pass(name):
    assert report(SCENES[name])["ok"]


# ---------------------------------------------------------------- places


def test_an_object_without_room_is_named():
    def crowd(data):
        data["objects"][1]["start"] = {"x": 0.18, "y": 0.17, "turn": 0}  # in the tray

    found = problems(crowd)
    assert found[("overlap", "mug")]["blocking"]


def test_containers_in_each_other_in_the_arm_and_off_the_table_are_named():
    def more(data):
        data["containers"] += [
            {"id": "near", "shape": "bin", "at": [0.2, 0.2]},
            {"id": "foot", "shape": "bin", "at": [0.0, 0.0]},
            {"id": "edge", "shape": "bin", "at": [0.2, -0.47]},
        ]

    found = problems(more)
    assert {("overlap", "near"), ("overlap", "foot"), ("overlap", "edge")} <= set(found)
    assert ("overlap", "tray") not in found, "each pair once, with the later one"


def test_a_container_where_the_arm_rests_is_named():
    def under(data):
        data["objects"][1]["start"] = {"x": 0.3, "y": 0.3, "turn": 0}
        data["objects"][0]["start"] = {"x": 0.2, "y": -0.15, "turn": 0}
        data["containers"][0].update(at=[0.2, 0.0], inner=[0.08, 0.08], height=0.18)

    assert problems(under)[("overlap", "tray")]["blocking"]


def test_an_object_that_falls_is_found_though_the_first_seeds_have_no_room(monkeypatch):
    pytest.importorskip("mujoco")
    from armlab.sim import scenebuild, scenecheck

    real, seen = scenebuild.places, []

    def tight(file, seed):
        if seed < scenecheck.SETTLE_SEEDS:
            raise scenebuild.NoPlace("no room", "block")
        return real(file, seed)

    monkeypatch.setattr(scenebuild, "places", tight)
    monkeypatch.setattr(scenecheck.Room, "settle", lambda self, begins: seen.extend(begins) or [])
    report(SCENES["tidy-desk"])
    assert len(seen) == scenecheck.SETTLE_SEEDS


def test_an_object_that_does_not_stay_is_named():
    from armlab.sim import scenebuild, scenecheck

    pytest.importorskip("mujoco")
    file = SCENES["tidy-desk"]
    room, places = scenecheck.Room(file), scenebuild.places(file, 1)
    assert list(room.settle([places])) == []
    room.model.opt.gravity[:] = (12.0, 0.0, -9.81)  # as on a table that is not level
    moved = {problem["object"] for problem in room.settle([places])}
    assert moved & {"block", "mug"}


def test_a_full_table_does_not_take_long(monkeypatch):
    def full(data):
        one = {
            "shape": "box",
            "size": [0.15, 0.15, 0.03],
            "start": {"x": [0.1, 0.4], "y": [-0.3, 0.1]},
        }
        data["objects"] = [{"id": f"o{n}", **one} for n in range(20)]
        data["task"]["put"] = "o0"

    from armlab.sim import scenebuild, scenecheck

    tried, real = [], scenebuild.places
    monkeypatch.setattr(scenebuild, "places", lambda *a: tried.append(a) or real(*a))
    assert any(code == "overlap" for code, _ in problems(full))
    assert len(tried) == scenecheck.NEVER


# ---------------------------------------------------------------- the arm


def test_a_start_area_that_is_too_far_blocks_and_is_drawn():
    found = report(changed(block(start={"x": [0.3, 0.55], "y": [-0.1, 0.0], "turn": 0})))
    reach = [p for p in found["problems"] if p["code"] == "reach"]
    assert len(reach) == 1 and reach[0]["blocking"] and reach[0]["object"] == "block"
    good = [p["x"] for p in found["reach_map"] if p["ok"]]
    bad = [p["x"] for p in found["reach_map"] if not p["ok"]]
    assert good and bad and max(good) < 0.46 and min(bad) > 0.33


def test_a_few_places_out_of_reach_only_warn():
    found = report(changed(block(start={"x": [0.15, 0.45], "y": 0.0, "turn": 0})))
    (reach,) = [p for p in found["problems"] if p["code"] == "reach"]
    assert found["ok"] and not reach["blocking"] and "%" in reach["message"]


def test_a_pencil_is_reached_however_it_lies():
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    room = scenecheck.Room(SCENES["smallest"])
    begins = [{room.target.id: (0.24, 0.0, turn)} for turn in range(-180, 180, 10)]
    assert room.target.shape == "pencil"
    assert all(next(room._hold(b[room.target.id]), None) for b in begins)


def test_the_wrist_does_not_turn_all_the_way_round():
    """Where it ends the fingers would point elsewhere: that is not taken for a way to hold it."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    room = scenecheck.Room(SCENES["tidy-desk"])
    room._away(room.arm, room.file.objects)
    refused, held = 0, 0
    for lean in (0, 30, 45):
        for degrees in range(-180, 180, 10):
            yaw, tip = math.radians(degrees), math.radians(lean)
            point, grasp = np.array([0.3, 0.0, 0.05]), np.array([0.01, 0.0, scenecheck.FINGER_Z])
            if room._reach(point, yaw, lean, grasp, 1.0) is None:
                refused += 1
                continue
            held += 1
            fingers = room.arm.xmat[room.gripper].reshape(3, 3)[:, 0]
            wanted = [math.cos(yaw) * math.cos(tip), math.sin(yaw), math.cos(yaw) * math.sin(tip)]
            assert math.degrees(math.acos(min(1.0, fingers @ wanted))) < 21, (lean, degrees)
    assert refused and held


def test_walls_around_an_object_keep_the_arm_away():
    def well(data):
        del data["objects"][1]
        data["objects"][0]["start"] = {"x": 0.24, "y": 0.0, "turn": 0}
        data["containers"] += [
            {"id": f"wall{n}", "shape": "bin", "at": at, "inner": inner, "height": 0.2}
            for n, (at, inner) in enumerate(
                [
                    ([0.24, 0.07], [0.12, 0.04]),
                    ([0.24, -0.07], [0.12, 0.04]),
                    ([0.31, 0.0], [0.04, 0.07]),
                    ([0.17, 0.0], [0.04, 0.07]),
                ]
            )
        ]

    found = problems(well)
    assert found[("reach", "block")]["blocking"], found


def test_a_container_that_is_too_far_blocks():
    found = problems(lambda data: data["containers"][0].update(at=[0.38, 0.38]))
    assert found[("target", "tray")]["blocking"]


def test_an_object_that_is_too_wide_on_every_side_cannot_be_lifted():
    assert problems(block(size=[0.10, 0.10, 0.04]))[("grip", "block")]["blocking"]
    assert ("grip", "block") not in problems(block(size=[0.07, 0.07, 0.04]))


def test_an_object_that_the_upright_hand_cannot_raise_is_lifted_leaning():
    """At 0.10 m the hand cannot point straight down any more; that is no reason to refuse."""
    tall = block(size=[0.03, 0.03, 0.05], start={"x": 0.22, "y": -0.05, "turn": 0})
    assert ("grip", "block") not in problems(tall)


def test_a_long_object_is_held_across():
    assert ("grip", "block") not in problems(block(size=[0.12, 0.025, 0.03]))


@pytest.mark.parametrize(
    ("thing", "into", "fits"),
    [
        ({"size": [0.06, 0.06, 0.04]}, {"shape": "cup", "inner": [0.04, 0.04]}, False),
        ({"size": [0.06, 0.06, 0.04]}, {"shape": "bin", "inner": [0.04, 0.04]}, False),
        ({"shape": "sphere", "size": [0.06] * 3}, {"shape": "cup", "inner": [0.04, 0.04]}, False),
        ({"size": [0.05, 0.12, 0.1]}, {"shape": "bin", "inner": [0.14, 0.07]}, True),  # turned
        ({"size": [0.03, 0.03, 0.12]}, {"shape": "tray", "inner": [0.16, 0.12]}, True),
        ({"size": [0.12, 0.03, 0.03]}, {"shape": "cup", "inner": [0.06, 0.06]}, True),  # on end
    ],
)
def test_the_object_must_fit_in_the_container(thing, into, fits):
    def change(data):
        data["objects"][0].update(thing)
        old = data["containers"][0]
        data["containers"] = [{"id": "tray", "at": old["at"], "turn": 20, "height": 0.04, **into}]

    found = problems(change)
    assert (("fit", "tray") not in found) is fits, found
    assert fits or found[("fit", "tray")]["blocking"]


def test_the_resting_arm_is_not_in_the_way_of_letting_go():
    def low(data):
        data["objects"][0]["start"] = {"x": 0.2, "y": -0.16, "turn": 0}
        data["containers"][0].update(at=[0.17, 0.0], height=0.1, inner=[0.06, 0.06])

    assert not [key for key in problems(low) if key[0] in ("fit", "overlap")]


@pytest.mark.parametrize("size", [[0.25, 0.025, 0.1], [0.025, 0.25, 0.1]])
def test_a_side_that_cannot_be_held_does_not_make_the_arm_longer(size):
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    def far(data):
        data["objects"][0].update(size=size, start={"x": 0.46, "y": 0.0, "turn": 0})
        data["containers"][0].update(at=[0.46, 0.0], height=0.04)

    room = scenecheck.Room(changed(far))
    assert not room.over_container()
    assert not room.reach([{room.target.id: (0.46, 0.0, 0.0)}])[0]["ok"]


# ---------------------------------------------------------------- built from parts

BAR = {"shape": "box", "size": [0.10, 0.016, 0.018]}
HAMMER = [
    BAR,
    {"shape": "cylinder", "size": [0.022, 0.022, 0.09], "at": [0.05, 0, 0], "turn": [90, 0, 0]},
]
LETTER_T = [
    {"shape": "box", "size": [0.09, 0.09, 0.02], "at": [0.05, 0, 0]},  # too wide to hold
    {"shape": "box", "size": [0.06, 0.02, 0.02], "at": [-0.02, 0, 0]},
]
KEY = [
    {"shape": "ring", "size": [0.03, 0.03, 0.012], "wall": 0.006},
    {"shape": "box", "size": [0.045, 0.008, 0.012], "at": [0.036, 0, 0]},
]


def custom(parts, **values):
    def change(data):
        thing = {"id": "block", "shape": "custom", "parts": parts, "mass": 0.04}
        thing["start"] = {"x": [0.2, 0.26], "y": [-0.1, -0.03], "turn": [-40, 40]}
        data["objects"] = [{**thing, **values}]
        data["containers"][0].update(inner=[0.16, 0.14])

    return change


@pytest.mark.parametrize("parts", [HAMMER, LETTER_T, KEY], ids=["hammer", "letter", "key"])
def test_an_object_is_held_where_it_is_narrow(parts):
    found = problems(custom(parts))
    assert not [key for key in found if key[0] in ("grip", "reach", "settle", "fit", "apart")], (
        found
    )


@pytest.mark.parametrize("shape", ["cone", "wedge", "triangle"])
def test_the_new_shapes_can_be_lifted(shape):
    def change(data):
        data["objects"] = [{"id": "block", "shape": shape, "start": {"x": 0.22, "y": -0.08}}]

    assert not problems(change)


def test_the_flattest_object_can_be_lifted_and_a_wide_one_is_told_to_be_narrower():
    assert not problems(custom([{**BAR, "size": [0.05, 0.016, 0.003]}]))
    for height in (0.04, 0.005):
        wide = problems(custom([{**BAR, "size": [0.10, 0.10, height]}]))
        assert "narrower" in wide[("grip", "block")]["message"], height


def test_parts_that_do_not_touch_are_named_and_do_not_block():
    found = problems(custom([BAR, {**BAR, "size": [0.02, 0.016, 0.018], "at": [0.08, 0, 0]}]))
    assert not found[("apart", "block")]["blocking"]


def test_something_fixed_in_the_way_keeps_the_arm_out():
    def fence(data):
        data["objects"][0]["start"] = {"x": 0.24, "y": -0.12, "turn": 0}
        plank = {"shape": "box", "size": [0.10, 0.01, 0.12], "fixed": True}
        around = [(0.24, -0.09, 0), (0.24, -0.15, 0), (0.27, -0.12, 90), (0.21, -0.12, 90)]
        data["objects"][1:] = [
            {"id": f"plank{n}", **plank, "start": {"x": x, "y": y, "turn": turn}}
            for n, (x, y, turn) in enumerate(around)
        ]

    found = problems(fence)
    assert found[("reach", "block")]["blocking"] and not {c for c, _ in found} & {"overlap", "fit"}


def test_something_fixed_where_the_arm_rests_is_named():
    def under(data):
        data["objects"][0]["start"] = {"x": 0.2, "y": -0.15, "turn": 0}
        data["objects"][1].update(size=[0.05, 0.05, 0.25], fixed=True, start={"x": 0.2, "y": 0.0})

    found = problems(under)
    assert (
        found[("overlap", "mug")]["blocking"]
        and "arm rests" in found[("overlap", "mug")]["message"]
    )


# ---------------------------------------------------------------- pictures and speed


@pytest.mark.parametrize(
    "light, word",
    [
        ({"around": 0.05, "sources": []}, "dark"),
        ({"around": 2, "level": 2}, "bright"),
        ({"level": 0.8}, None),
    ],
)
def test_a_light_that_shows_nothing_warns(light, word):
    found = problems(lambda data: data.update(light=light))
    if word is None:
        assert ("light", None) not in found
    else:
        assert word in found[("light", None)]["message"]
        assert not found[("light", None)]["blocking"]


@pytest.mark.parametrize("level, dark", [(0.7, False), (0.2, True)])
def test_a_dark_table_under_one_lamp_is_not_too_dark_while_its_things_are_seen(level, dark):
    lamp = {"from": [0.25, 0.55, 0.5], "level": 1.2, "color": "#ffb469"}

    def one_lamp(data):
        data["table"] = {"size": [0.9, 0.9], "material": "felt", "color": "#101812"}
        data["light"] = {"level": level, "around": 0.35, "sources": [lamp]}

    assert (("light", None) in problems(one_lamp)) is dark


def test_what_was_built_is_shown_from_near():
    cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")

    def size(found):
        data = np.frombuffer(base64.b64decode(found["closer"]), np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR).shape[:2]

    assert report(SCENES["tidy-desk"])["closer"] is None
    high, wide = size(report(SCENES["workbench"]))
    assert high > 480 and wide == 640


def test_a_camera_that_looks_away_warns():
    def away(data):
        view = {"pos": [0.3, 0.0, 0.5], "target": [0.9, 0.0, 0.5], "fov": 45}
        data["cameras"] = {"scene": view}

    found = problems(away)
    assert not found[("visible", "block")]["blocking"]
    assert not found[("visible", "tray")]["blocking"]


def test_a_scene_that_is_too_slow_warns(monkeypatch):
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    monkeypatch.setattr(scenecheck, "FAST_ENOUGH", 1e9)
    found = problems(lambda data: None)
    assert not found[("speed", None)]["blocking"]


def test_without_pictures_the_rest_is_still_checked(monkeypatch):
    mujoco = pytest.importorskip("mujoco")

    def no_screen(*args, **kwargs):
        raise RuntimeError("no OpenGL")

    monkeypatch.setattr(mujoco, "Renderer", no_screen)
    found = report(SCENES["tidy-desk"])
    assert found["ok"] and found["picture"] is None and found["speed"] is None
    assert [p["code"] for p in found["problems"]] == ["pictures"]


def test_a_check_is_quick_and_the_same_every_time():
    began = time.monotonic()
    first = report(SCENES["crowded"])
    assert time.monotonic() - began < 20
    second = report(SCENES["crowded"])
    assert first["reach_map"] == second["reach_map"] and first["problems"] == second["problems"]


# ---------------------------------------------------------------- in a process of its own


def run(stdin: bytes, code: str = "") -> dict:
    run_it = "from armlab.sim.scenecheck import main; main()"
    done = subprocess.run(
        [sys.executable, "-c", code + run_it],
        input=stdin,
        capture_output=True,
        timeout=60,
        cwd=Path(__file__).parents[1],
    )
    return json.loads(done.stdout.splitlines()[-1])


def test_the_process_answers_with_the_report():
    pytest.importorskip("mujoco")
    asked = json.dumps({"scene": scenefile.content(SCENES["smallest"])}).encode()
    assert run(asked)["report"]["ok"] is True


def test_the_process_works_where_it_may_not_step_back():
    pytest.importorskip("mujoco")
    refuse = "import os\ndef no(n): raise PermissionError(1, 'no')\nos.nice = no\n"
    asked = json.dumps({"scene": scenefile.content(SCENES["smallest"])}).encode()
    assert run(asked, refuse)["report"]["ok"] is True


def test_without_mujoco_it_says_so():
    asked = json.dumps({"scene": scenefile.content(SCENES["smallest"])}).encode()
    assert run(asked, "import sys; sys.modules['mujoco'] = None; ") == {"missing": "mujoco"}


def test_a_new_check_cancels_the_old(monkeypatch):
    from armlab.jobs.manager import Refused
    from armlab.web import scenechecks

    sleep = (
        "import json,sys,time; d=json.load(sys.stdin); time.sleep(d['s']); "
        "print(json.dumps({'report': d}))"
    )
    monkeypatch.setattr(scenechecks.SceneCheck, "COMMAND", (sys.executable, "-c", sleep))
    check, seen = scenechecks.SceneCheck(), []

    def slow():
        try:
            check.run({"s": 60})
        except Refused as exc:
            seen.append(str(exc))

    thread = threading.Thread(target=slow)
    thread.start()
    while check._proc is None:
        time.sleep(0.01)
    began = time.monotonic()
    assert check.run({"s": 0}) == {"s": 0}
    thread.join(10)
    assert seen and "newer" in seen[0] and time.monotonic() - began < 10


# ---------------------------------------------------------------- the route


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from armlab.web.app import create_app
    from tests.test_panel_sessions import ORIGIN
    from tests.test_web_app import FakeWorker

    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path))  # the answer is kept there
    with TestClient(create_app(FakeWorker(), sessions=None), base_url=ORIGIN) as client:
        yield client


def test_the_panel_can_ask_for_a_check(client, monkeypatch):
    from armlab.web import scenechecks

    asked, told = [], {"ok": True, "problems": []}
    monkeypatch.setattr(
        scenechecks.SceneCheck, "run", lambda self, params: asked.append(params) or told
    )
    content = scenefile.content(SCENES["tidy-desk"])
    reply = client.post("/api/scenes/check", json={"scene": content})
    assert reply.status_code == 200 and reply.json()["report"] == told
    assert asked == [{"scene": content}]
    content["objects"][0]["shape"] = "car"
    wrong = client.post("/api/scenes/check", json={"scene": content})
    assert wrong.status_code == 400 and "objects.0.shape" in wrong.json()["error"]
    assert client.post("/api/scenes/check", json=[]).status_code == 400
    assert len(asked) == 1


def test_the_panel_hears_that_mujoco_is_missing(client, monkeypatch):
    from armlab.web import scenechecks

    def missing(self, params):
        raise ImportError("mujoco")

    monkeypatch.setattr(scenechecks.SceneCheck, "run", missing)
    content = scenefile.content(SCENES["tidy-desk"])
    reply = client.post("/api/scenes/check", json={"scene": content})
    assert reply.status_code == 503 and "MuJoCo" in reply.json()["error"]


def test_a_scene_has_at_most_twenty_objects():
    def many(count):
        def change(data):
            one = data["objects"][0]
            data["objects"] = [{**one, "id": f"o{n}"} for n in range(count)]
            data["task"]["put"] = "o0"

        return change

    assert len(changed(many(20)).objects) == 20
    with pytest.raises(scenefile.SceneError, match="objects"):
        changed(many(21))


@pytest.mark.parametrize("degrees", [-90, 0, 90])
def test_the_arm_reaches_about_as_far_as_the_editor_shows(degrees):
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    nearest, farthest = scenecheck.ABOUT_REACH_M
    room = scenecheck.Room(SCENES["tidy-desk"])
    turn = math.radians(degrees)

    def reached(far):
        x, y = scene.PAN_X + far * math.cos(turn), far * math.sin(turn)
        return next(room._hold((x, y, 0.0)), None) is not None

    assert reached(nearest + 0.01) and reached(farthest - 0.02)
    assert not reached(farthest + 0.02)


NEW_SCENES = json.loads((Path(__file__).parent / "fixtures/new_scenes.json").read_text("utf-8"))


@pytest.mark.parametrize("scene", NEW_SCENES, ids=lambda scene: scene["title"].replace(" ", "-"))
def test_every_new_scene_of_the_editor_can_be_done(scene):
    found = report(scenefile.validate(scene))
    assert [problem for problem in found["problems"] if problem["blocking"]] == []

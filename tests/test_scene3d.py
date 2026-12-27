"""What the panel draws of a simulated scene (``armlab.sim.scene3d``)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab.sim import scene, scenebuild, scenefile, scenelook
from armlab.sim.scene3d import describe
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, tab
from tests.test_web_app import FakeWorker

DESK = Path(__file__).parent / "fixtures/scenes/tidy-desk.yaml"


@pytest.mark.parametrize("name", scene.SCENES)
def test_a_scene_is_described_without_mujoco(name):
    told = describe(name)
    assert told["scene"] == name
    assert [part["id"] for part in told["statics"]] == ["table", scene.objects(name)[1]]
    assert [body["id"] for body in told["bodies"]] == [scene.objects(name)[0]]
    table = told["statics"][0]["geoms"][0]
    assert table["size"] == [0.9, 0.9, 0.04]
    assert len(told["statics"][1]["geoms"]) == 5  # a floor and four walls
    json.dumps(told, allow_nan=False)


def test_the_cube_and_its_bin_have_their_real_sizes_and_colours():
    told = describe("cube")
    (cube,) = told["bodies"][0]["geoms"]
    assert cube["shape"] == "box" and cube["size"] == pytest.approx([0.03] * 3)
    assert cube["color"] == "#e64033"
    assert told["statics"][1]["pos"] == [0.18, 0.17, 0.0]


def test_what_only_the_physics_needs_is_left_out():
    (pencil,) = describe("pencil")["bodies"][0]["geoms"]  # not the capsule around it
    assert pencil["shape"] == "mesh"
    assert len(pencil["vertices"]) % 3 == 0 and max(pencil["faces"]) < len(pencil["vertices"]) / 3


@pytest.mark.parametrize("name", scene.SCENES)
def test_the_description_matches_the_simulated_model(name):
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(0, scene=name))
    told = describe(name)
    for part in [*told["statics"], *told["bodies"]]:
        body = 0 if part["id"] == "table" else model.body(part["id"]).id
        if body and part in told["statics"]:
            assert model.body_pos[body] == pytest.approx(part["pos"])
        drawn = [
            g
            for g in range(model.ngeom)
            if model.geom_bodyid[g] == body and model.geom_group[g] != 3
        ]
        assert len(drawn) == len(part["geoms"])
        for g, geom in zip(drawn, part["geoms"], strict=True):
            if geom["shape"] == "box":
                assert model.geom_type[g] == mujoco.mjtGeom.mjGEOM_BOX
                assert 2 * model.geom_size[g] == pytest.approx(geom["size"])
                assert model.geom_pos[g] == pytest.approx(geom["pos"])


def test_the_panel_asks_for_a_scene_by_name():
    sessions = PanelSessions()
    with TestClient(create_app(FakeWorker(), sessions=sessions), base_url=ORIGIN) as client:
        credentials = tab(client, issue(client, sessions))
        assert client.get("/api/scene3d/cube", headers=credentials).json() == describe("cube")
        missing = client.get("/api/scene3d/nothing", headers=credentials)
        assert missing.status_code == 404 and "nothing" in missing.json()["error"]


def test_the_table_of_a_user_scene_names_its_surface():
    file = scenefile.parse(DESK.read_text(encoding="utf-8"))
    (table,) = describe("desk", file)["statics"][0]["geoms"]
    assert table["surface"] == "oak" and table["color"] == scenelook.MATERIALS["oak"]
    others = [g for part in describe("desk", file)["statics"][1:] for g in part["geoms"]]
    assert others and not any("surface" in geom for geom in others)
    assert "surface" not in describe("cube")["statics"][0]["geoms"][0]


def test_the_panel_can_load_every_surface():
    with TestClient(create_app(FakeWorker(), sessions=None), base_url="http://127.0.0.1") as client:
        for name in scenelook.MATERIALS:
            answer = client.get(f"/static/assets/table/{name}.png")
            assert answer.status_code == 200 and answer.headers["content-type"] == "image/png"


def _seen_by(told, model, name, mujoco, np):
    """Position, right, up of a camera of the model, in the frame that the description names."""
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    pos, turn = data.camera(name).xpos, data.camera(name).xmat.reshape(3, 3)
    if told["on"] == "gripper":
        hand = data.body("gripper")
        frame = hand.xmat.reshape(3, 3)
        pos, turn = frame.T @ (pos - hand.xpos), frame.T @ turn
    return pos, turn[:, 0], turn[:, 1]


@pytest.mark.parametrize("name", [*scene.SCENES, "desk"])
def test_the_cameras_are_where_the_simulation_has_them(name):
    """The panel draws what they see itself: it must be what is recorded."""
    mujoco, np = pytest.importorskip("mujoco"), pytest.importorskip("numpy")
    file = scenefile.parse(DESK.read_text("utf-8")) if name == "desk" else None
    table = scenebuild.UserTable(file) if file else scenebuild.BuiltInTable(name)
    model = mujoco.MjModel.from_xml_string(table.xml(0, 640, 480))
    told = describe(name, file)["cameras"]
    assert set(told) == set(table.cameras) == {"sim://gripper", "sim://scene"}
    for source, camera in told.items():
        there = table.cameras[source]
        for mine, real in zip(
            (camera["pos"], camera["right"], camera["up"]),
            _seen_by(camera, model, there, mujoco, np),
            strict=True,
        ):
            assert real == pytest.approx(mine, abs=1e-4)
        assert model.camera(there).fovy[0] == pytest.approx(camera["fovy"], abs=0.01)
    wrist = told["sim://gripper"]
    assert (wrist["on"], told["sim://scene"]["on"]) == ("gripper", None)
    assert wrist["aspect"] == pytest.approx(16 / 9)  # squeezed into the picture, as recorded
    assert told["sim://scene"]["aspect"] is None


def test_a_scene_tells_its_light_unless_it_is_the_plain_one():
    file = scenefile.parse(DESK.read_text(encoding="utf-8"))
    assert "light" not in describe("cube") and "light" not in describe("desk", file)
    data = scenefile.content(file)
    dusk = describe("desk", scenefile.validate({**data, "look": "dusk"}))["light"]
    assert [one["shadow"] for one in dusk["sources"]] == [True, False]
    lamp = {"from": [0.2, 0.3, 0.5], "to": [0.2, 0, 0], "color": "#ff0000"}
    off = {**lamp, "enabled": False}  # it is in the file, and gives no light
    light = {"level": 0.5, "background": ["#102030", "#405060"], "sources": [off, lamp]}
    told = describe("desk", scenefile.validate({**data, "light": light}))["light"]
    assert told["background"] == ["#102030", "#405060"]
    (source,) = told["sources"]
    assert source["pos"] == [0.2, 0.3, 0.5] and source["to"] == [0.2, 0, 0]
    assert source["width"] == 60 and source["color"][0] > 0.3 and source["color"][1] == 0


def test_a_coloured_table_has_no_picture():
    data = scenefile.content(scenefile.parse(DESK.read_text(encoding="utf-8")))
    data["table"]["color"] = "#203040"
    (table,) = describe("desk", scenefile.validate(data))["statics"][0]["geoms"]
    assert table["color"] == "#203040" and "surface" not in table

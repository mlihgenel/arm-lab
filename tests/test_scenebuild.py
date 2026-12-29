"""A user's scene in the simulation: places, physics, success and its identity."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
import yaml

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import scene, scenebuild, scenefile, units

FILES = sorted((Path(__file__).parent / "fixtures/scenes").glob("*.yaml"))
SCENES = {file.stem: scenefile.parse(file.read_text(encoding="utf-8")) for file in FILES}
every = pytest.mark.parametrize("name", SCENES)


def changed(name: str, change) -> scenefile.SceneFile:
    data = scenefile.content(SCENES[name])
    change(data)
    return scenefile.validate(yaml.safe_load(yaml.safe_dump(data)))


class Table:
    """The compiled scene with the arm at rest, and its objects at the places of a seed."""

    def __init__(self, file: scenefile.SceneFile, seed: int = 1) -> None:
        self.mujoco = pytest.importorskip("mujoco")
        self.file, self.setup = file, scenebuild.UserTable(file)
        self.model = self.mujoco.MjModel.from_xml_string(self.setup.xml(seed, 640, 480))
        self.data, self.probe = (self.mujoco.MjData(self.model) for _ in range(2))
        rest = units.positions_to_radians(REST_POSE, scene.joint_limits(self.model))
        for joint in JOINTS:
            self.data.joint(joint).qpos[0] = rest[joint]
        scene.hold(self.model, self.data)
        self.used = self.setup.reset(self.model, self.data, self.probe, seed)
        self.done = self.setup.success(self.model)
        self.mujoco.mj_forward(self.model, self.data)

    def body(self, name: str):
        return self.data.body(scenebuild.item(name))

    def put(self, name: str, x: float, y: float, z: float, quat=(1, 0, 0, 0)) -> None:
        joint = self.data.joint(scenebuild.item(name))
        joint.qpos[:], joint.qvel[:] = (x, y, z, *quat), 0
        self.mujoco.mj_forward(self.model, self.data)

    def run(self, seconds: float) -> bool:
        told = False
        for _ in range(round(seconds / self.model.opt.timestep)):
            self.mujoco.mj_step(self.model, self.data)
            told = self.done.update(self.data)
        return told


# ---------------------------------------------------------------- what an object is made of


def test_the_parts_of_an_object_are_one_body():
    table = Table(SCENES["workbench"])
    hammer = next(part for part in table.file.objects if part.id == "hammer")
    model, body = table.model, table.body("hammer").id
    mine = [g for g in range(model.ngeom) if model.geom_bodyid[g] == body]
    assert len(mine) == len(hammer.solids()) == 3
    assert model.body_mass[body] == pytest.approx(hammer.mass)
    assert len({tuple(model.geom_rgba[g]) for g in mine}) == 2


def test_a_part_is_where_the_file_says():
    """What MuJoCo made of a mesh has the corners that were worked out without it."""
    from armlab.sim import solids

    table = Table(SCENES["workbench"])
    model, data = table.model, table.data
    for part in table.file.objects:
        body = table.body(part.id)
        mine = [g for g in range(model.ngeom) if model.geom_bodyid[g] == body.id]
        for g, (solid, _) in zip(mine, part.solids(), strict=True):
            if solid.kind not in solids.HULLS:
                continue
            mesh = model.geom_dataid[g]
            first = model.mesh_vertadr[mesh]
            points = model.mesh_vert[first : first + model.mesh_vertnum[mesh]]
            turn, inside = data.geom_xmat[g].reshape(3, 3), body.xmat.reshape(3, 3).T
            found = (points @ turn.T + data.geom_xpos[g] - body.xpos) @ inside.T
            wanted = {tuple(round(v, 4) + 0.0 for v in at) for at in solids.corners(solid)}
            assert {tuple(round(float(v), 4) + 0.0 for v in at) for at in found} == wanted, part.id


def test_a_heap_of_parts_does_not_end_the_simulation():
    """MuJoCo ends the process when it has no memory left for what touches."""

    def heap(data):
        box = {"shape": "box", "size": [0.02, 0.02, 0.02]}
        parts = [{**box, "at": [0.008 * (n % 8), 0.008 * (n // 8), 0]} for n in range(32)]
        one = {"shape": "custom", "parts": parts, "start": {"x": [0.1, 0.5], "y": [-0.4, 0]}}
        data["objects"] = [{"id": f"o{n}", **one} for n in range(5)]
        data["task"]["put"] = "o0"

    mujoco = pytest.importorskip("mujoco")
    setup = scenebuild.UserTable(changed("tidy-desk", heap))
    model = mujoco.MjModel.from_xml_string(setup.xml(1, 640, 480))
    data = mujoco.MjData(model)  # all of them are in one place now
    for _ in range(20):
        mujoco.mj_step(model, data)
    assert data.ncon > 100 and not any(warning.number for warning in data.warning)
    # Another computer finds some more of them in the same heap: that has to fit too.
    assert data.maxuse_arena < 0.75 * data.narena


def test_what_stays_in_its_place_is_not_moved_by_anything():
    table = Table(SCENES["workbench"])
    wall = table.body("wall")
    before = wall.xpos.copy(), wall.xquat.copy()
    assert table.model.body_jntnum[wall.id] == 0
    table.put("cone", *(before[0] + [0, 0, 0.1]))  # falls on it
    table.run(1.0)
    assert table.setup.reset(table.model, table.data, table.probe, 5) == 5
    table.mujoco.mj_forward(table.model, table.data)
    assert (wall.xpos == before[0]).all() and (wall.xquat == before[1]).all()


def test_scenes_without_the_new_fields_stay_what_they_were():
    """Written with the version before objects of parts and own light: datasets hold these."""
    kept = {
        "crowded": "946401f607166a5a",
        "own-camera": "f90e29792022737a",
        "smallest": "d32364c93885b230",
        "tidy-desk": "87ed8fe7101e9e83",
    }
    for name, identity in kept.items():
        assert scenebuild.UserTable(SCENES[name]).scene_id() == identity, name
    for look, identity in (("workshop", "fff3699be701a6d8"), ("dusk", "001b560e42fd9b30")):
        file = changed("tidy-desk", lambda data, look=look: data.update(look=look))
        assert scenebuild.UserTable(file).scene_id() == identity, look


# ---------------------------------------------------------------- places


@every
def test_a_user_scene_loads_and_settles(name):
    table = Table(SCENES[name])
    before = {part.id: table.body(part.id).xpos.copy() for part in table.file.objects}
    assert table.used is not None and table.run(2.0) is False
    for part in table.file.objects:
        assert table.body(part.id).xpos == pytest.approx(before[part.id], abs=0.003), part.id
    assert not any(warning.number for warning in table.data.warning)


@every
def test_places_stay_in_the_area_without_touching(name):
    """MuJoCo says whether two things touch: it knows nothing of how the places are found."""
    table = Table(SCENES[name])
    ground = table.model.geom("table").id
    drawn = set()
    for seed in range(1000):
        found = scenebuild.places(table.file, seed)
        assert found == scenebuild.places(table.file, seed)
        for part in table.file.objects:
            x, y, turn = found[part.id]
            for value, area in ((x, part.start.x), (y, part.start.y), (turn, part.start.turn)):
                low, high = area if isinstance(area, tuple) else (area, area)
                assert low <= value <= high
            if part.fixed:
                assert table.body(part.id).xpos[:2] == pytest.approx([x, y])
                continue
            table.data.joint(scenebuild.item(part.id)).qpos[:] = scenebuild.pose(part, x, y, turn)
        drawn.add(found[table.file.task.put])
        table.mujoco.mj_forward(table.model, table.data)
        touching = [pair for pair in table.data.contact.geom.tolist() if ground not in pair]
        arm = {g for g in range(table.model.ngeom) if table.done._arm[g]}
        assert all(a in arm and b in arm for a, b in touching), seed
    assert len(drawn) == (1 if name == "smallest" else 1000)


def test_what_stays_in_its_place_may_touch_the_rest_but_not_the_arm():
    def fence(data):
        plank = {"shape": "box", "size": [0.2, 0.02, 0.05], "fixed": True}
        data["objects"][1:] = [
            {"id": "one", **plank, "start": {"x": 0.35, "y": 0.1}},
            {"id": "two", **plank, "start": {"x": 0.35, "y": 0.11}},
            {"id": "divider", **plank, "start": {"x": 0.18, "y": 0.17}},
        ]

    found = scenebuild.places(changed("tidy-desk", fence), 1)
    assert found["two"] == (0.35, 0.11, 0) and "block" in found
    for x in (0.05, 0.64):

        def wrong(data, x=x):
            fence(data)
            data["objects"][1]["start"]["x"] = x

        with pytest.raises(scenebuild.NoPlace) as said:
            scenebuild.places(changed("tidy-desk", wrong), 1)
        assert said.value.thing == "one"


def test_a_full_table_says_what_has_no_place():
    def crowd(data):
        data["objects"][1]["start"] = {"x": 0.18, "y": 0.17, "turn": 0}  # in the tray

    with pytest.raises(scenebuild.NoPlace, match="mug"):
        scenebuild.places(changed("tidy-desk", crowd), 1)


def test_a_table_without_room_does_not_stop_the_simulation_for_long():
    """The arm stands still while a place is looked for."""
    import time

    table = Table(SCENES["tidy-desk"])
    before = table.data.qpos.copy()

    def crowd(data):
        data["objects"][1]["start"] = {"x": 0.18, "y": 0.17, "turn": 0}

    full = scenebuild.UserTable(changed("tidy-desk", crowd))
    began = time.perf_counter()
    assert full.reset(table.model, table.data, table.probe, 1) is None
    assert time.perf_counter() - began < 0.5
    assert (table.data.qpos == before).all()
    with pytest.raises(scenebuild.NoPlace, match="mug"):
        full.begin(table.model, table.data, table.probe, 1)


def test_the_simulation_starts_with_the_next_seed_that_has_room(monkeypatch):
    table = Table(SCENES["tidy-desk"])
    real = scenebuild.places

    def tight(file, seed):
        if seed == 7:
            raise scenebuild.NoPlace("no room")
        return real(file, seed)

    monkeypatch.setattr(scenebuild, "places", tight)
    assert table.setup.begin(table.model, table.data, table.probe, 7) == 8


def test_nothing_starts_beside_the_table():
    def away(data):
        data["objects"][1]["start"] = {"x": 0.2, "y": -0.6, "turn": 0}

    with pytest.raises(scenebuild.NoPlace, match="mug"):
        scenebuild.places(changed("tidy-desk", away), 1)


def test_nothing_starts_in_the_foot_of_the_arm():
    def close(data):
        data["objects"][1]["start"] = {"x": 0.05, "y": 0.0, "turn": 0}

    with pytest.raises(scenebuild.NoPlace, match="mug"):
        scenebuild.places(changed("tidy-desk", close), 1)


def test_a_reset_puts_every_object_back_and_leaves_the_arm():
    table = Table(SCENES["crowded"])
    arm = table.data.qpos.copy()
    for part in table.file.objects:
        table.put(part.id, 0.3, 0.3, 0.5)
    assert table.setup.reset(table.model, table.data, table.probe, table.used) == table.used
    assert table.data.qpos == pytest.approx(arm)


def test_no_place_is_under_the_arm():
    table = Table(SCENES["tidy-desk"])
    x, y, turn = scenebuild.places(table.file, 5)["block"]
    probe = Table(SCENES["tidy-desk"])
    # The arm reaches down to where seed 5 has the block.
    probe.data.joint("shoulder_pan").qpos[0] = -math.atan2(y, x)
    for lift in range(-100, 101, 5):
        probe.data.joint("shoulder_lift").qpos[0] = math.radians(lift)
        probe.data.joint("elbow_flex").qpos[0] = 0.0
        probe.data.joint("wrist_flex").qpos[0] = 0.0
        probe.data.joint(scenebuild.item("block")).qpos[:] = scenebuild.pose(
            probe.file.objects[0], x, y, turn
        )
        probe.mujoco.mj_forward(probe.model, probe.data)
        block = probe.model.body(scenebuild.item("block")).id
        pairs = probe.model.geom_bodyid[probe.data.contact.geom]
        if any(block in pair and 0 not in pair for pair in pairs.tolist()):
            break
    else:
        pytest.fail("the arm did not reach the place")
    used = probe.setup.reset(probe.model, probe.data, probe.probe, 5)
    assert used is not None and used != 5


# ---------------------------------------------------------------- success


@every
def test_success_is_told_in_a_user_scene(name):
    table = Table(SCENES[name])
    task = table.file.task
    target = next(part for part in table.file.objects if part.id == task.put)
    into = next(part for part in table.file.containers if part.id == task.into)
    assert table.run(1.0) is False
    height = scenebuild.BOTTOM + target.extent[2] / 2 + 0.002
    # A pencil stands in a cup, as somebody would put it there.
    quat = (1, 0, 0, 0)
    if target.shape == "pencil":
        height, quat = scenebuild.BOTTOM + target.size[0] / 2 + 0.002, (0.70711, 0, 0.70711, 0)
    table.put(task.put, *into.at, height, quat)
    assert table.run(0.3) is False, "too early"
    assert table.run(3.0) is True


def test_beside_on_the_rim_and_in_the_wrong_one_do_not_count():
    table = Table(SCENES["crowded"])
    tray, cup = table.file.containers[:2]
    assert Table(SCENES["crowded"]).run(1.0) is False
    table.put("gripper", *cup.at, scenebuild.BOTTOM + 0.02)
    assert table.run(2.0) is False
    # Held above the tray by nothing: not lying there yet, and then on its rim.
    outside = tray.inner[1] / 2 + scenebuild.WALL + 0.02
    turn = math.radians(tray.turn)
    x, y = tray.at[0] - outside * math.sin(turn), tray.at[1] + outside * math.cos(turn)
    table.put("gripper", x, y, 0.016, (math.cos(turn / 2), 0, 0, math.sin(turn / 2)))
    assert table.run(2.0) is False


def test_a_turned_container_is_measured_along_its_sides():
    table = Table(SCENES["crowded"])
    tray = table.file.containers[0]
    turn = math.radians(tray.turn)
    # In a corner: outside of the same tray without its turn.
    along, across = tray.inner[0] / 2 - 0.022, tray.inner[1] / 2 - 0.012
    x = along * math.cos(turn) - across * math.sin(turn)
    y = along * math.sin(turn) + across * math.cos(turn)
    assert abs(x) > tray.inner[0] / 2 or abs(y) > tray.inner[1] / 2
    table.put(
        "gripper",
        tray.at[0] + x,
        tray.at[1] + y,
        scenebuild.BOTTOM + 0.017,
        (math.cos(turn / 2), 0, 0, math.sin(turn / 2)),
    )
    assert table.run(2.0) is True


def test_on_top_of_another_object_is_not_on_the_bottom():
    table = Table(SCENES["crowded"])
    tray = table.file.containers[0]
    height = next(part for part in table.file.objects if part.id == "world").size[2]
    table.put("world", *tray.at, scenebuild.BOTTOM + height / 2)
    table.put("gripper", *tray.at, scenebuild.BOTTOM + height + 0.016)
    assert table.run(2.0) is False
    assert table.body("gripper").xpos[2] > height, "it still stands there"


def test_an_object_that_the_arm_touches_is_not_let_go():
    table = Table(SCENES["tidy-desk"])
    task = table.file.task
    into = next(part for part in table.file.containers if part.id == task.into)
    size = next(part for part in table.file.objects if part.id == task.put).size
    table.put(task.put, *into.at, scenebuild.BOTTOM + size[2] / 2 - 0.0005)
    assert table.done._lies_there(table.data) is True
    block = table.model.body(scenebuild.item(task.put)).id
    table.data.joint("shoulder_pan").qpos[0] = -math.atan2(into.at[1], into.at[0])
    for lift in range(-100, 101, 5):
        for elbow in range(-90, 91, 15):
            table.data.joint("shoulder_lift").qpos[0] = math.radians(lift)
            table.data.joint("elbow_flex").qpos[0] = math.radians(elbow)
            table.mujoco.mj_forward(table.model, table.data)
            pairs = table.data.contact.geom.tolist()
            bodies = table.model.geom_bodyid
            if any(
                block in (bodies[a], bodies[b]) and (table.done._arm[a] or table.done._arm[b])
                for a, b in pairs
            ):
                assert table.done._lies_there(table.data) is False
                return
    pytest.fail("the arm did not reach the object")


def test_an_object_that_leans_on_the_target_does_not_undo_success():
    table = Table(SCENES["crowded"])
    tray = table.file.containers[0]
    table.put("gripper", *tray.at, scenebuild.BOTTOM + 0.016)
    table.put("world", *tray.at, scenebuild.BOTTOM + 0.031 + 0.026)  # stands on it
    assert table.run(2.0) is True


# ---------------------------------------------------------------- identity and pictures


@every
def test_the_identity_follows_what_is_there_and_where_it_begins(name):
    file = SCENES[name]
    first = scenebuild.UserTable(file).scene_id()
    assert first == scenebuild.UserTable(scenefile.parse(scenefile.dump(file))).scene_id()
    assert first not in {scene.compute_scene_id(scene=known) for known in scene.SCENES}

    def words(data):
        data["title"], data["task"]["text"] = "Other", "Other"

    assert scenebuild.UserTable(changed(name, words)).scene_id() == first
    for change in (
        lambda data: data["objects"][0].update(mass=0.05),
        lambda data: data["objects"][0]["start"].update(x=0.21),  # a seed has another place
        lambda data: data["containers"][0].update(at=[0.2, 0.25]),
        lambda data: data["table"].update(material="white", size=[0.8, 0.8]),
        lambda data: data.update(cameras={"scene": {"from": "side"}}),
    ):
        assert scenebuild.UserTable(changed(name, change)).scene_id() != first


def test_only_a_pencil_needs_the_firm_grip():
    pytest.importorskip("mujoco")
    assert Table(SCENES["smallest"]).model.opt.noslip_iterations == 10
    assert Table(SCENES["tidy-desk"]).model.opt.noslip_iterations == 0


@pytest.mark.parametrize("above", [0.0, 0.001, 0.02])
def test_a_camera_can_look_straight_down(above):
    def down(data):
        view = {"pos": [0.2 + above, 0.0, 0.7], "target": [0.2, 0.0, 0.0], "fov": 50}
        data["cameras"] = {"scene": view}

    table = Table(changed("tidy-desk", down))
    camera = table.data.camera(table.setup.cameras["sim://scene"])
    forward = -camera.xmat.reshape(3, 3)[:, 2]
    assert forward == pytest.approx([-above / 0.7, 0, -1], abs=1e-3)
    assert abs(float(__import__("numpy").linalg.det(camera.xmat.reshape(3, 3))) - 1) < 1e-6


def test_the_named_views_are_those_of_the_built_in_scenes():
    for view in scene.OVERVIEW_ANGLES:
        table = Table(
            changed("tidy-desk", lambda d, v=view: d.update(cameras={"scene": {"from": v}}))
        )
        own, known = (table.data.camera(n) for n in (table.setup.cameras["sim://scene"], view))
        assert own.xpos == pytest.approx(known.xpos) and own.xmat == pytest.approx(known.xmat)

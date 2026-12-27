"""How the simulated arm takes an object and puts it down, worked out from how everything lies."""

from __future__ import annotations

import json
import math
import subprocess

import numpy as np
import pytest

from armlab import oscompat
from armlab.assistant.scenes import CUSTOM_EXAMPLES, EXAMPLE
from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import scenebuild, scenefile
from armlab.sim.scenestore import SceneStore

mujoco = pytest.importorskip("mujoco")

from armlab.sim import pickplace, scene, units  # noqa: E402

AREA = {"x": [0.16, 0.26], "y": [-0.12, 0.02], "turn": [-180, 180]}
HERE = {"x": 0.2, "y": -0.05, "turn": 0}
CUP = {"id": "cup", "shape": "cup", "at": [0.3, -0.1], "inner": [0.07, 0.07], "height": 0.06}


@pytest.fixture(autouse=True)
def patient(monkeypatch):
    """How long it takes depends on the computer of the test."""
    monkeypatch.setattr(pickplace, "LONGEST_S", 300.0)


def made(thing, into=None):
    """The example of the scene tools with another object, and maybe another container."""
    found = json.loads(json.dumps(EXAMPLE))
    found["objects"], found["task"]["put"] = [thing], thing["id"]
    if into is not None:
        found["containers"], found["task"]["in"] = [into], into["id"]
    return found


def turned(axis, degrees):
    half = math.radians(degrees) / 2
    quat = [math.cos(half), 0.0, 0.0, 0.0]
    quat[axis + 1] = math.sin(half)
    return quat


def cube_at(x=0.2, y=-0.05, z=0.0155, quat=(1, 0, 0, 0)):
    return [x, y, z, *quat]


def plan(content, objects, put=None, into=None, joints=REST_POSE, **now):
    task = content["task"]
    request = {
        "scene": content,
        "put": put or task["put"],
        "into": into or task["in"],
        "now": {"joints": joints, "objects": objects, **now},
    }
    return pickplace.plan(request)


def begins(content, seed):
    file = scenefile.validate(content)
    places = scenebuild.places(file, seed)
    return {p.id: scenebuild.pose(p, *places[p.id]) for p in file.objects if not p.fixed}


def carried_out(content, objects, found, **more):
    """Whether the goals do it in a scene that the planner did not make, one goal each 1/60 s."""
    return after(content, objects, found, **more)[0]


def left_by(content, objects, found):
    """How everything lies then."""
    return after(content, objects, found)[1]


def after(content, objects, found, into=None, joints=REST_POSE, turn=0):
    file = scenefile.validate(content)
    if into is not None:
        file = file.model_copy(update={"task": file.task.model_copy(update={"into": into})})
    table = scenebuild.UserTable(file)
    model = mujoco.MjModel.from_xml_string(table.xml(0, 64, 64))
    gripper = model.body("gripper").id
    model.body_quat[gripper] = scene.turned(model.body_quat[gripper].copy(), turn)
    data, limits = mujoco.MjData(model), scene.joint_limits(model)
    for joint in JOINTS:
        data.joint(joint).qpos[0] = units.to_radians(joint, joints[joint], limits[joint])
    for name, place in objects.items():
        data.joint(scenebuild.item(name)).qpos[:] = place
    scene.hold(model, data)
    done, inside = table.success(model), False
    for n, goal in enumerate([*found["goals"], *[found["goals"][-1]] * 90]):
        for joint, value in zip(JOINTS, goal, strict=True):
            data.ctrl[model.actuator(joint).id] = units.to_radians(joint, value, limits[joint])
        while data.time < (n + 1) / found["fps"]:
            mujoco.mj_step(model, data)
            inside = done.update(data)
    return inside, {name: data.joint(scenebuild.item(name)).qpos.tolist() for name in objects}


# ------------------------------------------------------------------ it works


@pytest.mark.parametrize("name", ["cube", "pencil"])
def test_the_built_in_tasks_are_done(name):
    content = {**scenefile.content(SceneStore().get(name)), "look": "studio"}
    for seed in range(4):
        objects = begins(content, seed)
        assert carried_out(content, objects, plan(content, objects)), seed


@pytest.mark.parametrize(
    ("thing", "into"),
    [
        ({"id": "ball", "shape": "sphere", "start": AREA}, {**CUP, "at": [0.2, 0.17]}),
        ({"id": "can", "shape": "cylinder", "start": AREA}, None),
        ({**CUSTOM_EXAMPLES[0], "start": AREA}, None),
        ({**CUSTOM_EXAMPLES[1], "start": AREA}, None),
        (
            {"id": "pencil", "shape": "pencil", "start": HERE},  # it has to go in tip first
            {
                "id": "cup",
                "shape": "cup",
                "at": [0.25, 0.15],
                "inner": [0.08, 0.08],
                "height": 0.09,
            },
        ),
    ],
    ids=["ball", "can", "hammer", "key", "pencil"],
)
def test_things_of_all_shapes_are_put_away(thing, into):
    content = made(thing, into or {**EXAMPLE["containers"][0], "inner": [0.18, 0.14]})
    for seed in range(1 if thing["shape"] == "pencil" else 2):
        objects = begins(content, seed)
        assert carried_out(content, objects, plan(content, objects)), seed


# Where the shorter way to the cube turns the camera on the gripper into the shoulder.
FOLDED = {**REST_POSE, "shoulder_lift": -97.0, "elbow_flex": 92.0, "wrist_flex": 65.0}


def touches_itself(content, objects, found, joints):
    """The parts of the arm that touch each other while it goes."""
    hand = pickplace.Hand(scenefile.validate(content), joints=joints, objects=objects)
    model, data, arm = hand.model, hand.data, np.array(hand.is_arm)
    limits, seen = scene.joint_limits(model), set()
    for n, goal in enumerate(found["goals"]):
        for joint, value in zip(JOINTS, goal, strict=True):
            data.ctrl[model.actuator(joint).id] = units.to_radians(joint, value, limits[joint])
        while data.time < (n + 1) / found["fps"]:
            mujoco.mj_step(model, data)
            for pair in data.contact.geom[arm[data.contact.geom].all(axis=1)]:
                seen.add(frozenset(model.body(model.geom_bodyid[g]).name for g in pair))
    return seen


@pytest.mark.parametrize("seed", [25, 27, 29])
def test_the_arm_does_not_touch_itself(seed):
    objects = begins(EXAMPLE, seed)
    joints = {**FOLDED, "gripper": 16.0, "wrist_roll": 0.0}
    found = plan(EXAMPLE, objects, joints=joints)
    assert touches_itself(EXAMPLE, objects, found, joints) == set()
    assert carried_out(EXAMPLE, objects, found, joints=joints)


def test_an_arm_that_touches_itself_already_may_still_go(monkeypatch):
    """It was stopped like that. What touches now is not in the way of every way."""
    objects = {"cube": cube_at()}
    monkeypatch.setattr(pickplace.Hand, "_touching", lambda self, data: {frozenset((1, 2))})
    assert plan(EXAMPLE, objects)["goals"]


def test_it_says_so_when_every_way_touches_the_arm_itself(monkeypatch):
    answers = iter([set()])
    monkeypatch.setattr(
        pickplace.Hand, "_touching", lambda self, data: next(answers, {frozenset((1, 2))})
    )
    with pytest.raises(pickplace.NoWay, match="touches itself"):
        plan(EXAMPLE, {"cube": cube_at()})


def test_goals_begin_where_the_arm_is_and_are_slow_enough():
    joints = {**REST_POSE, "shoulder_pan": 30.0, "elbow_flex": 40.0}
    objects = {"cube": cube_at()}
    found = plan(EXAMPLE, objects, joints=joints, max_speed=60.0)
    assert found["goals"][0] == pytest.approx([joints[j] for j in JOINTS], abs=0.01)
    steps = [
        abs(b - a)
        for one, two in zip(found["goals"], found["goals"][1:], strict=False)
        for a, b in zip(one, two, strict=True)
    ]
    assert max(steps) <= 60 / found["fps"]
    assert carried_out(EXAMPLE, objects, found, joints=joints)


@pytest.mark.parametrize("turn", scene.GRIPPER_TURNS)
def test_a_turned_gripper_takes_it_too(turn):
    objects = {"cube": cube_at()}
    found = plan(EXAMPLE, objects, gripper_turn=turn)
    assert carried_out(EXAMPLE, objects, found, turn=turn)


@pytest.mark.parametrize(
    "place",
    [cube_at(z=0.0155, quat=turned(0, 90)), cube_at(z=0.0155, quat=turned(1, 180))],
    ids=["on its side", "upside down"],
)
def test_a_cube_may_lie_on_any_of_its_sides(place):
    assert carried_out(EXAMPLE, {"cube": place}, plan(EXAMPLE, {"cube": place}))


def test_a_can_that_fell_over_is_taken_as_it_lies():
    content = made({"id": "can", "shape": "cylinder", "start": HERE})
    wide = scenefile.validate(content).objects[0].extent[0]
    objects = {"can": cube_at(z=wide / 2 + 0.0005, quat=turned(0, 90))}
    assert carried_out(content, objects, plan(content, objects))


def test_from_one_container_to_another():
    """Over the rim: the arm once ran the object into the wall of the cup, from the side."""
    content = {**EXAMPLE, "containers": [*EXAMPLE["containers"], CUP]}
    for degrees in (0, 20, 45):
        objects = {"cube": cube_at(0.2, 0.17, 0.0215, turned(2, degrees))}
        assert carried_out(content, objects, plan(content, objects, into="cup"), into="cup")


@pytest.mark.parametrize("shape", ["tray", "bin"])
def test_several_things_go_into_one_container_one_after_another(shape):
    """The first lies in the middle, so the next ones need another place in there."""
    into = {"id": "box", "shape": shape, "at": [0.22, 0.18], "inner": [0.14, 0.12]}
    into["height"] = 0.02 if shape == "tray" else 0.045
    content = made({"id": "a", "shape": "box", "size": [0.03] * 3, "start": HERE}, into)
    places = {"a": (0.28, -0.1), "b": (0.33, 0.0), "c": (0.22, -0.02)}
    content["objects"] = [
        {**content["objects"][0], "id": name, "start": {"x": x, "y": y, "turn": 0}}
        for name, (x, y) in places.items()
    ]
    file = scenefile.validate(content)
    objects = {name: cube_at(*place) for name, place in places.items()}
    for name in places:
        content["task"]["put"] = name
        found = plan(content, objects)
        assert carried_out(content, objects, found), name
        objects = left_by(content, objects, found)
    area = file.containers[0]
    for x, y, *_ in objects.values():
        assert abs(x - area.at[0]) < area.inner[0] / 2 and abs(y - area.at[1]) < area.inner[1] / 2


def test_a_ball_needs_no_more_room_than_it_is_wide():
    into = {"id": "box", "shape": "tray", "at": [0.22, 0.2], "inner": [0.125, 0.08], "height": 0.02}
    ball = {"id": "a", "shape": "sphere", "size": [0.06] * 3, "start": HERE}
    content = made(ball, into)
    content["objects"].append({"id": "b", "shape": "box", "size": [0.03] * 3, "start": HERE})
    content["objects"][1]["start"] = {"x": 0.3, "y": -0.1, "turn": 0}
    objects = {"a": cube_at(z=0.03), "b": cube_at(0.175, 0.2, 0.021)}
    assert carried_out(content, objects, plan(content, objects))


def test_a_container_without_room_is_said_to_be_full():
    into = {"id": "box", "shape": "tray", "at": [0.22, 0.18], "inner": [0.06, 0.06], "height": 0.02}
    content = made({"id": "a", "shape": "box", "size": [0.03] * 3, "start": HERE}, into)
    content["objects"].append({**content["objects"][0], "id": "b", "start": {"x": 0.3, "y": -0.1}})
    objects = {"a": cube_at(), "b": cube_at(0.22, 0.18, 0.021)}
    with pytest.raises(pickplace.NoWay, match='no room left for "a" in "box"'):
        plan(content, objects)


def test_what_stands_close_by_stays_there():
    cube = EXAMPLE["objects"][0]
    content = {**EXAMPLE, "objects": [cube, {**cube, "id": "b"}, {**cube, "id": "c"}]}
    objects = {"cube": cube_at(), "b": cube_at(x=0.235), "c": cube_at(x=0.165)}
    assert carried_out(content, objects, plan(content, objects))


# ------------------------------------------------------------------ it cannot be done


@pytest.mark.parametrize(
    ("place", "why"),
    [
        (cube_at(0.2, 0.17, 0.0215), pickplace.IN_IT.format("cube", "tray")),
        (cube_at(z=0.02, quat=turned(0, 40)), pickplace.FALLEN.format("cube")),
        (cube_at(y=-0.9, z=-3.0), pickplace.AWAY.format("cube")),
        (cube_at(x=0.55), pickplace.NO_REACH.format("cube")),
    ],
    ids=["in it", "leaning", "on the floor", "too far"],
)
def test_it_says_why_it_cannot(place, why):
    with pytest.raises(pickplace.NoWay) as refused:
        plan(EXAMPLE, {"cube": place})
    assert str(refused.value) == why


def test_what_a_stopped_arm_still_holds_is_put_back_by_a_person_or_a_reset():
    found = plan(EXAMPLE, {"cube": cube_at()})
    file = scenefile.validate(EXAMPLE)
    hand = pickplace.Hand(file, joints=REST_POSE, objects={"cube": cube_at()})
    goals = [np.array(goal) for goal in found["goals"]]
    at = hand.places["cube"]
    for n in range(0, len(goals), 30):  # until it hangs well above the table
        hand.play(hand.data, goals[n : n + 30], hand._joints(hand.data))
        if hand.data.qpos[at + 2] > pickplace.LIFTED_M + 0.02:
            break
    place = hand.data.qpos[at : at + 7].tolist()
    with pytest.raises(pickplace.NoWay) as refused:
        plan(EXAMPLE, {"cube": place}, joints=hand._joints(hand.data))
    assert str(refused.value) == pickplace.HELD.format("cube")


def test_a_way_that_only_just_works_is_not_taken_when_a_better_one_is_there(monkeypatch):
    """A pencil once stayed on the open jaw, one time in five; the first way had worked once."""
    counted = iter([3, 1, 0])
    asked = []

    def failures(self, goals, start, most):
        asked.append(goals)
        return next(counted)

    monkeypatch.setattr(pickplace.Hand, "_failures", failures)
    found = plan(EXAMPLE, {"cube": cube_at()})
    assert len(asked) == 3
    assert found["goals"][-1] == pytest.approx(list(asked[-1][-1]), abs=0.001)


def test_what_is_too_wide_to_lift_is_no_plan():
    content = made({"id": "box", "shape": "box", "size": [0.1, 0.1, 0.05], "start": HERE})
    with pytest.raises(pickplace.NoWay, match="could not lift"):
        plan(content, {"box": cube_at(z=0.0255)})


def test_what_does_not_fit_is_no_plan():
    content = made({"id": "box", "shape": "box", "size": [0.06, 0.03, 0.05], "start": HERE}, None)
    content["containers"] = [{**CUP, "inner": [0.04, 0.04]}]
    content["task"]["in"] = "cup"
    with pytest.raises(pickplace.NoWay, match="found no way to put it"):
        plan(content, {"box": cube_at(z=0.0255)})


def test_it_does_not_look_for_ever(monkeypatch):
    monkeypatch.setattr(pickplace, "LONGEST_S", 0.0)
    with pytest.raises(pickplace.NoWay):
        plan(EXAMPLE, {"cube": cube_at()})


# ------------------------------------------------------------------ the process


def asked(request):
    done = subprocess.run(
        oscompat.module_command("armlab.sim.pickplace"),
        input=json.dumps(request).encode(),
        capture_output=True,
        timeout=60,
    )
    return json.loads(done.stdout.decode().splitlines()[-1])


def test_the_process_answers_with_a_plan_or_with_a_sentence():
    now = {"joints": REST_POSE, "objects": {"cube": cube_at()}}
    request = {"scene": EXAMPLE, "put": "cube", "into": "tray", "now": now}
    found = asked(request)["plan"]
    assert found["fps"] == 60 and all(len(goal) == 6 for goal in found["goals"])
    now["objects"] = {"cube": cube_at(x=0.55)}
    assert asked(request) == {"error": pickplace.NO_REACH.format("cube")}

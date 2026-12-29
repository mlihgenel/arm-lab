"""How the simulated arm takes an object and puts it down, worked out from how everything lies."""

from __future__ import annotations

import itertools
import json
import math
import subprocess
import time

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


# ------------------------------------------------------------------ steady grip


def _close_and_release_rolls(goals: list[list[float]]) -> tuple[float, float]:
    """Return ``(closing_wrist_roll, release_wrist_roll)`` in arm units (degrees)."""
    arr = np.asarray(goals, dtype=float)
    grip = arr[:, 5]
    mid = 0.5 * (float(grip.max()) + float(grip.min()))
    seen_open = np.maximum.accumulate(grip) > mid
    close_idx = int(np.nonzero(seen_open & (grip <= mid))[0][0])
    # First frame after closing where the gripper opens again to release in the container.
    release_rel = int(np.nonzero(grip[close_idx:] > mid)[0][0])
    release_idx = close_idx + release_rel
    return float(arr[close_idx, 4]), float(arr[release_idx, 4])


@pytest.mark.parametrize("gripper_turn", [0, 270])
def test_cube_turns_use_the_same_wrist_roll(gripper_turn):
    """Visually identical 0/90/180/270-deg cubes must close and release with the same wrist_roll."""
    close_rolls, release_rolls = [], []
    for deg in (0, 90, 180, 270):
        objects = {"cube": cube_at(quat=turned(2, deg))}
        found = plan(EXAMPLE, objects, gripper_turn=gripper_turn)
        assert carried_out(EXAMPLE, objects, found, turn=gripper_turn), deg
        c_roll, r_roll = _close_and_release_rolls(found["goals"])
        close_rolls.append(c_roll)
        release_rolls.append(r_roll)
    assert max(close_rolls) - min(close_rolls) <= 5.0, close_rolls
    assert max(release_rolls) - min(release_rolls) <= 5.0, release_rolls


def test_rectangular_box_180_turns_use_the_same_wrist_roll():
    """A rectangular box rotated by 180 deg looks identical and must use the same wrist_roll."""
    content = made({"id": "bar", "shape": "box", "size": [0.06, 0.03, 0.03], "start": HERE})
    close_rolls, release_rolls = [], []
    for deg in (25, 205):
        objects = {"bar": cube_at(quat=turned(2, deg))}
        found = plan(content, objects, gripper_turn=270)
        assert carried_out(content, objects, found, turn=270), deg
        c_roll, r_roll = _close_and_release_rolls(found["goals"])
        close_rolls.append(c_roll)
        release_rolls.append(r_roll)
    assert max(close_rolls) - min(close_rolls) <= 5.0, close_rolls
    assert max(release_rolls) - min(release_rolls) <= 5.0, release_rolls

    """An upright cylinder looks identical at any yaw and must use the same wrist_roll."""
    content = made({"id": "can", "shape": "cylinder", "start": HERE})
    height = scenefile.validate(content).objects[0].extent[2]
    close_rolls, release_rolls = [], []
    for deg in (0, 37, 123, 211):
        objects = {"can": cube_at(z=height / 2 + 0.0005, quat=turned(2, deg))}
        found = plan(content, objects, gripper_turn=270)
        assert carried_out(content, objects, found, turn=270), deg
        c_roll, r_roll = _close_and_release_rolls(found["goals"])
        close_rolls.append(c_roll)
        release_rolls.append(r_roll)
    assert max(close_rolls) - min(close_rolls) <= 5.0, close_rolls
    assert max(release_rolls) - min(release_rolls) <= 5.0, release_rolls


def test_down_tries_high_drop_and_other_spots_within_ways_down_budget():
    """Bulgu 1: within WAYS_DOWN budget, _down still tries both heights (deep bin) and spots."""
    # 1) Deep bin (height > 0.03): first WAYS_DOWN (4) candidates must include both low & high z.
    deep_bin = {
        "id": "bin",
        "shape": "bin",
        "at": [0.22, 0.17],
        "inner": [0.12, 0.12],
        "height": 0.06,
    }
    content = made({"id": "cube", "shape": "box", "size": [0.03] * 3, "start": HERE}, deep_bin)
    hand = pickplace.Hand(
        scenefile.validate(content), joints=REST_POSE, objects={"cube": cube_at()}
    )
    hand.spots = hand._spots()
    assert len(hand.spots) == 1
    _, held, grip = next(hand._holds())

    # Spy on _reach to record the exact (x, y, z) point of each yielded low pose.
    seen_points: dict[bytes, tuple[float, float, float]] = {}
    orig_reach = hand._reach

    def spy_reach(point, yaw, lean, grasp, opened):
        q = orig_reach(point, yaw, lean, grasp, opened)
        if q is not None:
            seen_points[q.tobytes()] = (float(point[0]), float(point[1]), float(point[2]))
        return q

    hand._reach = spy_reach  # type: ignore[method-assign]
    first_four = list(itertools.islice(hand._down(held, grip), pickplace.WAYS_DOWN))
    zs = {round(seen_points[low.tobytes()][2], 3) for _, low in first_four}
    assert len(zs) >= 2, f"only tried drop heights {zs} within WAYS_DOWN={pickplace.WAYS_DOWN}"

    # 2) Crowded tray: first WAYS_DOWN * 2 (8) candidates must try multiple distinct spots.
    tray = {
        "id": "tray",
        "shape": "tray",
        "at": [0.22, 0.18],
        "inner": [0.16, 0.12],
        "height": 0.02,
    }
    crowded = made({"id": "a", "shape": "box", "size": [0.03] * 3, "start": HERE}, tray)
    crowded["objects"].append({**crowded["objects"][0], "id": "b", "start": {"x": 0.3, "y": -0.1}})
    objs = {"a": cube_at(), "b": cube_at(0.22, 0.18, 0.021)}
    hand2 = pickplace.Hand(scenefile.validate(crowded), joints=REST_POSE, objects=objs)
    hand2.spots = hand2._spots()
    assert len(hand2.spots) >= 3
    _, held2, grip2 = next(hand2._holds())

    seen_xy: dict[bytes, tuple[float, float]] = {}
    orig_reach2 = hand2._reach

    def spy_reach2(point, yaw, lean, grasp, opened):
        q = orig_reach2(point, yaw, lean, grasp, opened)
        if q is not None:
            seen_xy[q.tobytes()] = (round(float(point[0]), 3), round(float(point[1]), 3))
        return q

    hand2._reach = spy_reach2  # type: ignore[method-assign]
    budget = pickplace.WAYS_DOWN * min(2, len(hand2.spots))
    first_eight = list(itertools.islice(hand2._down(held2, grip2), budget))
    spots_tried = {seen_xy[low.tobytes()] for _, low in first_eight}
    assert len(spots_tried) >= 3, f"only tried spots {spots_tried} within budget {budget}"


def test_down_ranks_by_real_carried_roll_and_transition_travel(monkeypatch):
    """Bulgu 2: _down uses actual carried state.qpos wrist_roll and total upper+lower travel."""
    hand = pickplace.Hand(
        scenefile.validate(EXAMPLE), joints=REST_POSE, objects={"cube": cube_at()}
    )
    hand.spots = hand._spots()
    _, held, grip = next(hand._holds())

    # Fake _reach: turn near 0 has tiny low diff (0.05) but huge high detour (1.50);
    # turn near pi/2 has smooth travel (high=0.20, low=0.20).
    def fake_reach(point, yaw, lean, grasp, opened):
        q = np.zeros(6)
        norm = abs(math.remainder(yaw, 2 * math.pi))
        is_high = float(point[2]) > 0.06
        if norm < 0.2:
            q[4] = 1.50 if is_high else 0.05
        elif abs(norm - math.pi / 2) < 0.2:
            q[4] = 0.20
        else:
            q[4] = 2.0
        return q

    monkeypatch.setattr(hand, "_reach", fake_reach)
    high, low = next(hand._down(held, grip, carry_roll=0.0))
    assert float(low[4]) == pytest.approx(0.20), (float(high[4]), float(low[4]))

    # Verify find() passes actual state.qpos[wrist_roll] after play(), not planned up[4].
    hand2 = pickplace.Hand(
        scenefile.validate(EXAMPLE), joints=REST_POSE, objects={"cube": cube_at()}
    )
    passed_rolls: list[float] = []
    orig_play = hand2.play

    class _Done(Exception):
        pass

    def lagged_play(data, goals, sent, uneven=None):
        out = orig_play(data, goals, sent, uneven)
        data.qpos[hand2.qpos[4]] = 1.2345  # simulate motor lag vs planned up[4]
        return out

    def spy_down(h, g, carry_roll=None):
        passed_rolls.append(carry_roll)
        raise _Done

    monkeypatch.setattr(hand2, "play", lagged_play)
    monkeypatch.setattr(hand2, "_down", spy_down)
    with pytest.raises(_Done):
        hand2.find()
    assert passed_rolls == [pytest.approx(1.2345, abs=1e-6)]


def test_round_target_falls_back_to_legacy_yaw_when_canonical_all_fail(monkeypatch):
    """Bulgu 3: if all 8 canonical heading-grid yaws fail, fall back to legacy object yaws."""
    content = made({"id": "can", "shape": "cylinder", "start": HERE})
    height = scenefile.validate(content).objects[0].extent[2]
    legacy_deg = 17.0  # off the heading + k*45 grid
    objects = {"can": cube_at(z=height / 2 + 0.0005, quat=turned(2, legacy_deg))}
    hand = pickplace.Hand(scenefile.validate(content), joints=REST_POSE, objects=objects)

    target_yaw = math.remainder(math.radians(legacy_deg), 2 * math.pi)
    orig_reach = hand._reach

    def only_legacy(point, yaw, lean, grasp, opened):
        if abs(math.remainder(yaw - target_yaw, 2 * math.pi)) > 0.05:
            return None
        return orig_reach(point, yaw, lean, grasp, opened)

    monkeypatch.setattr(hand, "_reach", only_legacy)
    holds = list(hand._holds())
    assert len(holds) >= 1
    assert abs(math.remainder(holds[0][1][1] - target_yaw, 2 * math.pi)) <= 0.05


def test_fixed_obstacle_refuses_contact_with_clear_message_and_ignores_initial_contact(monkeypatch):
    """Item 4: Hand detects real fixed-obstacle contact, refuses new contact, ignores start."""
    block = {
        "id": "wall",
        "shape": "box",
        "size": [0.03, 0.04, 0.05],
        "fixed": True,
        "start": {"x": 0.2695, "y": -0.05, "turn": 0},
    }
    content = {**json.loads(json.dumps(EXAMPLE)), "objects": [*EXAMPLE["objects"], block]}

    # 0) Real MuJoCo contact detection (no monkeypatch):
    #    cube far from fixed wall -> no initial contact; cube placed touching wall -> detected.
    far_hand = pickplace.Hand(
        scenefile.validate(content), joints=REST_POSE, objects={"cube": cube_at(0.20, -0.05)}
    )
    assert far_hand._fixed_from_start == set()
    touching_objs = {"cube": cube_at(0.24, -0.05, 0.0155)}
    touching_hand = pickplace.Hand(
        scenefile.validate(content), joints=REST_POSE, objects=touching_objs
    )
    assert touching_hand._fixed_from_start, "expected real MuJoCo contact with fixed wall"
    # Even when touching the fixed wall at start, Hand ignores that initial pair and can plan.
    assert carried_out(content, touching_objs, plan(content, touching_objs))

    # 1) New contact during motion (no initial contact) -> refused with clear FIXED message.
    calls = iter([set()])
    monkeypatch.setattr(
        pickplace.Hand,
        "_touching_fixed",
        lambda self, data: next(calls, {frozenset((1, 99))}),
    )
    with pytest.raises(pickplace.NoWay, match="fixed obstacle"):
        plan(content, {"cube": cube_at(0.20, -0.05)})

    # 2) Already touching the same fixed obstacle at start -> initial contact ignored, succeeds.
    monkeypatch.setattr(
        pickplace.Hand,
        "_touching_fixed",
        lambda self, data: {frozenset((1, 99))},
    )
    assert plan(content, {"cube": cube_at(0.20, -0.05)})["goals"]


def test_holds_picks_closest_wrist_roll_for_different_start_angles():
    """Item 5: changing starting wrist_roll changes chosen cube grasp to minimize wrist turn."""
    chosen: dict[float, float] = {}
    for start_roll in (-80.0, 0.0, 80.0):
        joints = {**REST_POSE, "wrist_roll": start_roll}
        found = plan(EXAMPLE, {"cube": cube_at()}, joints=joints, gripper_turn=0)
        assert carried_out(EXAMPLE, {"cube": cube_at()}, found, joints=joints, turn=0)
        c_roll, _ = _close_and_release_rolls(found["goals"])
        chosen[start_roll] = c_roll
        assert abs(c_roll - start_roll) <= 50.0, (start_roll, c_roll)
    assert chosen[80.0] - chosen[-80.0] >= 60.0, chosen


def test_round_target_find_falls_back_to_legacy_drop_yaw(monkeypatch):
    """Round 3.1: when canonical drop yaws fail for a round target, find() tries legacy drops."""
    tray = {
        "id": "tray",
        "shape": "tray",
        "at": [0.22, 0.17],
        "inner": [0.14, 0.12],
        "height": 0.02,
        "turn": 20,
    }
    content = made({"id": "can", "shape": "cylinder", "start": HERE}, tray)
    file = scenefile.validate(content)
    height = file.objects[0].extent[2]
    legacy_deg = 17.0
    objects = {"can": cube_at(z=height / 2 + 0.0005, quat=turned(2, legacy_deg))}
    hand = pickplace.Hand(file, joints=REST_POSE, objects=objects)

    into = file.containers[0]
    first = math.radians(into.turn)
    ahead = math.atan2(into.at[1], into.at[0] - scene.PAN_X)
    canonical_drop = [
        *[math.remainder(ahead + k * math.pi / 4, 2 * math.pi) for k in range(8)],
        *[math.remainder(k * math.pi, 2 * math.pi) for k in range(2)],
    ]
    # Pick up at legacy yaw (turned + 0) -> relative = 0 -> legacy flat drop yaws are first + k*pi/2
    legacy_pickup_yaw = math.remainder(math.radians(legacy_deg), 2 * math.pi)
    orig_reach = hand._reach

    def block_canonical(point, yaw, lean, grasp, opened):
        if float(point[1]) > 0.05:  # over the container (drop)
            if any(abs(math.remainder(yaw - c, 2 * math.pi)) <= 0.05 for c in canonical_drop):
                return None
            if abs(math.remainder(yaw - first, math.pi / 2)) > 0.05:
                return None
        else:  # over the pickup area
            if abs(math.remainder(yaw - legacy_pickup_yaw, 2 * math.pi)) > 0.05:
                return None
        return orig_reach(point, yaw, lean, grasp, opened)

    monkeypatch.setattr(hand, "_reach", block_canonical)
    goals = hand.find()
    assert goals
    found = {"fps": pickplace.HZ, "goals": [[round(float(v), 3) for v in g] for g in goals]}
    assert carried_out(content, objects, found)


def test_down_is_lazy_respects_late_and_crowded_deep_bin_within_25s(monkeypatch):
    """Round 3.2: _down ranks lazily (1 target per turn), respects _late, and runs within 25s."""
    deep_bin = {
        "id": "bin",
        "shape": "bin",
        "at": [0.22, 0.17],
        "inner": [0.16, 0.14],
        "height": 0.06,
    }
    crowded = made({"id": "a", "shape": "box", "size": [0.03] * 3, "start": HERE}, deep_bin)
    crowded["objects"].append({**crowded["objects"][0], "id": "b", "start": {"x": 0.3, "y": -0.1}})
    objs = {"a": cube_at(), "b": cube_at(0.22, 0.17, 0.021)}
    hand = pickplace.Hand(scenefile.validate(crowded), joints=REST_POSE, objects=objs)
    hand.spots = hand._spots()
    assert len(hand.spots) >= 4
    _, held, grip = next(hand._holds())

    # Part A: lazy IK — 4 turns x 2 heights x >=4 spots = >=32 targets in group 0;
    # ranking must only solve 1 target (low + high) per turn (8 calls), and lazily solve the next.
    calls = 0

    def fake_reach(point, yaw, lean, grasp, opened):
        nonlocal calls
        calls += 1
        return np.zeros(6)

    monkeypatch.setattr(hand, "_reach", fake_reach)
    gen = hand._down(held, grip)
    assert next(gen) is not None
    assert calls == 8, f"expected 8 lazy IK calls (4 turns x low+high), got {calls}"
    assert next(gen) is not None
    assert calls == 10, f"expected 2 more IK calls for second yielded target, got {calls}"

    # Part B: expired deadline stops before calling _reach (and stops mid-group when expiring).
    calls = 0
    hand._until = time.monotonic() - 1.0
    assert list(hand._down(held, grip)) == []
    assert calls == 0, f"expected 0 _reach calls after _late(), got {calls}"

    calls = 0
    hand._until = math.inf

    def expire_after_two(point, yaw, lean, grasp, opened):
        nonlocal calls
        calls += 1
        if calls >= 2:
            hand._until = time.monotonic() - 1.0
        return np.zeros(6)

    monkeypatch.setattr(hand, "_reach", expire_after_two)
    assert list(hand._down(held, grip)) == []
    assert calls == 2, f"expected _down to stop mid-group after _late(), got {calls}"

    # Part C: real 25s live budget (no patient override) on crowded deep bin.
    monkeypatch.setattr(pickplace, "LONGEST_S", 25.0)
    t0 = time.monotonic()
    found = plan(crowded, objs)
    elapsed = time.monotonic() - t0
    assert elapsed < 25.0, f"crowded deep bin took {elapsed:.2f}s (>= 25s)"
    assert carried_out(crowded, objs, found)


def test_down_preserves_order_for_pencil_and_parts_and_pairs_rect_box(monkeypatch):
    """Round 3.3: _down only reorders visually equivalent turns; pencil & parts keep old order."""
    tray = {
        "id": "tray",
        "shape": "tray",
        "at": [0.22, 0.17],
        "inner": [0.16, 0.16],
        "height": 0.02,
    }

    # Part A: pencil and multi-part custom object must keep exact original turn order.
    pencil_scene = made({"id": "pencil", "shape": "pencil", "start": HERE}, tray)
    part_obj = json.loads(json.dumps(CUSTOM_EXAMPLES[0]))
    part_obj["start"] = HERE
    part_scene = made(part_obj, tray)
    for label, content in (("pencil", pencil_scene), ("custom", part_scene)):
        file = scenefile.validate(content)
        obj_id = file.objects[0].id
        z = file.objects[0].extent[2] / 2 + 0.0005
        hand = pickplace.Hand(file, joints=REST_POSE, objects={obj_id: cube_at(z=z)})
        hand.spots = hand._spots()
        _, held, grip = next(hand._holds())
        first_yaw = math.remainder(held[1] - math.radians(hand.lying.turn), 2 * math.pi)

        def fake_reach(point, yaw, lean, grasp, opened, target_yaw=first_yaw):
            q = np.zeros(6)
            # Penalize the original first turn heavily; others have 0 travel.
            q[4] = 2.5 if abs(math.remainder(yaw - target_yaw, 2 * math.pi)) < 0.1 else 0.0
            return q

        monkeypatch.setattr(hand, "_reach", fake_reach)
        _, low = next(hand._down(held, grip, carry_roll=0.0))
        assert float(low[4]) == pytest.approx(2.5), f"{label} drop order was unexpectedly reordered"

    # Part B: rectangular box only reorders 180-deg pairs ({0, 180} before {90, 270}).
    rect_scene = made(
        {"id": "bar", "shape": "box", "size": [0.05, 0.025, 0.025], "start": HERE}, tray
    )
    rect_file = scenefile.validate(rect_scene)
    rect_hand = pickplace.Hand(rect_file, joints=REST_POSE, objects={"bar": cube_at(z=0.013)})
    rect_hand.spots = rect_hand._spots()
    _, rect_held, rect_grip = next(rect_hand._holds())
    rel = rect_held[1] - math.radians(rect_hand.lying.turn)

    def fake_rect_reach(point, yaw, lean, grasp, opened):
        q = np.zeros(6)
        turn = math.remainder(yaw - rel, 2 * math.pi)
        if abs(turn) < 0.1:
            q[4] = 1.5  # 0 deg
        elif abs(abs(turn) - math.pi) < 0.1:
            q[4] = 0.4  # 180 deg (equivalent to 0 deg, lower travel)
        else:
            q[4] = 0.0  # 90 / 270 deg (NOT equivalent to 0 deg, must not jump ahead)
        return q

    monkeypatch.setattr(rect_hand, "_reach", fake_rect_reach)
    first_two = [
        round(float(low[4]), 2)
        for _, low in itertools.islice(rect_hand._down(rect_held, rect_grip, carry_roll=0.0), 2)
    ]
    assert first_two == [0.4, 1.5], f"rect box jumped non-equivalent 90/270 ahead: {first_two}"


def test_round_target_find_falls_back_to_legacy_drop_after_canonical_let_go_rejects(monkeypatch):
    """Closing fix: when WAYS_DOWN reachable canonical drops fail in _let_go, find tries legacy."""
    tray = {
        "id": "tray",
        "shape": "tray",
        "at": [0.22, 0.17],
        "inner": [0.14, 0.12],
        "height": 0.02,
        "turn": 20,
    }
    content = made({"id": "can", "shape": "cylinder", "start": HERE}, tray)
    file = scenefile.validate(content)
    height = file.objects[0].extent[2]
    objects = {"can": cube_at(z=height / 2 + 0.0005, quat=turned(2, 17.0))}
    hand = pickplace.Hand(file, joints=REST_POSE, objects=objects)

    into = file.containers[0]
    ahead = math.atan2(into.at[1], into.at[0] - scene.PAN_X)
    canonical_drop = [
        *[math.remainder(ahead + k * math.pi / 4, 2 * math.pi) for k in range(8)],
        *[math.remainder(k * math.pi, 2 * math.pi) for k in range(2)],
    ]

    yaw_by_q: dict[bytes, float] = {}
    orig_reach = hand._reach

    def record_reach(point, yaw, lean, grasp, opened):
        q = orig_reach(point, yaw, lean, grasp, opened)
        if q is not None:
            yaw_by_q[q.tobytes()] = float(yaw)
        return q

    canonical_rejected = 0
    legacy_tried = 0
    orig_let_go = hand._let_go

    def reject_canonical_let_go(state, up, over, down, sent):
        nonlocal canonical_rejected, legacy_tried
        drop_yaw = yaw_by_q[down.tobytes()]
        if any(abs(math.remainder(drop_yaw - c, 2 * math.pi)) <= 0.05 for c in canonical_drop):
            canonical_rejected += 1
            return None
        legacy_tried += 1
        return orig_let_go(state, up, over, down, sent)

    monkeypatch.setattr(hand, "_reach", record_reach)
    monkeypatch.setattr(hand, "_let_go", reject_canonical_let_go)
    goals = hand.find()
    assert goals
    assert canonical_rejected >= pickplace.WAYS_DOWN
    assert legacy_tried >= 1
    found = {"fps": pickplace.HZ, "goals": [[round(float(v), 3) for v in g] for g in goals]}
    assert carried_out(content, objects, found)

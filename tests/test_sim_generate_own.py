"""Making episodes in a scene that the user built: what varies there, and what must not."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import random
import time

import numpy as np
import pytest

pytest.importorskip("mujoco")

from armlab.assistant.scenes import EXAMPLE  # noqa: E402
from armlab.sim import generate, pickplace, scene, scenebuild, scenefile  # noqa: E402

SMALL = (64, 48)
CUP = {"id": "cup", "shape": "cup", "at": [0.33, -0.14], "inner": [0.07, 0.07], "height": 0.08}
BLOCK = {
    "id": "block",
    "shape": "box",
    "size": [0.03, 0.08, 0.05],
    "fixed": True,
    "start": {"x": 0.34, "y": 0.04, "turn": 0},
}
BALL = {"id": "ball", "shape": "sphere", "start": {"x": 0.33, "y": [0.1, 0.2]}}
LAMPS = [
    {"from": [0.5, 0.6, 0.9], "level": 0.8, "color": "#ffe2bd"},
    {"from": [0.3, -0.4, 0.6], "level": 0.6, "shadow": False},
    {"from": [0.0, 0.5, 0.7], "level": 1.0, "enabled": False},
]


def made(**changes) -> scenefile.SceneFile:
    content = {**copy.deepcopy(EXAMPLE), **changes}
    return scenefile.validate(content)


CUBE_TRAY = made()
CROWDED = made(
    objects=[*EXAMPLE["objects"], BLOCK, BALL],
    containers=[*EXAMPLE["containers"], CUP],
    light={"sources": LAMPS},
)


def own(file: scenefile.SceneFile = CUBE_TRAY, **changes) -> generate.Generator:
    options = {"scene": "mine", "file": file, "variation": "place", "size": SMALL}
    return generate.Generator(**{**options, **changes})


def snapshot(model) -> dict[str, bytes]:
    names = (
        *generate.Generator.CHANGED,
        "light_specular",
        "light_castshadow",
        "geom_size",
        "geom_pos",
        "body_pos",
    )
    return {name: getattr(model, name).tobytes() for name in names}


def colours(maker, name: str) -> np.ndarray:
    body = maker.model.body(scenebuild.item(name)).id
    return maker.model.geom_rgba[maker.model.geom_bodyid == body].copy()


# ---------------------------------------------------------------- the built-in scenes


# Worked out before scenes of the user could be used here. 1004, 1008, 1009, 1016: the arm covers
# the first place, and another one is drawn.
BEFORE = {
    ("pencil", "place"): {
        7: (7, "97357a898e2c"),
        1000: (1000, "89950f33d636"),
        1004: (805726719, "0dfc4ca16c4b"),
        1008: (968014265, "857c5dd0b540"),
    },
    ("pencil", "all"): {
        7: (7, "60dec4712157"),
        1000: (1000, "4860cb6855e4"),
        1004: (805726719, "d3453782e7a5"),
        1008: (968014265, "ec6411120648"),
    },
    ("cube", "place"): {
        7: (7, "97357a898e2c"),
        1000: (1000, "89950f33d636"),
        1009: (530244297, "2c18c0b01088"),
        1016: (1016, "301ab7c6748b"),  # free, now that the arm rises from the table first
    },
    ("cube", "all"): {
        7: (7, "3f605ba11913"),
        1000: (1000, "99b1742fe3b2"),
        1009: (530244297, "805b2822f1bc"),
        1016: (1016, "0fdefe705dc9"),
    },
}


@pytest.mark.parametrize(("name", "variation"), BEFORE)
def test_the_built_in_scenes_are_as_before(name, variation):
    turn = 270 if name == "pencil" else 0
    maker = generate.Generator(scene=name, variation=variation, gripper_turn=turn, size=SMALL)
    for seed, (place, digest) in BEFORE[name, variation].items():
        maker.prepare(seed)
        values = json.dumps(maker.values, sort_keys=True).encode()
        assert (maker.place, hashlib.sha256(values).hexdigest()[:12]) == (place, digest), seed


# ---------------------------------------------------------------- what is on the table


def test_other_things_on_the_table_are_not_the_arm():
    maker = own(CROWDED)
    arm = {maker.model.body(b).name for b in maker.model.geom_bodyid[maker._is_arm]}
    assert "gripper" in arm and "world" not in arm
    assert not any(name.startswith(scenebuild.item("")) for name in arm)
    target = {maker.model.body(b).name for b in maker.model.geom_bodyid[maker._is_target]}
    assert target == {scenebuild.item("cube")}


def test_everything_begins_where_the_scene_puts_it():
    maker = own(CROWDED)
    maker.prepare(12)
    for name, (x, y, _) in scenebuild.places(CROWDED, maker.place).items():
        at = maker.data.body(scenebuild.item(name)).xpos
        assert at[:2] == pytest.approx((x, y), abs=0.003), name


def test_a_scene_without_room_is_refused_and_says_so():
    # The arm begins folded above this place, whatever the seed is.
    under = {**EXAMPLE["objects"][0], "start": {"x": 0.13, "y": 0.0, "turn": 0}}
    tall = {**under, "size": [0.04, 0.04, 0.1]}
    with pytest.raises(generate.Rejected, match="no free place") as refused:
        own(made(objects=[tall])).prepare(3)
    assert refused.value.gate == "plan"


# ---------------------------------------------------------------- what varies


def test_each_kind_of_variation_adds_to_the_one_before():
    place, look, everything = (
        generate.vary_own(5, level, CROWDED) for level in generate.VARIATIONS
    )
    assert set(place) == {"start", "slower"}
    assert set(look) - set(place) == {"camera_mm", "camera_deg", "lamps", "colours"}
    assert set(everything) - set(look) == {"friction", "mass"}
    assert all(everything[key] == value for key, value in look.items())
    assert json.loads(json.dumps(everything)) == everything  # it goes into the dataset
    with pytest.raises(ValueError, match="variation"):
        generate.vary_own(5, "some", CROWDED)


def test_the_ranges_hold():
    for seed in range(200):
        v = generate.vary_own(seed, "all", CROWDED)
        assert 1.0 <= v["slower"] <= 1.6
        assert max(map(abs, v["camera_mm"])) <= 5 and max(map(abs, v["camera_deg"])) <= 2
        assert all(0.6 <= lamp["level"] <= 1.2 for lamp in v["lamps"])
        assert all(max(map(abs, lamp["mm"])) <= 50 for lamp in v["lamps"])
        assert max(abs(c) for shift in v["colours"].values() for c in shift) <= 0.08
        assert 0.8 <= v["friction"] <= 1.2 and 0.8 <= v["mass"] <= 1.2


def test_a_table_keeps_its_picture():
    """In a built-in scene the sky is the only texture, and all of it is painted over."""
    for material in ("oak", "white", "felt", "steel"):
        maker = own(made(table={"material": material}), variation="look")
        before = maker.model.tex_data.copy()
        maker.prepare(7)
        assert np.array_equal(maker.model.tex_data, before), material


def test_lamps_that_are_off_stay_off_and_shadows_stay():
    maker = own(CROWDED, variation="look")
    assert maker.model.nlight == 2 and maker.model.light_castshadow.tolist() == [True, False]
    level, at = maker.model.light_diffuse.copy(), maker.model.light_pos.copy()
    maker.prepare(3)
    assert len(maker.values["lamps"]) == 2
    assert maker.model.light_castshadow.tolist() == [True, False]
    for n, lamp in enumerate(maker.values["lamps"]):
        assert maker.model.light_diffuse[n] == pytest.approx(level[n] * lamp["level"])
        moved = 1000 * (maker.model.light_pos[n] - at[n])
        assert moved == pytest.approx(lamp["mm"], abs=1e-6)


def test_the_two_lights_of_a_look_vary_too():
    assert len(generate.vary_own(1, "look", CUBE_TRAY)["lamps"]) == own().model.nlight == 2


def test_colours_stay_near_the_ones_of_the_user():
    maker = own(CROWDED, variation="look")
    names = ("cube", "ball", "block", "tray", "cup")
    before = {name: colours(maker, name) for name in names}
    maker.prepare(3)
    for name in names:
        change = colours(maker, name) - before[name]
        assert 0 < np.abs(change[:, :3]).max() <= 0.0801, name
        assert np.all(change[:, 3] == 0)  # as solid as before
    assert maker.model.geom_rgba.min() >= 0 and maker.model.geom_rgba.max() <= 1


def test_weight_and_friction_are_those_of_the_object():
    maker = own(CROWDED, variation="all")
    body = maker.model.body(scenebuild.item("cube")).id
    mass, friction = maker.model.body_mass.copy(), maker.model.geom_friction.copy()
    maker.prepare(3)
    change = maker.model.body_mass / np.where(mass, mass, 1)
    assert change[body] == pytest.approx(maker.values["mass"])
    assert np.array_equal(np.delete(maker.model.body_mass, body), np.delete(mass, body))
    assert maker.model.geom_friction[:, 0] == pytest.approx(
        friction[:, 0] * maker.values["friction"]
    )


def test_each_episode_begins_as_if_none_was_before():
    maker = own(CROWDED, variation="all")
    maker.prepare(1)
    first, at = snapshot(maker.model), maker.data.qpos.copy()
    maker.prepare(2)
    assert snapshot(maker.model) != first
    maker.prepare(1)
    assert snapshot(maker.model) == first
    assert np.array_equal(maker.data.qpos, at)


# ---------------------------------------------------------------- one episode


@pytest.fixture(scope="module")
def taken():
    maker = own(CROWDED, variation="all")
    try:
        yield maker, maker.take(5)
    finally:
        maker.close()


def test_an_episode_ends_with_the_object_in_its_container(taken):
    maker, take = taken
    assert len(take.actions) == len(take.states) == len(take.poses) > 200
    x, y, z = take.poses[-1][maker.target_qpos : maker.target_qpos + 3]
    tray = CROWDED.containers[0]
    assert abs(x - tray.at[0]) < 0.06 and abs(y - tray.at[1]) < 0.05 and z < 0.05
    speed = np.abs(np.diff(take.actions, axis=0)).max() * generate.RECORD_HZ
    assert speed <= generate.MAX_SPEED
    assert take.start_at == pytest.approx(
        scenebuild.places(CROWDED, take.place)["cube"][:2], abs=0.003
    )


@pytest.mark.parametrize("step", [6.0, 10.0])
def test_the_arm_keeps_up_with_what_is_sent(step):
    """Further behind than ``max_relative_target``, the goals would jump with every tremble."""
    for seed in (2, 5):
        take = own(CROWDED, max_relative_target=step).take(seed)
        behind = np.abs(take.actions - take.states)[:, :5]  # the gripper presses on what it holds
        assert behind.max() < step - 0.1, seed


def test_its_pictures_can_be_drawn_from_every_camera(taken):
    maker, take = taken
    try:
        assert sum(1 for _ in maker.pictures(take)) == len(take.actions)
        for view in maker.setup.cameras.values():
            assert maker.draw(take.poses[0], camera=view).std() > generate.MIN_CONTRAST
    finally:
        maker.close()


def test_the_way_is_looked_for_with_the_weight_and_friction_that_are_recorded(monkeypatch):
    hands = []

    class Seen(pickplace.Hand):
        def find(self, longest_s):
            hands.append(self)
            raise pickplace.NoWay("enough")

    monkeypatch.setattr(pickplace, "Hand", Seen)
    maker = own(CROWDED, variation="all", gripper_turn=90, joint_margin_deg=5.0)
    with pytest.raises(generate.Rejected, match="enough") as refused:
        maker.take(5)
    assert refused.value.gate == "plan"
    [hand] = hands
    for name in ("body_mass", "body_inertia", "geom_friction", "body_quat"):
        assert np.array_equal(getattr(hand.model, name), getattr(maker.model, name)), name
    assert hand._limits == maker.limits
    assert hand.data.qpos == pytest.approx(maker.data.qpos, abs=1e-6)


def test_slower_keeps_the_path():
    goals = [np.full(6, float(n)) for n in range(10)]
    found = generate.slower(goals, 1.5)
    assert len(found) == 15
    assert np.array_equal(found[0], goals[0]) and np.array_equal(found[-1], goals[-1])
    assert np.all(np.diff([goal[0] for goal in found]) > 0)
    assert all(np.ptp(goal) < 1e-9 for goal in found)
    assert np.array_equal(generate.slower(goals, 1.0), goals)


def test_a_way_that_loses_the_object_is_not_kept(monkeypatch):
    find = pickplace.Hand.find

    def open_handed(self, longest_s):
        goals = find(self, longest_s)
        for goal in goals:
            goal[5] = 60.0
        return goals

    monkeypatch.setattr(pickplace.Hand, "find", open_handed)
    with pytest.raises(generate.Rejected, match="cube") as refused:
        own().take(5)
    assert refused.value.gate == "task"


def test_an_episode_that_pushes_something_else_away_is_not_kept(monkeypatch):
    maker = own(CROWDED)
    begin = maker.prepare

    def rolling(seed):
        begin(seed)
        ball = maker.model.joint(scenebuild.item("ball"))
        maker.data.qvel[ball.dofadr[0]] = 0.4

    monkeypatch.setattr(maker, "prepare", rolling)
    with pytest.raises(generate.Rejected, match="ball") as refused:
        maker.take(5)
    assert refused.value.gate == "task"


def _replay_steps(
    actions: np.ndarray, ramp_to: dict[str, float] | None = None, ramp_ticks: int = 180
):
    from armlab.hw.base import JOINTS

    rows = np.repeat(actions, 2, axis=0)
    goals = [dict(zip(JOINTS, row.tolist(), strict=True)) for row in rows]
    if ramp_to is not None:
        end = np.array([ramp_to[j] for j in JOINTS], dtype=float)
        ramp = np.linspace(rows[-1], end, ramp_ticks)[1:]
        goals.extend(dict(zip(JOINTS, row.tolist(), strict=True)) for row in ramp)
    it = iter(goals)
    return lambda: next(it, None)


def test_a_way_where_the_arm_touches_itself_is_not_kept(taken, monkeypatch):
    _, base = taken
    maker = own(CROWDED, variation="all")
    # Smoothly fold the arm into itself after the cube is safely in the tray.
    curled = {
        "shoulder_pan": 0.0,
        "shoulder_lift": -100.0,
        "elbow_flex": 100.0,
        "wrist_flex": 100.0,
        "wrist_roll": 0.0,
        "gripper": 0.0,
    }
    monkeypatch.setattr(maker, "_planned", lambda _f: _replay_steps(base.actions, curled, 180))
    with pytest.raises(generate.Rejected, match="itself") as refused:
        maker.take(5)
    assert refused.value.gate == "task"


def test_a_way_that_touches_a_fixed_object_is_not_kept(taken, monkeypatch):
    _, base = taken
    maker = own(CROWDED, variation="all")
    # After the cube is safely in the tray, smoothly move the arm into the fixed block (0.34, 0.04).
    toward_block = {
        "shoulder_pan": -15.0,
        "shoulder_lift": 40.0,
        "elbow_flex": -40.0,
        "wrist_flex": 70.0,
        "wrist_roll": 0.0,
        "gripper": 0.0,
    }
    monkeypatch.setattr(
        maker, "_planned", lambda _f: _replay_steps(base.actions, toward_block, 180)
    )
    with pytest.raises(generate.Rejected, match="block|fixed") as refused:
        maker.take(5)
    assert refused.value.gate == "task"


def test_a_way_that_moves_another_object_mid_episode_is_not_kept(taken, monkeypatch):
    _, base = taken
    maker = own(CROWDED, variation="all")
    ball_qpos = int(maker.model.joint(scenebuild.item("ball")).qposadr[0])
    send = maker._send
    ticks = [0]
    saved_ball = []

    def nudge_and_return(goal, here):
        ticks[0] += 1
        if ticks[0] == 20:
            saved_ball.append(maker.data.qpos[ball_qpos : ball_qpos + 3].copy())
            maker.data.qpos[ball_qpos] += pickplace.OTHERS_M + 0.01
        elif ticks[0] == 25 and saved_ball:
            maker.data.qpos[ball_qpos : ball_qpos + 3] = saved_ball[0]
        return send(goal, here)

    monkeypatch.setattr(maker, "_planned", lambda _f: _replay_steps(base.actions))
    monkeypatch.setattr(maker, "_send", nudge_and_return)
    with pytest.raises(generate.Rejected, match="ball") as refused:
        maker.take(5)
    assert refused.value.gate == "task"


def test_a_way_that_drags_the_object_without_lifting_is_not_kept(taken, monkeypatch):
    _, base = taken
    maker = own(CROWDED, variation="all")
    tray = CROWDED.containers[0]
    send = maker._send
    ticks = [0]

    def slide_low(goal, here):
        ticks[0] += 1
        # Keep the cube on the table surface and slide it directly into the tray without lifting.
        if ticks[0] == 10:
            maker.data.qpos[maker.target_qpos : maker.target_qpos + 3] = [
                tray.at[0],
                tray.at[1],
                0.022,
            ]
            maker.data.qvel[maker.target_qvel : maker.target_qvel + 6] = 0.0
        # Clamp cube z below LIFTED_M above start throughout the replay.
        if maker.data.qpos[maker.target_qpos + 2] > 0.03:
            maker.data.qpos[maker.target_qpos + 2] = 0.022
        return send(goal, here)

    monkeypatch.setattr(maker, "_planned", lambda _f: _replay_steps(base.actions[:60]))
    monkeypatch.setattr(maker, "_send", slide_low)
    with pytest.raises(generate.Rejected, match="lift") as refused:
        maker.take(5)
    assert refused.value.gate == "task"


def test_the_caller_can_stop_while_a_way_is_looked_for():
    """The longest wait between two calls is what a cancelled job or a connected arm waits for."""
    calls = []

    def note():
        calls.append(time.monotonic())

    hard = {**EXAMPLE["objects"][0], "size": [0.06, 0.06, 0.02]}
    maker = own(made(objects=[hard]), between=note)
    begun = time.monotonic()
    with contextlib.suppress(generate.Rejected):
        maker.take(5)
    waits = np.diff([begun, *calls, time.monotonic()])
    assert waits.max() < 1.0


# ---------------------------------------------------------------- only a part of the start area


def test_an_area_holds_every_place():
    area = generate.Area((0.21, 0.26), (-0.12, -0.05))
    maker = own(area=area)
    for seed in range(20):
        maker.prepare(seed)
        x, y, _ = scenebuild.places(CUBE_TRAY, maker.place)["cube"]
        assert 0.21 <= x <= 0.26 and -0.12 <= y <= -0.05


@pytest.mark.parametrize(
    "area",
    [((0.9, 1.0), (0.0, 0.01)), ((0.2, 0.3), (0.0, 0.01)), ((0.2, 0.18), (0.0, 0.01))],
    ids=["elsewhere", "too far", "the wrong way round"],
)
def test_an_area_outside_the_start_area_is_refused(area):
    with pytest.raises(ValueError, match="start area"):
        own(area=generate.Area(*area))


def test_an_area_works_where_one_side_is_a_single_number():
    line = {**EXAMPLE["objects"][0], "start": {"x": 0.22, "y": [-0.12, 0.0], "turn": 0}}
    maker = own(made(objects=[line]), area=generate.Area((0.22, 0.22), (-0.12, -0.08)))
    maker.prepare(1)
    assert scenebuild.places(maker.file, maker.place)["cube"][1] <= -0.08


@pytest.mark.parametrize(
    "area",
    [
        ((0.22, 0.22), (-0.12, 0.02)),  # single point on moving x
        ((0.16, 0.26), (-0.05, -0.05)),  # single point on moving y
        ((0.16, 0.17), (-0.12, -0.106)),  # 10% * 10% = 1% < 2%
    ],
    ids=["point x", "point y", "under 2 percent"],
)
def test_a_too_small_area_is_refused(area):
    with pytest.raises(ValueError, match="2%"):
        own(area=generate.Area(*area))


def test_an_area_of_exactly_two_percent_is_accepted_and_finds_a_place():
    # CUBE_TRAY start is x=[0.16, 0.26] (span 0.10), y=[-0.12, 0.02] (span 0.14).
    # 20% of x * 10% of y = exact 2%.
    area = generate.Area((0.16, 0.18), (-0.12, -0.106))
    maker = own(area=area)
    maker.prepare(1)
    x, y, _ = scenebuild.places(CUBE_TRAY, maker.place)["cube"]
    assert 0.16 <= x <= 0.18 and -0.12 <= y <= -0.106


def test_prepare_stops_immediately_when_between_raises():
    class StopNow(Exception):
        pass

    calls = 0

    def stop_soon():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StopNow()

    # Narrow 2% area guarantees multiple search loop iterations before a matching place is found.
    maker = own(area=generate.Area((0.16, 0.18), (-0.12, -0.106)), between=stop_soon)
    with pytest.raises(StopNow):
        maker.prepare(1)
    assert calls == 2


def test_a_built_in_scene_has_no_area():
    with pytest.raises(ValueError, match="area"):
        generate.Generator(
            scene="cube", variation="place", area=generate.Area((0.2, 0.21), (0.0, 0.01))
        )


# ---------------------------------------------------------------- the seeds of exams


def test_no_episode_is_made_with_the_seed_of_an_exam():
    for maker in (own(), generate.Generator(scene="cube", variation="place", size=SMALL)):
        maker.prepare(scene.EXAM_FROM - 1)
        with pytest.raises(ValueError, match="exam"):
            maker.prepare(scene.EXAM_FROM)


def test_a_place_that_is_drawn_again_is_never_one_of_an_exam(monkeypatch):
    """1004: the arm covers its place. The first number that is drawn then would be an exam's."""
    maker = generate.Generator(scene="pencil", variation="place", gripper_turn=270, size=SMALL)
    drawn = []

    class High(random.Random):
        def randint(self, low, high):
            drawn.append(scene.EXAM_FROM + 5 if len(drawn) < 2 else 7)
            return drawn[-1]

    monkeypatch.setattr(generate.random, "Random", High)
    maker.prepare(1004)
    assert drawn == [scene.EXAM_FROM + 5, scene.EXAM_FROM + 5, 7] and maker.place == 7


def test_a_random_seed_and_the_ones_tried_after_it_are_below_the_exams():
    class Highest(random.Random):
        def randint(self, low, high):
            return high

    assert scene.any_seed(Highest()) + scene.MAX_RESET_ATTEMPTS - 1 < scene.EXAM_FROM
    assert 0 <= scene.any_seed(random.Random(1)) < scene.EXAM_FROM < scene.MAX_SEED

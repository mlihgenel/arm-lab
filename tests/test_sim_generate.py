"""Making simulated episodes without a person: one attempt, its gates and what varies."""

from __future__ import annotations

import contextlib

import numpy as np
import pytest

pytest.importorskip("mujoco")

from armlab.hw.base import JOINTS  # noqa: E402
from armlab.sim import generate, scene  # noqa: E402

SEED = 1000
SMALL = (64, 48)


def make(**changes) -> generate.Generator:
    options = {"scene": "pencil", "gripper_turn": 270, "variation": "place", "size": SMALL}
    return generate.Generator(**{**options, **changes})


@pytest.fixture(scope="module")
def taken():
    maker = make()
    try:
        yield maker, maker.take(SEED)
    finally:
        maker.close()


# ---------------------------------------------------------------- one episode


def test_an_episode_looks_like_a_recorded_one(taken):
    maker, take = taken
    frames = len(take.actions)
    assert take.states.shape == take.actions.shape == (frames, len(JOINTS))
    assert take.states.dtype == take.actions.dtype == np.float32
    assert 8 * generate.RECORD_HZ < frames < 22 * generate.RECORD_HZ
    speed = np.abs(np.diff(take.actions, axis=0)).max() * generate.RECORD_HZ
    assert speed <= 140
    # it begins where the real recordings do, and the arm ends still
    start = [generate.START[j] for j in JOINTS]
    assert np.abs(take.states[0] - start).max() < 9
    assert np.abs(take.states[-1] - take.states[-4]).max() < 0.5


def test_the_action_is_the_goal_that_was_sent():
    """Clipped to the joint limits and to a step from where the arm is, like the recorder's."""
    take = make(max_relative_target=8.0).take(SEED)
    assert np.abs(take.actions - take.states).max() == pytest.approx(8.0, abs=1e-3)
    low, high = take.actions.min(axis=0), take.actions.max(axis=0)
    for i, joint in enumerate(JOINTS):
        lo, hi = make().limits[joint]
        assert lo - 1e-3 <= low[i] and high[i] <= hi + 1e-3


def test_the_same_seed_gives_the_same_joints_whatever_came_before(taken):
    _, take = taken
    other = make()
    other.take(SEED + 7)
    again = other.take(SEED)
    assert np.array_equal(again.actions, take.actions)
    assert np.array_equal(again.states, take.states)
    assert again.values == take.values


def test_the_place_is_the_one_a_replay_puts_the_target_in(taken):
    maker, take = taken
    x, y, _ = scene.sample_pose(take.place, scene="pencil")
    first = take.poses[0][maker.target_qpos : maker.target_qpos + 2]
    assert first == pytest.approx((x, y), abs=0.002)


def test_two_seeds_never_share_a_place():
    """The scene's own search goes on to the next seed, which the next attempt would use too."""
    maker = make()
    places = []
    for seed in range(1000, 1040):
        maker.prepare(seed)
        places.append(maker.place)
    assert len(set(places)) == len(places)


# ---------------------------------------------------------------- what varies


def test_each_level_adds_to_the_one_before():
    place, look, everything = (generate.vary(5, level, "pencil") for level in generate.VARIATIONS)
    assert set(place) < set(look) < set(everything)
    assert all(everything[key] == value for key, value in look.items())
    assert {"friction", "mass"} == set(everything) - set(look)
    assert generate.vary(6, "all", "pencil") != everything
    with pytest.raises(ValueError, match="variation"):
        generate.vary(5, "some", "pencil")


def test_the_ranges_hold():
    for seed in range(300):
        v = generate.vary(seed, "all", "pencil")
        assert max(map(abs, v["camera_mm"])) <= 5 and max(map(abs, v["camera_deg"])) <= 2
        assert 0.8 <= v["friction"] <= 1.2 and 0.8 <= v["mass"] <= 1.2
        assert max(v["object"]) <= 0.16  # the pencil stays black
        assert min(v["stretch"].values()) >= 1


def test_the_model_is_as_before_for_the_next_episode():
    maker = make(variation="all")
    before = maker.model.geom_friction.copy(), maker.model.cam_pos.copy()
    maker.prepare(3)
    assert not np.array_equal(maker.model.geom_friction, before[0])
    maker.variation = "place"
    maker.prepare(3)
    assert np.array_equal(maker.model.geom_friction, before[0])
    assert np.array_equal(maker.model.cam_pos, before[1])


# ---------------------------------------------------------------- gates


def refused(call) -> str:
    with pytest.raises(generate.Rejected) as found:
        call()
    return found.value.gate


def test_a_gripper_that_never_closes_is_not_a_success(monkeypatch):
    plan = generate.expert.plan_episode

    def open_handed(*args, **options):
        episode, _ = plan(*args, **options)
        step = episode.step
        episode.step = lambda: (goal := step()) and {**goal, "gripper": 60.0}
        return episode, None

    monkeypatch.setattr(generate.expert, "plan_episode", open_handed)
    assert refused(lambda: make().take(SEED)) == "task"


def test_a_place_the_arm_cannot_reach_is_refused_before_anything_moves(monkeypatch):
    monkeypatch.setattr(generate.expert, "plan_episode", lambda *a, **k: (None, "ik_error(70mm)"))
    assert refused(lambda: make().take(SEED)) == "plan"


def test_an_arm_or_gripper_that_never_moved_is_refused():
    moving = np.linspace(0, 40, 60)[:, None] * np.ones(len(JOINTS))
    still = np.zeros_like(moving)
    no_gripper = moving.copy()
    no_gripper[:, JOINTS.index("gripper")] = 5.0
    generate.check_motion(moving, moving)
    assert refused(lambda: generate.check_motion(still, still)) == "motion"
    assert refused(lambda: generate.check_motion(no_gripper, no_gripper)) == "motion"
    assert refused(lambda: generate.check_motion(moving, still)) == "motion"
    assert refused(lambda: generate.check_motion(moving * 8, moving * 8)) == "motion"  # too fast


def test_a_pencil_inside_the_gripper_or_shot_away_is_refused():
    maker = make()
    maker.prepare(SEED)
    maker.check_physics()
    gripper = maker.data.body("gripper")
    inside = gripper.xpos + gripper.xmat.reshape(3, 3) @ [0.0, 0.0, -0.06]
    good = maker.data.qpos.copy()
    maker.data.qpos[maker.target_qpos : maker.target_qpos + 3] = inside
    generate.mujoco.mj_forward(maker.model, maker.data)
    assert refused(maker.check_physics) == "physics"
    maker.data.qpos[:] = good
    maker.data.qvel[maker.target_qvel] = 5.0
    generate.mujoco.mj_forward(maker.model, maker.data)
    assert refused(maker.check_physics) == "physics"


def test_black_and_frozen_pictures_are_refused():
    rng = np.random.default_rng(1)
    picture = rng.integers(0, 255, (48, 64, 3), dtype=np.uint8)
    here, there = np.zeros(6), np.full(6, 3.0)
    check = generate.PictureCheck()
    check.add(picture, here)
    check.add(picture, here)  # the arm rests: the picture may stay
    assert refused(lambda: check.add(picture, there)) == "picture"
    assert refused(lambda: generate.PictureCheck().add(np.zeros_like(picture), here)) == "picture"
    assert (
        refused(lambda: generate.PictureCheck().add(np.full_like(picture, 90), here)) == "picture"
    )


def test_a_jaw_that_closes_behind_the_object_is_no_frozen_picture():
    picture = np.random.default_rng(1).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    check, open_, closed = generate.PictureCheck(), np.zeros(6), np.array([0, 0, 0, 0, 0, 60.0])
    check.add(picture, open_)
    check.add(picture, closed)
    turned = closed + [0, 0, 0, 0, 0.6, 0]
    assert refused(lambda: check.add(picture, turned)) == "picture"


def test_the_target_must_be_in_the_first_picture(taken):
    _, take = taken
    # In a picture of 64x48 the first bit of the closing jaw changes no pixel, while the pencil
    # lies still. This is the size from which every such move is seen, with room to spare.
    with contextlib.closing(make(size=(160, 120))) as maker:
        assert sum(1 for _ in maker.pictures(take)) == len(take.actions)
        hidden = generate.replace(take, poses=take.poses.copy())
        hidden.poses[:, maker.target_qpos] = -2.0
        assert refused(lambda: next(iter(maker.pictures(hidden)))) == "picture"


def test_the_same_motion_is_kept_once(taken):
    maker, take = taken
    maker.keep(take)
    assert refused(lambda: maker.take(SEED)) == "copy"


# ---------------------------------------------------------------- pictures


def test_the_pencil_is_in_nearly_every_first_picture():
    """As in the recordings: it does not lie so far to the side that the camera misses it."""
    with contextlib.closing(make()) as maker:
        hidden = 0
        for seed in range(1000, 1040):
            maker.prepare(seed)
            hidden += maker._target_share(maker.data.qpos) < generate.MIN_TARGET_SHARE
        assert hidden <= 3


def test_the_look_changes_the_picture_and_not_the_motion(taken):
    _, take = taken
    with contextlib.closing(make()) as base, contextlib.closing(make(variation="look")) as maker:
        dressed = maker.take(SEED)
        assert np.array_equal(dressed.actions, take.actions)
        plain = next(iter(base.pictures(take)))
        other = next(iter(maker.pictures(dressed)))
    assert plain.shape == other.shape == (48, 64, 3) and plain.dtype == np.uint8
    assert np.abs(plain.astype(int) - other.astype(int)).mean() > 3


def test_the_background_colour_is_drawn():
    with contextlib.closing(make(variation="look", size=(64, 48))) as maker:
        pictures = []
        for colour in ([1.0, 0.0, 0.0], [0.0, 0.0, 1.0]):
            values = {**generate.vary(SEED, "look", "pencil"), "background": colour}
            maker.dress(values)
            pictures.append(maker.draw(maker.data.qpos, camera="side"))
    red, blue = pictures[0][0, 0], pictures[1][0, 0]
    assert red[0] > red[2] and blue[2] > blue[0]


def test_the_cube_scene_works_too():
    take = generate.Generator(scene="cube", variation="place", size=SMALL).take(1002)
    assert len(take.actions) > 200


def test_the_caller_can_stop_or_pause_in_the_middle():
    calls = []

    def stop():
        calls.append(1)
        if len(calls) > 50:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        make(between=stop).take(SEED)

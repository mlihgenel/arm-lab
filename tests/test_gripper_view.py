"""Where the gripper camera sees the object as an episode begins, and who is told."""

from __future__ import annotations

import copy
import itertools

import pytest

from armlab.sim import gripperview, scenebuild, scenefile
from armlab.sim.scenestore import SceneStore

PLATE = {
    "version": 1,
    "title": "Plate in the bin",
    "objects": [
        {
            "id": "plate",
            "shape": "triangle",
            "size": [0.05, 0.045, 0.015],
            "start": {"x": [0.18, 0.26], "y": [-0.12, 0.0], "turn": [-180, 180]},
        }
    ],
    "containers": [
        {"id": "bin", "shape": "bin", "inner": [0.1, 0.1], "height": 0.045, "at": [0.21, 0.14]}
    ],
    "task": {"put": "plate", "in": "bin", "text": "Put the plate in the bin"},
}
PART = {"turn": 270, "share": 0.72, "x": [0.181, 0.22], "y": [-0.119, 0.0]}
VIEW = {"object": "plate", "turns": [{"turn": 0, "share": 1.0, "x": None, "y": None}, PART]}


def grid(seen, n=10):
    return [(x / n, y / n, seen(x / n, y / n)) for x, y in itertools.product(range(n), repeat=2)]


# ---------------------------------------------------------------- the part that is always seen


def test_the_far_side_is_cut_off():
    assert gripperview.always_seen(grid(lambda x, y: x < 0.65)) == ((0.0, 0.6), (0.0, 0.9))


def test_a_corner_costs_as_little_as_possible():
    # Without the corner: 10 x 7 places are left on one side of it, and only 6 x 10 on the other.
    hidden = grid(lambda x, y: not (x > 0.55 and y > 0.65))
    assert gripperview.always_seen(hidden) == ((0.0, 0.9), (0.0, 0.6))


def test_no_place_in_the_part_is_hidden():
    points = grid(lambda x, y: (round(10 * x) * 7 + round(10 * y) * 3) % 31 != 5)
    (x0, x1), (y0, y1) = gripperview.always_seen(points)
    assert all(seen for x, y, seen in points if x0 <= x <= x1 and y0 <= y <= y1)


@pytest.mark.parametrize("seen", [lambda x, y: False, lambda x, y: x == 0.4])
def test_a_part_that_is_too_small_is_not_named(seen):
    assert gripperview.always_seen(grid(seen)) is None


def test_an_object_that_always_begins_in_one_line():
    points = [(0.2, y / 10, y < 7) for y in range(10)]
    assert gripperview.always_seen(points) == ((0.2, 0.2), (0.0, 0.6))


# ---------------------------------------------------------------- what is said about it


def test_it_is_said_for_the_gripper_as_it_is_turned():
    check = {"ok": True, "problems": [], "view": VIEW}
    assert gripperview.shown(check, 0) == {"ok": True, "problems": []}
    (problem,) = gripperview.shown(check, 270)["problems"]
    assert problem["code"] == "unseen" and problem["object"] == "plate"
    assert problem["blocking"] is False
    for part in ("28 %", "270°", "x 18.1 to 22 cm", "y -11.9 to 0 cm"):
        assert part in problem["message"], problem["message"]


def test_other_problems_stay_and_nothing_is_changed():
    far = {"code": "reach", "object": "plate", "message": "Far.", "blocking": True}
    check = {"ok": False, "problems": [far], "view": VIEW}
    before = copy.deepcopy(check)
    assert [p["code"] for p in gripperview.shown(check, 270)["problems"]] == ["reach", "unseen"]
    assert check == before


def test_an_object_that_is_never_seen():
    none = {"turn": 90, "share": 0.0, "x": None, "y": None}
    check = {"ok": True, "problems": [], "view": {"object": "plate", "turns": [none]}}
    (problem,) = gripperview.shown(check, 90)["problems"]
    assert "anywhere" in problem["message"] and "None" not in problem["message"]


def test_a_little_is_not_worth_a_word():
    row = {"turn": 0, "share": gripperview.ENOUGH, "x": [0.1, 0.2], "y": [0.0, 0.1]}
    check = {"ok": True, "problems": [], "view": {"object": "plate", "turns": [row]}}
    assert gripperview.shown(check, 0)["problems"] == []
    row["share"] = gripperview.ENOUGH - 0.01
    assert len(gripperview.shown(check, 0)["problems"]) == 1


@pytest.mark.parametrize(
    "view",
    [None, 3, {}, {"object": "plate"}, {"object": "plate", "turns": [{"turn": 270}]},
     {"object": "plate", "turns": [{"turn": 270, "share": "x"}]},
     {"object": 4, "turns": 5}],
)  # fmt: skip
def test_what_is_damaged_or_not_known_is_not_told(view):
    check = {"ok": True, "problems": [], "view": view}
    assert gripperview.shown(check, 270) == {"ok": True, "problems": []}
    assert gripperview.shown({"ok": True, "problems": []}, 270)["problems"] == []


def test_a_part_that_is_damaged_is_not_named():
    row = {"turn": 270, "share": 0.5, "x": [1], "y": "ab"}
    check = {"ok": True, "problems": [], "view": {"object": "plate", "turns": [row]}}
    (problem,) = gripperview.shown(check, 270)["problems"]
    assert "50 %" in problem["message"] and " cm" not in problem["message"]


# ---------------------------------------------------------------- the check


@pytest.fixture(scope="module")
def report():
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    return scenecheck.check(scenefile.validate(copy.deepcopy(PLATE)))


def test_the_check_looks_with_the_gripper_camera_in_each_turn(report):
    from armlab.sim.scene import GRIPPER_TURNS

    view = report["view"]
    assert view["object"] == "plate"
    rows = {row["turn"]: row for row in view["turns"]}
    assert set(rows) == set(GRIPPER_TURNS)
    assert min(rows[0]["share"], rows[90]["share"]) >= gripperview.ENOUGH
    assert 0.6 < rows[270]["share"] < 0.9
    assert rows[270]["x"][1] < 0.245 and rows[270]["x"][0] < 0.19, "the far side is not seen"
    assert report["ok"] and "unseen" not in {p["code"] for p in report["problems"]}


@pytest.mark.parametrize("turn", [0, 270])
def test_it_agrees_with_what_an_exam_sees(report, turn):
    """The same places in the exam: an object that the check calls seen is in its first picture."""
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    file = scenefile.validate(copy.deepcopy(PLATE))
    room = scenecheck.Room(file)
    places = [scenebuild.places(file, seed) for seed in range(2_000_000_000, 2_000_000_020)]
    found = room.sees(places, turn)
    assert found == _in_the_exam(file, turn, places)
    assert (turn == 0) is all(found)


def _in_the_exam(file, turn, places):
    """With the drawing of the episodes, which has a camera and an arm of its own."""
    import contextlib

    import mujoco

    from armlab.sim import generate

    maker = generate.Generator(scene="own", variation="place", file=file, gripper_turn=turn)
    seen = []
    with contextlib.closing(maker):
        m, d = maker.model, maker.data
        start, _ = generate.clip(generate.START, maker.limits)
        for one in places:
            mujoco.mj_resetData(m, d)
            d.qpos[maker._qpos] = maker._to_radians(start)
            generate._scene.rise_from_table(m, d, maker._is_arm, generate.SETTLE_S)
            at = maker.target_qpos
            d.qpos[at : at + 7] = scenebuild.pose(file.objects[0], *one["plate"])
            seen.append(maker._target_share(d.qpos.copy()) >= generate.MIN_TARGET_SHARE)
    return seen


def test_the_gripper_is_turned_back_after_the_look():
    pytest.importorskip("mujoco")
    from armlab.sim import scenecheck

    file = scenefile.validate(copy.deepcopy(PLATE))
    room = scenecheck.Room(file)
    before = room.model.body("gripper").quat.copy()
    room.sees([scenebuild.places(file, 1)], 270)
    assert (room.model.body("gripper").quat == before).all()


# ---------------------------------------------------------------- what is kept


def test_the_view_is_kept_with_the_check(tmp_path):
    store = SceneStore(tmp_path)
    revision = store.save("desk", scenefile.validate(copy.deepcopy(PLATE)), None)
    store.keep_check(revision, {"ok": True, "problems": [], "view": VIEW, "picture": "x" * 99})
    assert store.kept_check(revision) == {"ok": True, "problems": [], "view": VIEW}
    store.keep_check(revision, {"ok": True, "problems": []})  # no pictures on that computer
    assert store.kept_check(revision) == {"ok": True, "problems": [], "view": None}

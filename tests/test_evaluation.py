"""Evaluation rounds: the fixed plan, the kept results, and what may be said about them."""

from __future__ import annotations

import json
import random
from collections import Counter

import pytest

from armlab import evaluation as ev
from armlab.sim.scene import EXAM_FROM

A, B = "aaaaaaaaaaaa", "bbbbbbbbbbbb"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))


def spec(**changes):
    return ev.RoundSpec(
        **{
            "title": "A or B",
            "target": "real",
            "seconds": 25,
            "look_every_s": 2.8,
            "blind": False,
            "models": [A, B],
            "names": {A: "pencil · 100 steps", B: "pencil · 200 steps"},
            "places": [1, 2, 3],
            **changes,
        }
    )


def result(item, worked: bool | None = True, **changes):
    values = {"attempt": f"{item.n:012x}", "worked": worked, "seconds": 10.0, "end": "time"}
    return ev.TryResult(**{**values, **changes})


def play(round_, outcomes):
    """``outcomes[model]``: the places where it worked."""
    for item in round_.plan:
        round_ = ev.note(round_.id, item.n, result(item, item.place in outcomes[item.model]))
    return round_


# ------------------------------------------------------------------ numbers


def test_wilson():
    low, high = ev.wilson(14, 20)
    assert (low, high) == (pytest.approx(0.481, abs=1e-3), pytest.approx(0.855, abs=1e-3))
    assert ev.wilson(0, 0) == (0.0, 1.0)
    assert ev.wilson(0, 20)[0] == 0.0 and ev.wilson(20, 20)[1] == 1.0


@pytest.mark.parametrize(
    "better, worse, p", [(6, 0, 0.03125), (0, 6, 0.03125), (5, 0, 0.0625), (6, 1, 0.125), (3, 3, 1)]
)
def test_mcnemar_exact(better, worse, p):
    assert ev.mcnemar(better, worse) == pytest.approx(p)
    assert ev.mcnemar(0, 0) == 1.0


# ------------------------------------------------------------------ the plan


def test_every_model_gets_every_place_once():
    items = ev.plan([A, B, "c"], list(range(1, 21)), None, 7)
    assert [i.n for i in items] == list(range(60))
    assert Counter((i.model, i.place) for i in items) == {
        (m, p): 1 for m in (A, B, "c") for p in range(1, 21)
    }
    assert all(i.seed is None for i in items)


def test_the_order_is_mixed_and_repeatable():
    first = ev.plan([A, B], list(range(1, 21)), None, 7)
    assert first == ev.plan([A, B], list(range(1, 21)), None, 7)
    assert first != ev.plan([A, B], list(range(1, 21)), None, 8)
    assert [i.place for i in first[::2]] != list(range(1, 21))
    assert {i.model for i in first[::2]} == {A, B}, "neither model always goes first"


def test_a_round_that_ends_early_is_still_fair():
    """All models see a place before the next place comes."""
    items = ev.plan([A, B], list(range(1, 21)), None, 7)
    for first, second in zip(items[::2], items[1::2], strict=True):
        assert first.place == second.place and first.model != second.model


def test_every_model_sees_the_same_seed_at_a_place():
    items = ev.plan([A, B], [1, 2, 3], [70, 80, 90], 7)
    assert {(i.place, i.seed) for i in items} == {(1, 70), (2, 80), (3, 90)}


def test_a_round_of_a_person_never_uses_the_seed_of_an_exam(monkeypatch):
    class Highest(random.Random):
        def randint(self, low, high):
            return high

    monkeypatch.setattr(ev.random, "SystemRandom", Highest)
    scene = {"name": "cube", "scene_id": "x", "gripper_turn": 0}
    round_ = ev.create(spec(target="sim", scene=scene))
    assert max(item.seed for item in round_.plan) < EXAM_FROM


def test_the_number_of_a_hidden_model_does_not_tell_who_it_is():
    """``Model 1`` must not simply be the one that was chosen first."""
    orders = {tuple(ev.create(spec(blind=True)).models) for _ in range(40)}
    assert orders == {(A, B), (B, A)}
    assert {tuple(ev.create(spec()).models) for _ in range(20)} == {(A, B)}


@pytest.mark.parametrize(
    "wrong",
    [
        {"models": []},
        {"models": [A, A]},
        {"models": [f"{i:012x}" for i in range(5)]},
        {"places": []},
        {"places": [1, 1]},
        {"places": [0]},
        {"places": list(range(1, 102))},
        {"title": "  "},
        {"title": "x" * 81},
        {"seconds": 0},
        {"seconds": float("nan")},
        {"seconds": 301},
        {"look_every_s": 60},
        {"target": "moon"},
        {"target": "sim"},  # a simulated round belongs to one scene
        {"scene": {"name": "cube", "scene_id": "x", "gripper_turn": 0}},  # and only that one
    ],
)
def test_a_round_that_makes_no_sense_is_refused(wrong):
    with pytest.raises(ValueError):
        spec(**wrong)


# ------------------------------------------------------------------ the results


def test_a_round_is_kept_with_its_results():
    round_ = ev.create(spec())
    ev.note(round_.id, 0, result(round_.plan[0], False, why="grip", note=" slipped "))
    (row,) = ev.read(round_.id).tries
    assert (row.n, row.worked, row.why, row.note, row.end) == (0, False, "grip", "slipped", "time")
    raw = json.loads(ev.round_file(round_.id).read_text(encoding="utf-8"))
    assert raw["v"] == 1 and raw["plan"][0]["n"] == 0


def test_a_second_answer_replaces_the_first():
    round_ = ev.create(spec())
    item = round_.plan[0]
    for worked in (True, True, False):  # pressed twice, then corrected
        round_ = ev.note(round_.id, 0, result(item, worked))
    assert [t.worked for t in round_.tries] == [False]


def test_another_run_cannot_replace_a_counted_result():
    """A second tab, or a try that was run again to get a better result."""
    round_ = ev.create(spec())
    ev.note(round_.id, 0, result(round_.plan[0], False))
    with pytest.raises(ValueError, match="already has a result"):
        ev.note(round_.id, 0, result(round_.plan[0], True, attempt="f" * 12))


def test_a_try_that_does_not_count_is_kept_and_comes_again():
    round_ = ev.create(spec())
    round_ = ev.note(round_.id, 0, result(round_.plan[0], None, end="stop"))
    assert ev.next_item(round_) == round_.plan[0]
    round_ = ev.note(round_.id, 0, result(round_.plan[0], True, attempt="f" * 12))
    assert [t.worked for t in round_.tries] == [None, True]
    assert ev.next_item(round_) == round_.plan[1]
    assert ev.report(round_)["models"][round_.models.index(round_.plan[0].model)]["total"] == 1


def test_a_broken_model_process_is_no_failure_of_the_model():
    round_ = ev.create(spec())
    with pytest.raises(ValueError, match="does not count"):
        ev.note(round_.id, 0, result(round_.plan[0], False, end="problem"))
    assert ev.note(round_.id, 0, result(round_.plan[0], None, end="problem")).tries


def test_one_run_belongs_to_one_try():
    round_ = ev.create(spec())
    ev.note(round_.id, 0, result(round_.plan[0]))
    with pytest.raises(ValueError):
        ev.note(round_.id, 1, result(round_.plan[1], attempt=f"{0:012x}"))


@pytest.mark.parametrize("wrong", [{"why": "ghosts"}, {"note": "x" * 501}, {"attempt": "../x"}])
def test_a_wrong_result_is_refused(wrong):
    item = ev.create(spec()).plan[0]
    with pytest.raises(ValueError):
        result(item, False, **wrong)
    with pytest.raises(ValueError):
        result(item, True, why="grip")


def test_unknown_rounds_and_tries():
    round_ = ev.create(spec())
    for bad in ("0" * 12, "../../etc", ""):
        with pytest.raises(KeyError):
            ev.read(bad)
    with pytest.raises(ValueError):
        ev.note(round_.id, 99, result(round_.plan[0]))


def test_the_last_result_ends_the_round():
    round_ = ev.create(spec(models=[A], names={A: "a"}, places=[1, 2]))
    round_ = ev.note(round_.id, 0, result(round_.plan[0]))
    assert round_.closed_at is None
    round_ = ev.note(round_.id, 1, result(round_.plan[1]))
    assert round_.closed_at and ev.next_item(round_) is None
    # a slip of the finger can still be put right, but no try comes back
    assert ev.note(round_.id, 1, result(round_.plan[1], False)).tries[-1].worked is False
    with pytest.raises(ValueError, match="over"):
        ev.note(round_.id, 1, result(round_.plan[1], None))


def test_a_closed_round_takes_no_new_result():
    round_ = ev.create(spec())
    ev.note(round_.id, 0, result(round_.plan[0]))
    closed = ev.close(round_.id)
    assert closed.closed_at and ev.next_item(closed) is None
    assert ev.close(round_.id).closed_at == closed.closed_at
    with pytest.raises(ValueError, match="over"):
        ev.note(round_.id, 1, result(round_.plan[1]))


def test_a_broken_round_does_not_hide_the_others():
    good = ev.create(spec())
    folder = ev.round_file(good.id).parent
    (folder / "000000000000.json").write_text("{")
    (folder / "111111111111.json").write_text(
        ev.round_file(good.id).read_text(encoding="utf-8")  # a copy under another name
    )
    newer = json.loads(ev.round_file(good.id).read_text(encoding="utf-8"))
    newer.update(v=2, id="222222222222")
    (folder / "222222222222.json").write_text(json.dumps(newer))
    rounds, broken = ev.rounds()
    assert [r.id for r in rounds] == [good.id]
    assert broken == ["000000000000.json", "111111111111.json", "222222222222.json"]
    with pytest.raises(ValueError, match="cannot be read"):
        ev.read("000000000000")
    assert (folder / "000000000000.json").read_text() == "{"


def test_the_newest_round_comes_first(monkeypatch):
    times = iter(["2026-12-24T10:00:00", "2026-12-24T12:00:00", "2026-12-24T11:00:00"])
    monkeypatch.setattr(ev, "now", lambda: next(times))
    made = [ev.create(spec(title=t)) for t in ("one", "two", "three")]
    assert [r.id for r in ev.rounds()[0]] == [made[1].id, made[2].id, made[0].id]


# ------------------------------------------------------------------ the report


def test_the_report_of_one_model():
    round_ = ev.create(spec(models=[A], names={A: "a"}, places=[1, 2, 3, 4]))
    for item, worked, why, seconds in zip(
        round_.plan,
        (True, False, False, True),
        (None, "grip", "grip", None),
        (4, 30, 9, 5),
        strict=True,
    ):
        round_ = ev.note(round_.id, item.n, result(item, worked, why=why, seconds=seconds))
    report = ev.report(round_)
    (row,) = report["models"]
    assert (row["model"], row["worked"], row["total"]) == (A, 2, 4)
    assert (row["low"], row["high"]) == ev.wilson(2, 4)
    assert row["median_s"] == 7.0 and row["why"] == {"grip": 2}
    assert report["few"] and report["compare"] is None and report["left"] == 0


def test_two_models_are_compared_where_they_differ():
    round_ = play(ev.create(spec(places=list(range(1, 11)))), {A: {1, 2}, B: {2, 3, 4, 5, 6, 7, 8}})
    compare = ev.report(round_)["compare"]
    assert compare["better"] == [3, 4, 5, 6, 7, 8] and compare["worse"] == [1]
    assert compare["same"] == 3 and compare["p"] == pytest.approx(0.125)


def test_only_places_that_both_models_saw_are_compared():
    round_ = ev.create(spec())
    round_ = ev.note(round_.id, 0, result(round_.plan[0], True))
    assert ev.report(round_)["compare"] == {
        "better": [], "worse": [], "same": 0, "other_place": 0, "p": 1.0,
    }  # fmt: skip


def test_a_simulated_object_that_was_put_elsewhere_is_not_compared():
    """The arm was in the way of the drawn place, so the object went to the next free one."""
    scene = {"name": "cube", "scene_id": "x", "gripper_turn": 0}
    round_ = ev.create(spec(target="sim", scene=scene, places=[1]))
    seed = round_.plan[0].seed
    ev.note(round_.id, 0, result(round_.plan[0], True, seed=seed))
    round_ = ev.note(round_.id, 1, result(round_.plan[1], False, seed=seed + 1))
    compare = ev.report(round_)["compare"]
    assert compare["better"] == compare["worse"] == [] and compare["other_place"] == 1


def test_twenty_tries_are_no_longer_few():
    round_ = ev.create(spec(models=[A], names={A: "a"}, places=list(range(1, 21))))
    for item in round_.plan[:-1]:
        round_ = ev.note(round_.id, item.n, result(item))
    assert ev.report(round_)["few"]
    assert not ev.report(ev.note(round_.id, 19, result(round_.plan[19])))["few"]


def test_a_copied_round_gives_the_same_report(tmp_path, monkeypatch):
    round_ = play(ev.create(spec()), {A: {1}, B: {2, 3}})
    text = ev.round_file(round_.id).read_text(encoding="utf-8")
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "other"))
    path = ev.round_file(round_.id)
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    assert ev.report(ev.read(round_.id)) == ev.report(round_)

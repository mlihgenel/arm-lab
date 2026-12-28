"""Evaluation rounds: the fixed plan, the kept results, and what may be said about them."""

from __future__ import annotations

import json
import random
from collections import Counter

import pytest

from armlab import evaluation as ev
from armlab.sim.scene import EXAM_FROM, MAX_SEED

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


# ------------------------------------------------------------------ automatic exams


def exam_spec(**changes):
    scene = {"name": "cube", "scene_id": "scene-1", "gripper_turn": 0}
    defaults = {
        "target": "sim",
        "scene": scene,
        "by": "exam",
        "models": [A],
        "names": {A: "cube · 100 steps"},
        "places": [1, 2],
    }
    return spec(**{**defaults, **changes})


def test_a_round_written_by_an_older_version_is_read():
    round_id = "0123456789ab"
    old_payload = {
        "v": 1,
        "id": round_id,
        "title": "Before exams",
        "target": "real",
        "seconds": 25.0,
        "look_every_s": 2.8,
        "blind": False,
        "scene": None,
        "models": [A],
        "names": {A: "pencil · 100 steps"},
        "places": [1, 2],
        "created_at": "2026-12-20T10:00:00",
        "closed_at": "2026-12-20T10:05:00",
        "plan": [
            {"n": 0, "model": A, "place": 1, "seed": None},
            {"n": 1, "model": A, "place": 2, "seed": None},
        ],
        "tries": [
            {
                "n": 0,
                "at": "2026-12-20T10:01:00",
                "attempt": "111111111111",
                "worked": True,
                "why": None,
                "note": None,
                "seconds": 8.0,
                "end": "time",
                "seed": None,
                "auto": False,
            },
            {
                "n": 1,
                "at": "2026-12-20T10:02:00",
                "attempt": "222222222222",
                "worked": False,
                "why": "grip",
                "note": "slipped",
                "seconds": 12.0,
                "end": "time",
                "seed": None,
                "auto": False,
            },
        ],
    }
    path = ev.round_file(round_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(old_payload), encoding="utf-8")

    round_ = ev.read(round_id)
    assert round_.by == "person"
    assert round_.answer_ms is None and round_.job is None and round_.final is False
    assert all(t.start_at is None for t in round_.tries)
    low, high = ev.wilson(1, 2)
    assert ev.report(round_) == {
        "models": [
            {
                "model": A,
                "worked": 1,
                "total": 2,
                "low": low,
                "high": high,
                "median_s": 10.0,
                "why": {"grip": 1},
                "unseen": None,
            }
        ],
        "compare": None,
        "few": True,
        "left": 0,
    }


def test_an_exam_round_keeps_its_fields_and_seeds():
    round_ = ev.create(
        exam_spec(),
        seeds=[EXAM_FROM, EXAM_FROM + 1],
        answer_ms=100.0,
        job="abcdef012345",
        final=True,
    )
    loaded = ev.read(round_.id)
    assert loaded.by == "exam"
    assert loaded.answer_ms == 100.0
    assert loaded.job == "abcdef012345"
    assert loaded.final is True
    assert {item.seed for item in loaded.plan} == {EXAM_FROM, EXAM_FROM + 1}

    with pytest.raises(ValueError):
        spec(by="exam")  # not simulated
    with pytest.raises(ValueError):
        exam_spec(blind=True)  # blind rounds are for people only
    with pytest.raises(ValueError):
        ev.create(exam_spec(), seeds=[EXAM_FROM])  # wrong count
    with pytest.raises(ValueError, match="seed"):
        ev.create(exam_spec())  # exam rounds must be given their seeds explicitly


def test_only_the_exam_writes_into_its_round():
    exam_round = ev.create(exam_spec(), seeds=[EXAM_FROM, EXAM_FROM + 1], answer_ms=100.0)
    res = result(exam_round.plan[0], True, auto=True, start_at=(0.22, -0.05))

    with pytest.raises(ValueError, match="by itself"):
        ev.note(exam_round.id, 0, res)
    with pytest.raises(ValueError, match="by itself"):
        ev.close(exam_round.id)

    saved = ev.note(exam_round.id, 0, res, by="exam")
    assert len(saved.tries) == 1 and saved.tries[0].start_at == (0.22, -0.05)

    closed = ev.close(exam_round.id, by="exam")
    assert closed.closed_at is not None

    person_round = ev.create(spec())
    with pytest.raises(ValueError):
        ev.note(person_round.id, 0, result(person_round.plan[0]), by="exam")


def test_final_places_are_new_every_time():
    first = ev.exam_seeds(50, final=True, used=set())
    again = ev.exam_seeds(50, final=True, used=set(first))
    assert len(first) == len(set(first)) == 50
    assert len(again) == len(set(again)) == 50
    assert not set(first) & set(again)
    assert min(first) >= EXAM_FROM + 1_000_000 and max(first) <= MAX_SEED
    assert min(again) >= EXAM_FROM + 1_000_000 and max(again) <= MAX_SEED

    dev_a = ev.exam_seeds(20, final=False, used=set())
    dev_b = ev.exam_seeds(20, final=False, used=set(first))
    assert dev_a == dev_b == [EXAM_FROM + i for i in range(20)]


def test_places_are_counted_by_quarter_of_the_start_area():
    # Scene coordinates (arm at x=0, y=0; looking from behind the arm toward +x):
    # +x is away from the arm -> "back" (x >= mid_x), "front" (x < mid_x).
    # +y is to the arm's left -> "left" (y >= mid_y), "right" (y < mid_y).
    places = list(range(1, 21))
    round_ = ev.create(
        exam_spec(places=places),
        seeds=[EXAM_FROM + i for i in range(20)],
    )
    # 5 tries per quarter for x=(0.1, 0.3) [mid 0.2], y=(-0.2, 0.2) [mid 0.0]:
    # back left: 1/5, back right: 5/5, front left: 4/5, front right: 4/5.
    samples = [
        *((True, (0.25, 0.10)) for _ in range(1)),
        *((False, (0.25, 0.10)) for _ in range(4)),
        *((True, (0.25, -0.10)) for _ in range(5)),
        *((True, (0.15, 0.10)) for _ in range(4)),
        *((False, (0.15, 0.10)) for _ in range(1)),
        *((True, (0.15, -0.10)) for _ in range(4)),
        *((False, (0.15, -0.10)) for _ in range(1)),
    ]
    for item, (worked, start_at) in zip(round_.plan, samples, strict=True):
        round_ = ev.note(round_.id, item.n, result(item, worked, start_at=start_at), by="exam")

    assert ev.by_area(round_, x=(0.1, 0.3), y=(-0.2, 0.2)) == {
        "back left": {"worked": 1, "total": 5},
        "back right": {"worked": 5, "total": 5},
        "front left": {"worked": 4, "total": 5},
        "front right": {"worked": 4, "total": 5},
    }


def test_by_area_boundaries_missing_start_at_and_fixed_start():
    # Exact midpoint (mid_x=0.2, mid_y=0.0): >= goes to back/left, < goes to front/right.
    round_ = ev.create(
        exam_spec(places=[1, 2, 3, 4, 5]),
        seeds=[EXAM_FROM + i for i in range(5)],
    )
    entries = [
        (True, (0.2, 0.0)),  # exact (mid_x, mid_y) -> back left
        (False, (0.2, -0.01)),  # exact mid_x, y < mid_y -> back right
        (True, (0.19, 0.0)),  # x < mid_x, exact mid_y -> front left
        (False, (0.19, -0.01)),  # x < mid_x, y < mid_y -> front right
        (True, None),  # no start_at -> skipped
    ]
    # Also add an uncounted try (worked=None) with a start_at on try 0 before its counted result.
    round_ = ev.note(
        round_.id,
        0,
        result(round_.plan[0], None, attempt="f" * 12, start_at=(0.19, -0.01)),
        by="exam",
    )
    for item, (worked, start_at) in zip(round_.plan, entries, strict=True):
        round_ = ev.note(round_.id, item.n, result(item, worked, start_at=start_at), by="exam")

    assert ev.by_area(round_, x=(0.1, 0.3), y=(-0.2, 0.2)) == {
        "back left": {"worked": 1, "total": 1},
        "back right": {"worked": 0, "total": 1},
        "front left": {"worked": 1, "total": 1},
        "front right": {"worked": 0, "total": 1},
    }
    # Fixed start place (zero span on both axes): no area table.
    assert ev.by_area(round_, x=(0.2, 0.2), y=(0.0, 0.0)) == {}

    # Only x fixed -> split along y only (left / right), never front/back.
    assert ev.by_area(round_, x=(0.2, 0.2), y=(-0.2, 0.2)) == {
        "left": {"worked": 2, "total": 2},
        "right": {"worked": 0, "total": 2},
    }
    # Only y fixed -> split along x only (back / front), never left/right.
    assert ev.by_area(round_, x=(0.1, 0.3), y=(0.0, 0.0)) == {
        "back": {"worked": 1, "total": 2},
        "front": {"worked": 1, "total": 2},
    }


def test_orphaned_exam_round_is_closed_on_read_and_list(tmp_path):
    from armlab.jobs import Store

    store = Store()

    # 1. Job ended as lost -> both rounds() and read() close the open exam round.
    lost_job = store.new("sim_exam", None, {})
    lost_job.update(state="lost", message="ended unexpectedly")
    store.write(lost_job)
    r_lost = ev.create(exam_spec(), seeds=[EXAM_FROM, EXAM_FROM + 1], job=lost_job["id"])
    r_lost = ev.note(r_lost.id, 0, result(r_lost.plan[0], True, auto=True), by="exam")
    assert ev.read(r_lost.id).closed_at is not None
    assert len(ev.read(r_lost.id).tries) == 1 and ev.report(ev.read(r_lost.id))["left"] == 1

    # 2. Job record pruned/deleted -> rounds() closes the open exam round.
    r_pruned = ev.create(exam_spec(), seeds=[EXAM_FROM, EXAM_FROM + 1], job="deadbeef0001")
    found, broken = ev.rounds()
    assert broken == []
    by_id = {r.id: r for r in found}
    assert by_id[r_pruned.id].closed_at is not None

    # 3. Job record exists on disk but is unreadable -> must NOT close the exam round.
    corrupt_id = "deadbeef0002"
    store.folder.mkdir(parents=True, exist_ok=True)
    (store.folder / f"{corrupt_id}.json").write_text("{", encoding="utf-8")
    r_corrupt = ev.create(exam_spec(), seeds=[EXAM_FROM, EXAM_FROM + 1], job=corrupt_id)
    assert ev.read(r_corrupt.id).closed_at is None
    assert {r.id: r for r in ev.rounds()[0]}[r_corrupt.id].closed_at is None

    # 4. Active running job (pid=None placeholder or queued) -> must NOT close the exam round.
    live_job = store.new("sim_exam", None, {})
    r_live = ev.create(exam_spec(), seeds=[EXAM_FROM, EXAM_FROM + 1], job=live_job["id"])
    assert ev.read(r_live.id).closed_at is None
    assert {r.id: r for r in ev.rounds()[0]}[r_live.id].closed_at is None


def test_by_area_counts_per_model_and_live_start_bounds_is_gone():
    """Codex 2 & Küçük 3: by_area counts one model at a time; live start_bounds is removed."""
    assert not hasattr(ev, "start_bounds")
    round_ = ev.create(
        exam_spec(models=[A, B], names={A: "a", B: "b"}, places=[1, 2]),
        seeds=[EXAM_FROM, EXAM_FROM + 1],
        start_area=((0.1, 0.3), (-0.2, 0.2)),
        max_speed=60.0,
        joint_margin_deg=5.0,
        training_exam_seeds={A: 2, B: None},
    )
    for item in round_.plan:
        worked = item.model == A
        round_ = ev.note(round_.id, item.n, result(item, worked, start_at=(0.25, 0.10)), by="exam")
    loaded = ev.read(round_.id)
    assert loaded.start_area == ((0.1, 0.3), (-0.2, 0.2))
    assert loaded.max_speed == 60.0 and loaded.joint_margin_deg == 5.0
    assert loaded.training_exam_seeds == {A: 2, B: None}
    assert ev.by_area(loaded, (0.1, 0.3), (-0.2, 0.2), model=A)["back left"] == {
        "worked": 2,
        "total": 2,
    }
    assert ev.by_area(loaded, (0.1, 0.3), (-0.2, 0.2), model=B)["back left"] == {
        "worked": 0,
        "total": 2,
    }


def test_the_report_counts_the_tries_whose_first_picture_did_not_show_the_object():
    round_ = ev.create(spec(models=[A], names={A: "a"}, places=[1, 2, 3, 4]))
    assert ev.report(round_)["models"][0]["unseen"] is None
    for item, worked, seen in zip(
        round_.plan, (True, False, True, False), (True, False, False, None), strict=True
    ):
        round_ = ev.note(round_.id, item.n, result(item, worked, seen_at_start=seen))
    (row,) = ev.report(round_)["models"]
    assert row["unseen"] == {"worked": 1, "total": 2}  # one was not looked at


def test_nothing_is_said_about_first_pictures_of_older_rounds():
    round_ = play(ev.create(spec(models=[A], names={A: "a"}, places=[1, 2])), {A: {1}})
    assert ev.report(round_)["models"][0]["unseen"] is None

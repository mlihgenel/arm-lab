"""The record of an experiment: what may begin, what is counted, and who decides the result."""

from __future__ import annotations

import inspect
import json
import threading

import pytest

from armlab.assistant import experiments
from armlab.assistant.experiments import Experiments, Limits, Measure, NotNow, Scene

DESK = Scene(name="desk", scene_id="s1", gripper_turn=270)
OLD, NEW, THIRD = "111111111111", "222222222222", "333333333333"
DAY = 86_400


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def lab(tmp_path, clock):
    return Experiments(tmp_path / "experiments", clock)


def plan(lab, **changes):
    fields = {
        "goal": "Teach it to put the cube in the tray",
        "scene": DESK,
        "measure": Measure(places=20, wanted=16),
        "limits": Limits(),
        "by": "Panel assistant",
        **changes,
    }
    return lab.plan(**fields)


def going(lab, **changes):
    return lab.start(plan(lab, **changes).id).id


def begin(lab, one, kind="episodes", **fields):
    if kind == "episodes":
        fields = {"episodes": 40, **fields}
    return lab.begin(one, kind, now=fields.pop("now", DESK), **fields).n


def exam(lab, one, scores, kind="exam", **fields):
    n = begin(lab, one, kind)
    lab.began(one, n, job="j1")
    lab.finish(one, n, "done", result={"round": "r1", "scores": scores}, **fields)
    return lab.get(one)


# ------------------------------------------------------------------ from plan to end


def test_nothing_begins_before_a_person_starts_it(lab):
    made = plan(lab)
    assert made.state == "planned" and lab.get(made.id) == made
    with pytest.raises(NotNow):
        begin(lab, made.id)
    assert lab.get(made.id).steps == []
    assert lab.start(made.id).state == "working"
    with pytest.raises(NotNow):
        lab.start(made.id)


def test_a_plan_that_is_declined_is_over(lab):
    made = plan(lab)
    assert lab.stop(made.id).state == "ended"
    assert lab.get(made.id).end == "stopped"
    with pytest.raises(NotNow):
        lab.start(made.id)
    with pytest.raises(NotNow):
        lab.stop(made.id)


def test_a_newer_plan_takes_the_place_of_one_that_waits(lab):
    first, second = plan(lab), plan(lab, goal="Another")
    assert lab.get(first.id).end == "stopped" and lab.current().id == second.id


def test_one_experiment_at_a_time(lab):
    one = going(lab)
    with pytest.raises(NotNow, match="at a time"):
        plan(lab)
    lab.pause(one, "stopped")
    with pytest.raises(NotNow, match="at a time"):
        plan(lab)
    lab.stop(one)
    assert lab.current() is None
    assert plan(lab).state == "planned"


def test_the_state_says_what_it_waits_for(lab):
    one = going(lab)
    n = begin(lab, one)
    lab.began(one, n, job="j1")
    assert lab.get(one).state == "waiting_job"
    lab.finish(one, n, "done", made=40)
    assert lab.get(one).state == "working"
    n = begin(lab, one, "training", card="c1")
    assert lab.get(one).state == "waiting_person"
    lab.began(one, n, training="t1")
    assert lab.get(one).state == "waiting_job"
    lab.pause(one, "stopped")
    assert lab.get(one).state == "paused"
    lab.finish(one, n, "done")  # a paid training goes on: its end is noted all the same
    assert lab.get(one).steps[-1].state == "done" and lab.get(one).state == "paused"
    assert lab.go_on(one).state == "working"


def test_an_end_that_is_told_twice_counts_once(lab):
    one = going(lab)
    n = begin(lab, one)
    assert lab.finish(one, n, "failed", made=3) is True
    before = lab.get(one)
    assert lab.finish(one, n, "done", made=40) is False
    assert lab.get(one) == before
    with pytest.raises(KeyError):
        lab.finish(one, 99, "done")


def test_a_link_that_is_known_late_does_not_open_a_step_again(lab):
    one = going(lab)
    n = begin(lab, one)
    lab.finish(one, n, "failed", made=0)
    lab.began(one, n, job="j1")
    assert (lab.get(one).steps[0].state, lab.get(one).steps[0].job) == ("failed", "j1")
    assert lab.get(one).state == "working"


def test_what_is_not_there(lab):
    for name in ("0" * 12, "../../etc", ""):
        with pytest.raises(KeyError):
            lab.get(name)
        with pytest.raises(KeyError):
            lab.start(name)


# ------------------------------------------------------------------ limits


def test_episodes_are_put_aside_first_and_then_counted_as_made(lab):
    one = going(lab, limits=Limits(episodes=100))
    n = begin(lab, one, episodes=80)
    assert lab.get(one).left()["episodes"] == 20
    with pytest.raises(NotNow, match="20 more episodes"):
        begin(lab, one, episodes=21)
    lab.finish(one, n, "failed", made=30)
    assert lab.get(one).left()["episodes"] == 70
    n = begin(lab, one, episodes=70)
    lab.finish(one, n, "failed")  # nobody knows how many: the most stays
    assert lab.get(one).left()["episodes"] == 0
    with pytest.raises(NotNow, match="no more episodes"):
        begin(lab, one, episodes=1)


@pytest.mark.parametrize("count", [0, 101, None])
def test_how_many_episodes_one_step_may_make(lab, count):
    one = going(lab)
    with pytest.raises(ValueError):
        begin(lab, one, episodes=count)


def test_two_that_come_at_once_never_pass_the_limit(tmp_path, clock):
    """Each with a store of its own, as two agents of one computer have."""
    folder = tmp_path / "experiments"
    one = going(Experiments(folder, clock), limits=Limits(episodes=100))
    together, said = threading.Barrier(6), []

    def ask():
        mine = Experiments(folder, clock)
        together.wait()
        try:
            said.append(begin(mine, one, episodes=40))
        except NotNow:
            said.append(None)

    threads = [threading.Thread(target=ask) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(n for n in said if n is not None) == [1, 2]
    assert Experiments(folder, clock).get(one).left()["episodes"] == 20


def test_only_trainings_that_began_count_and_one_card_waits(lab):
    one = going(lab, limits=Limits(trainings=2))
    n = begin(lab, one, "training", card="c1")
    with pytest.raises(NotNow, match="waits for the person"):
        begin(lab, one, "training", card="c2")
    lab.finish(one, n, "declined")
    assert lab.get(one).left()["trainings"] == 2
    for state in ("failed", "done"):  # it cost money either way
        n = begin(lab, one, "training", card="c")
        lab.began(one, n, training="t")
        lab.finish(one, n, state)
    assert lab.get(one).left()["trainings"] == 0
    with pytest.raises(NotNow, match="no more trainings"):
        begin(lab, one, "training", card="c")


def test_the_model_is_paid_from_its_own_limit(lab):
    one = going(lab, limits=Limits(usd=1.0))
    assert lab.allow(one, "a", 0.7) is True
    assert lab.allow(one, "b", 0.4) is False
    lab.settle(one, "a", 0.2)
    assert lab.get(one).left()["usd"] == pytest.approx(0.8)
    lab.go_on(one)  # it was paused: a person looks at what it costs
    assert lab.allow(one, "b", 0.4) is True  # and no answer comes: the most stays
    assert lab.get(one).left()["usd"] == pytest.approx(0.4)
    lab.settle(one, "a", 5.0)  # twice
    assert lab.get(one).left()["usd"] == pytest.approx(0.4)
    for wrong in (-1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            lab.allow(one, "c", wrong)


def test_the_days_are_counted_from_the_start(lab, clock):
    made = plan(lab, limits=Limits(days=2))
    clock.now += 5 * DAY  # the plan waited: that costs nothing
    lab.start(made.id)
    clock.now += 2 * DAY - 1
    n = begin(lab, made.id)
    lab.finish(made.id, n, "done", made=1)
    clock.now += 2
    with pytest.raises(NotNow, match="time"):
        begin(lab, made.id)
    now = lab.get(made.id)
    assert (now.state, now.paused) == ("paused", "limit") and len(now.steps) == 1


@pytest.mark.parametrize(
    "more", [{"episodes": 501}, {"trainings": 4}, {"usd": 2.5}, {"days": 8}, {"episodes": -1}]
)
def test_an_app_cannot_plan_more_than_this(more):
    with pytest.raises(ValueError):
        Limits(**more)


@pytest.mark.parametrize("wanted", [0, 21])
def test_the_goal_is_one_that_can_be_reached(wanted):
    with pytest.raises(ValueError):
        Measure(places=20, wanted=wanted)


# ------------------------------------------------------------------ when it pauses


def test_three_failures_in_a_row_pause_it(lab):
    one = going(lab)
    for state in ("failed", "failed", "done", "failed", "failed"):
        lab.finish(one, begin(lab, one, episodes=1), state, made=0)
    assert lab.get(one).state == "working"
    lab.finish(one, begin(lab, one, episodes=1), "failed", made=0)
    assert (lab.get(one).state, lab.get(one).paused) == ("paused", "errors")
    with pytest.raises(NotNow):
        begin(lab, one)
    lab.go_on(one)
    lab.finish(one, begin(lab, one, episodes=1), "failed", made=0)
    assert lab.get(one).state == "working"  # counted anew after a person looked


@pytest.mark.parametrize(
    "now",
    [
        DESK.model_copy(update={"scene_id": "s2"}),
        DESK.model_copy(update={"gripper_turn": 0}),
        DESK.model_copy(update={"name": "other"}),
    ],
)
def test_another_scene_or_another_turn_of_the_gripper_pauses_it(lab, now):
    one = going(lab)
    with pytest.raises(NotNow, match="cannot be compared"):
        begin(lab, one, now=now)
    assert (lab.get(one).paused, lab.get(one).steps) == ("scene", [])


# ------------------------------------------------------------------ who decides the result


def test_the_best_model_is_the_one_that_did_better_in_the_same_round(lab):
    one = going(lab)
    assert exam(lab, one, {OLD: [14, 20]}).best.model == OLD
    assert exam(lab, one, {OLD: [14, 20], NEW: [14, 20]}).best.model == OLD  # no better
    assert exam(lab, one, {THIRD: [20, 20]}).best.model == OLD  # not against the best one
    assert exam(lab, one, {OLD: [1, 5], NEW: [5, 5]}).best.model == OLD  # too few places
    now = exam(lab, one, {OLD: [13, 20], NEW: [15, 20]})
    assert (now.best.model, now.best.worked, now.best.total) == (NEW, 15, 20)


def test_an_exam_that_did_not_finish_decides_nothing(lab):
    one = going(lab)
    n = begin(lab, one, "exam")
    lab.finish(one, n, "failed", result={"round": "r", "scores": {OLD: [20, 20]}})
    assert lab.get(one).best is None


@pytest.mark.parametrize(("worked", "end"), [(40, "reached"), (39, "not_reached")])
def test_the_last_exam_decides(lab, worked, end):
    one = going(lab)
    with pytest.raises(NotNow, match="no model"):
        begin(lab, one, "final_exam")
    exam(lab, one, {OLD: [16, 20]})
    now = exam(lab, one, {OLD: [worked, 50]}, kind="final_exam")
    assert (now.state, now.end) == ("ended", end)  # 16 of 20 is 80 %, also of 50 places


def test_nothing_new_is_tried_once_the_last_exam_began(lab):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    n = begin(lab, one, "final_exam")
    for kind in ("episodes", "training", "exam", "final_exam", "merge"):
        with pytest.raises(NotNow, match="last exam"):
            begin(lab, one, kind)
    lab.finish(one, n, "failed", result={"tried": 0})  # it broke before its first try
    assert begin(lab, one, "final_exam") == n + 1


def test_a_last_exam_that_waits_for_a_person_or_is_declined(lab):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    n = begin(lab, one, "final_exam", card="c1")
    with pytest.raises(NotNow, match="last exam"):
        begin(lab, one)
    lab.finish(one, n, "declined")
    assert begin(lab, one) == n + 1  # it never began: the experiment goes on


@pytest.mark.parametrize(
    "result", [None, {}, {"scores": None}, {"scores": {OLD: 3}}, {"scores": {OLD: [5, "x"]}}]
)
@pytest.mark.parametrize("kind", ["exam", "final_exam"])
def test_an_exam_without_readable_scores_has_failed(lab, kind, result):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    n = begin(lab, one, kind)
    assert lab.finish(one, n, "done", result=result) is True
    now = lab.get(one)
    assert (now.steps[-1].state, now.state, now.best.worked) == ("failed", "working", 16)


@pytest.mark.parametrize("scores", [{NEW: [50, 50]}, {OLD: [10, 10]}])
def test_a_last_exam_of_another_model_or_of_too_few_places_decides_nothing(lab, scores):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    now = exam(lab, one, scores, kind="final_exam")
    assert now.state == "working" and now.steps[-1].state == "failed"


def test_no_way_left_ends_it_without_success(lab):
    one = going(lab)
    assert lab.give_up(one).end == "not_reached"


# ------------------------------------------------------------------ waking the app


def wake(lab, one, how="done"):
    told = lab.waking(one)
    if told:
        lab.woke(one, told, how)
    return told


def test_each_event_wakes_once(lab):
    one = going(lab)
    assert wake(lab, one) == ["started"]
    n = begin(lab, one)
    assert lab.waking(one) == []  # it works: there is nothing to tell
    lab.finish(one, n, "done", made=40)
    lab.finish(one, n, "done", made=40)
    assert wake(lab, one) == ["step 1 done"]
    begin(lab, one)
    assert lab.waking(one) == []


def test_what_happens_during_a_wake_is_told_with_the_next(lab):
    one = going(lab)
    n = begin(lab, one)
    told = lab.waking(one)
    lab.finish(one, n, "failed", made=0)
    lab.woke(one, told, "done")
    assert wake(lab, one) == ["step 1 failed"]


def test_nobody_is_woken_for_a_plan_or_a_pause(lab):
    made = plan(lab)
    assert lab.waking(made.id) == []
    lab.start(made.id)
    lab.pause(made.id, "stopped")
    assert lab.waking(made.id) == []
    lab.go_on(made.id)
    assert lab.waking(made.id) == ["started", "went on"]


def test_a_provider_that_does_not_answer_is_asked_again_and_then_it_pauses(lab, clock):
    one = going(lab)
    for wait in experiments.AGAIN_S:
        assert wake(lab, one, "provider") == ["started"]
        clock.now += wait - 1
        assert lab.waking(one) == []
        clock.now += 1
    assert wake(lab, one, "provider") == ["started"]
    assert (lab.get(one).state, lab.get(one).paused) == ("paused", "provider")
    lab.go_on(one)
    assert wake(lab, one) == ["started", "went on"]  # what it never heard is not lost


def test_an_agent_that_ended_in_a_wake_tells_it_again_after_the_restart(tmp_path, clock):
    folder = tmp_path / "experiments"
    one = going(Experiments(folder, clock))
    assert Experiments(folder, clock).waking(one) == ["started"]
    again = Experiments(folder, clock)
    assert again.waking(one) == []  # not at once: the other one may still be at it
    clock.now += experiments.AGAIN_S[0]
    assert again.waking(one) == ["started"]


@pytest.mark.parametrize(("how", "why"), [("cancelled", "stopped"), ("key", "provider")])
def test_a_wake_that_ends_the_work(lab, how, why):
    one = going(lab)
    wake(lab, one, how)
    assert (lab.get(one).state, lab.get(one).paused) == ("paused", why)


def test_an_app_that_does_nothing_is_reminded_once(lab):
    one = going(lab)
    assert wake(lab, one) == ["started"]
    assert wake(lab, one) == ["idle"]
    assert (lab.get(one).state, lab.get(one).paused) == ("paused", "idle")
    lab.go_on(one)
    assert wake(lab, one) == ["went on"]
    assert wake(lab, one) == ["idle"]


def test_a_step_makes_the_reminder_new(lab):
    one = going(lab)
    wake(lab, one)
    told = lab.waking(one)
    assert told == ["idle"]
    n = begin(lab, one)
    lab.woke(one, told, "done")
    lab.finish(one, n, "done", made=1)
    assert wake(lab, one) == ["step 1 done"] and wake(lab, one) == ["idle"]


def test_the_end_is_told_once_so_that_the_app_can_write_about_it(lab):
    one = going(lab)
    wake(lab, one)
    exam(lab, one, {OLD: [16, 20]})
    exam(lab, one, {OLD: [45, 50]}, kind="final_exam")
    told = lab.waking(one)
    assert told[-1] == "ended"
    assert lab.allow(one, "a", 0.1) is True
    lab.say(one, "It reached the goal.", by="x")
    lab.woke(one, told, "done")
    assert lab.waking(one) == [] and lab.get(one).state == "ended"


@pytest.mark.parametrize("how", ["provider", "failed", "cancelled"])
def test_words_about_the_end_that_do_not_come_are_not_asked_for_again(lab, clock, how):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    exam(lab, one, {OLD: [45, 50]}, kind="final_exam")
    assert wake(lab, one, how)
    clock.now += DAY
    now = lab.get(one)
    assert lab.waking(one) == [] and (now.state, now.end, now.paused) == ("ended", "reached", None)


def test_failed_wakes_are_counted_anew_after_one_that_worked(lab, clock):
    one = going(lab)
    for _ in range(3):
        for wait in experiments.AGAIN_S:
            assert wake(lab, one, "failed")
            clock.now += wait
        assert wake(lab, one)
        lab.finish(one, begin(lab, one, episodes=1), "done", made=1)
    assert lab.get(one).state == "working"


def test_an_experiment_that_a_person_ended_wakes_nobody_and_costs_nothing(lab):
    one = going(lab)
    n = begin(lab, one)
    lab.stop(one)
    assert lab.waking(one) == [] and lab.get(one).events == []
    lab.finish(one, n, "failed", made=3)
    assert lab.waking(one) == [] and lab.get(one).events == []
    with pytest.raises(NotNow):
        lab.allow(one, "a", 0.1)


def test_no_money_left_for_the_model_pauses_it(lab):
    one = going(lab, limits=Limits(usd=0.5))
    assert lab.allow(one, "a", 0.6) is False
    assert (lab.get(one).state, lab.get(one).paused) == ("paused", "limit")


# ------------------------------------------------------------------ what an app writes


def test_the_words_of_an_app_stand_apart_from_the_results(lab):
    one = going(lab)
    text = '{"state": "ended", "end": "reached", "best": {"model": "x"}}'
    lab.finish(one, begin(lab, one, why=text), "done", made=40)
    before = lab.get(one)
    now = lab.say(one, text, by="Panel assistant")
    assert now.steps[0].why == text and now.steps[0].result is None
    assert [note.text for note in now.notes] == [text]
    assert now.model_copy(update={"notes": []}) == before.model_copy(update={"notes": []})
    assert set(inspect.signature(Experiments.say).parameters) == {"self", "name", "text", "by"}


def test_words_have_an_end(lab):
    one = going(lab)
    with pytest.raises(ValueError):
        lab.say(one, "a" * 501, by="x")
    with pytest.raises(ValueError):
        begin(lab, one, why="a" * 501)
    assert lab.get(one).steps == [] and lab.get(one).notes == []
    for number in range(experiments.MOST_NOTES + 5):
        lab.say(one, str(number), by="x")
    kept = lab.get(one).notes
    assert len(kept) == experiments.MOST_NOTES and kept[-1].text == str(number)


# ------------------------------------------------------------------ the files


def test_it_is_there_after_a_restart(tmp_path, clock, lab):
    one = going(lab)
    lab.began(one, begin(lab, one), job="j1")
    lab.allow(one, "a", 0.5)
    again = Experiments(tmp_path / "experiments", clock)
    assert again.current() == lab.get(one) and again.current().state == "waiting_job"
    assert again.current().left()["usd"] == pytest.approx(1.5)


@pytest.mark.parametrize("text", ["", "{", "[]", '{"v": 1}', '{"v": 99}'])
def test_a_damaged_file_hides_no_other_and_is_never_overwritten(tmp_path, lab, text):
    one = going(lab)
    lab.stop(one)
    broken = tmp_path / "experiments" / f"{'a' * 12}.json"
    broken.write_text(text)
    rows, unread = lab.all()
    assert [row.id for row in rows] == [one] and unread == ["a" * 12]
    with pytest.raises(ValueError):
        lab.start("a" * 12)
    with pytest.raises(NotNow, match="damaged"):
        plan(lab)
    assert broken.read_text() == text


def test_a_full_disk_changes_nothing(lab, monkeypatch):
    one = going(lab)
    before = lab.get(one)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(experiments.oscompat, "atomic_write_text", full)
    with pytest.raises(OSError):
        begin(lab, one)
    assert lab.get(one) == before


def test_nothing_is_written_that_could_not_be_read_again(lab):
    one = going(lab)
    n = begin(lab, one)
    with pytest.raises(ValueError):
        lab.finish(one, n, "done", made="many")
    assert lab.get(one).steps[0].state == "running"


def test_the_file_can_be_read_by_a_person(tmp_path, lab):
    one = going(lab)
    found = json.loads((tmp_path / "experiments" / f"{one}.json").read_text())
    assert found["goal"].startswith("Teach") and found["scene"]["gripper_turn"] == 270
    assert "state" not in found  # it follows from the steps, and could only disagree with them


# ------------------------------------------------------------------ what a review found


def test_the_last_exam_is_made_once_also_when_it_broke_off(lab):
    """Whoever saw a part of it could try again until the places are good."""
    for result in (None, {"job": "failed"}, {"job": "failed", "tried": None}, {"tried": 12}):
        one = going(lab)
        exam(lab, one, {OLD: [16, 20]})
        lab.finish(one, begin(lab, one, "final_exam"), "failed", result=result)
        for kind in ("final_exam", "episodes"):
            with pytest.raises(NotNow, match="last exam"):
                begin(lab, one, kind)
        assert lab.give_up(one).end == "not_reached"


def test_the_last_exam_waits_until_nothing_else_goes_on(lab):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    n = begin(lab, one, "exam")
    with pytest.raises(NotNow, match="step 2"):
        begin(lab, one, "final_exam")
    lab.finish(one, n, "failed")
    begin(lab, one, "training", card="c1", chat="c")
    with pytest.raises(NotNow, match="step 3"):
        begin(lab, one, "final_exam")


def test_an_exam_that_comes_late_does_not_change_the_model_of_the_last_one(lab):
    one = going(lab)
    exam(lab, one, {OLD: [15, 20]})
    late = begin(lab, one, "exam")
    lab.finish(one, late, "failed", result={"job": None})
    n = begin(lab, one, "final_exam")
    lab.began(one, late, job="j9")
    lab.finish(one, late, "done", result={"round": "r2", "scores": {OLD: [15, 20], NEW: [20, 20]}})
    lab.finish(one, n, "done", result={"round": "r3", "scores": {OLD: [45, 50]}})
    assert (lab.get(one).end, lab.get(one).best.model) == ("reached", OLD)


def asked(lab, one, card="c1"):
    return begin(lab, one, "training", card=card, chat="c")


def test_a_training_is_paid_for_only_as_a_step_that_waits(lab):
    one = going(lab)
    with pytest.raises(NotNow):
        lab.pay(one, "c1")  # the card can be read before its step is there
    n = asked(lab, one)
    lab.pay(one, "c1")
    now = lab.get(one)
    assert (now.steps[0].state, now.state, now.left()["trainings"]) == ("running", "waiting_job", 2)
    lab.pay(one, "c1")  # the agent ended before the card said so; the card lets nobody pay twice
    assert lab.get(one).left()["trainings"] == 2
    lab.unpaid(one, "c1")  # surely nothing began
    assert (lab.get(one).steps[0].state, lab.get(one).left()["trainings"]) == ("asked", 3)
    lab.pay(one, "c1")
    lab.began(one, n, training="r1")
    lab.unpaid(one, "c1")
    assert lab.get(one).steps[0].state == "running"
    with pytest.raises(NotNow):
        lab.pay(one, "c1")


def test_no_training_is_paid_for_after_a_pause_the_last_day_or_the_end(lab, clock):
    one = going(lab, limits=Limits(days=1))
    asked(lab, one)
    lab.pause(one, "stopped")
    with pytest.raises(NotNow, match="paused"):
        lab.pay(one, "c1")
    lab.go_on(one)
    clock.now += DAY + 1
    with pytest.raises(NotNow, match="time"):
        lab.pay(one, "c1")
    assert lab.get(one).paused == "limit"
    lab.stop(one)
    with pytest.raises(NotNow, match="over"):
        lab.pay(one, "c1")
    assert lab.get(one).left()["trainings"] == 3


def test_a_job_that_was_given_up_and_comes_after_all_counts(lab):
    one = going(lab, limits=Limits(episodes=40))
    n = begin(lab, one)
    lab.finish(one, n, "failed", result={"job": None})
    assert lab.get(one).left()["episodes"] == 0  # nobody knows that it will never begin
    lab.began(one, n, job="j1")
    step = lab.get(one).steps[0]
    assert (step.state, step.job, step.ended_at, step.result) == ("running", "j1", None, None)
    assert lab.finish(one, n, "done", made=40)
    lab.began(one, n, job="j1")
    assert lab.get(one).steps[0].state == "done"


def test_after_its_last_day_no_app_is_woken_or_paid_for(lab, clock):
    one = going(lab, limits=Limits(days=1))
    assert lab.allow(one, "a", 0.1)
    clock.now += DAY + 1
    assert not lab.allow(one, "b", 0.1)
    assert (lab.get(one).paused, lab.get(one).held) == ("limit", {"a": 0.1})
    other = going(Experiments(lab.folder.parent / "two", clock), limits=Limits(days=1))
    two = Experiments(lab.folder.parent / "two", clock)
    clock.now += DAY + 1
    assert two.waking(other) == [] and two.get(other).paused == "limit"


def test_what_it_says_about_the_end_may_come_after_the_last_day(lab, clock):
    one = going(lab, limits=Limits(days=1))
    exam(lab, one, {OLD: [16, 20]})
    exam(lab, one, {OLD: [45, 50]}, kind="final_exam")
    clock.now += DAY + 1
    assert "ended" in lab.waking(one) and lab.allow(one, "a", 0.1)


def test_a_step_that_ends_while_the_app_is_reminded_is_not_lost(lab):
    one = going(lab)
    wake(lab, one)
    told = lab.waking(one)
    assert told == [experiments.IDLE]
    lab.finish(one, begin(lab, one), "done", made=40)
    lab.woke(one, told, "done")
    assert lab.get(one).events == ["step 1 done"]


def test_wakes_that_never_came_to_an_end_are_not_tried_for_ever(tmp_path, clock, lab):
    one = going(lab)
    for _ in range(len(experiments.AGAIN_S) + 1):
        assert Experiments(tmp_path / "experiments", clock).waking(one)
        clock.now += 1000
    again = Experiments(tmp_path / "experiments", clock)
    assert again.waking(one) == [] and again.get(one).paused == "provider"
    assert again.go_on(one).state == "working" and again.waking(one)


def test_words_about_the_end_are_not_asked_for_for_ever(lab, clock):
    one = going(lab)
    exam(lab, one, {OLD: [16, 20]})
    exam(lab, one, {OLD: [45, 50]}, kind="final_exam")
    for _ in range(len(experiments.AGAIN_S) + 1):
        assert lab.waking(one)
        clock.now += 1000
    assert lab.waking(one) == [] and lab.to_wake() is None


def test_one_that_has_to_wait_does_not_keep_another_from_being_woken(lab, clock):
    old = going(lab)
    exam(lab, old, {OLD: [16, 20]})
    exam(lab, old, {OLD: [45, 50]}, kind="final_exam")
    clock.now += 1
    new = going(lab)
    assert lab.to_wake() == new and lab.waking(new)  # and nothing came of it yet
    assert lab.to_wake() == old


def test_a_damaged_record_stands_in_the_way_until_a_person_puts_it_aside(lab):
    one = going(lab)
    file = lab.folder / f"{one}.json"
    file.write_text("{")
    with pytest.raises(NotNow, match="damaged"):
        plan(lab)
    lab.put_aside(one)
    assert lab.all() == ([], []) and [f.read_text() for f in lab.folder.glob("*.damaged")] == ["{"]
    file.write_text("[")
    lab.put_aside(one)  # in the same second: the first one is not written over
    assert sorted(f.read_text() for f in lab.folder.glob("*.damaged")) == ["[", "{"]
    going(lab)
    with pytest.raises(NotNow):
        lab.put_aside(lab.current().id)  # one that can be read is ended, not hidden


@pytest.mark.parametrize(
    "change",
    [
        {"paid": -1},
        {"held": {"a": -1}},
        {"wakes": -1},
        {"steps": [{"n": 1, "kind": "episodes", "state": "done", "began_at": 1, "made": -5}]},
        {"steps": [{"n": 1, "kind": "episodes", "state": "done", "began_at": 1, "episodes": -5}]},
        {"steps": [{"n": 1, "kind": "merge", "state": "done", "began_at": 1}] * 2},
        {"id": "a" * 12},
    ],
)
def test_numbers_that_cannot_be_are_damage(lab, change):
    one = going(lab)
    file = lab.folder / f"{one}.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | change))
    with pytest.raises(ValueError):
        lab.get(one)


def test_only_the_training_of_this_card_is_paid_for(lab):
    one = going(lab)
    lab.finish(one, asked(lab, one, "c1"), "declined")
    asked(lab, one, "c2")
    with pytest.raises(NotNow):
        lab.pay(one, "c1")
    with pytest.raises(NotNow):
        lab.pay(one, "c3")
    lab.pay(one, "c2")
    assert [step.state for step in lab.get(one).steps] == ["declined", "running"]


def test_a_job_that_was_there_and_is_gone_is_over(lab):
    one = going(lab)
    n = begin(lab, one)
    lab.began(one, n, job="j1")
    lab.finish(one, n, "failed", result={"job": None})
    lab.began(one, n, job="j1")
    assert lab.get(one).steps[0].state == "failed"

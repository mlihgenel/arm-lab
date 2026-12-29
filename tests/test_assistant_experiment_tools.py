"""What the assistant can do in an experiment, and what its limits keep it from."""

from __future__ import annotations

import copy
import json
import threading
from types import SimpleNamespace

import anyio
import pytest

from armlab import config, evaluation, paths
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import episodes, exams, experimenting
from armlab.assistant.experiments import Experiments
from armlab.assistant.keys import Key
from armlab.assistant.registry import Registry
from armlab.assistant.scenes import EXAMPLE
from armlab.jobs import Store, sim_exam, sim_generate
from armlab.jobs.manager import JobManager
from armlab.sim import scenefile, settings
from armlab.sim.scene import EXAM_FROM
from armlab.sim.scenestore import SceneStore
from tests.test_assistant_exams import install_model
from tests.test_web_app import FakeWorker

OWN = scenefile.validate(copy.deepcopy(EXAMPLE))
M1, M2, M3 = "111111111111", "222222222222", "333333333333"
CLEAR = {"object": "cube", "turns": [{"turn": n, "share": 1.0} for n in (0, 90, 180, 270)]}
PLAN = {"goal": "Teach it the cube", "scene": "desk", "wanted": 16}


def key(via="app"):
    return Key(id="k", name="Claude", access="act", created_at=0.0, via=via)


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    monkeypatch.setattr(sim_generate, "unavailable", lambda: None)
    SceneStore().keep_check(
        SceneStore().save("desk", OWN, None), {"ok": True, "problems": [], "view": CLEAR}
    )
    SceneStore().save("other", OWN, None)
    for name in (M1, M2, M3):
        install_model(name)
    state = SimpleNamespace(recording=None)
    jobs = JobManager(Store(), recording=lambda: state.recording, model_running=lambda: False)
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    worker = FakeWorker()
    worker.safety = config.SafetyConfig()
    entry = paths.resolve_device("sim")
    worker.device = config.selected_device(entry.path, sim=True)
    runtime = AgentRuntime(worker, entry=entry)
    lab = Experiments(tmp_path / "experiments")
    registry = Registry(
        [
            *episodes.tools(runtime, jobs, lab),
            *exams.tools(runtime, jobs, lab),
            *experimenting.tools(runtime, jobs, lab),
        ]
    )

    def outcome(tool, /, via="panel", **arguments):
        episodes.port.set(8123)
        return anyio.run(registry.call, tool, arguments, key(via))

    def call(tool, /, **arguments):
        return outcome(tool, **arguments).reply

    def going(**changes):
        """As when a person presses Start on the card."""
        card = outcome("experiment_propose", **{**PLAN, **changes}).card
        episodes.port.set(8123)
        shown = {
            "kind": card.kind,
            "title": card.title,
            "body": card.body,
            "tool": "experiment_propose",
            "arguments": {**PLAN, **changes},
        }
        reply = anyio.run(registry.approved, shown, "Panel assistant").reply
        assert reply["ok"], reply
        return reply["result"]["experiment"]

    def examined(one, scores, **more):
        """An exam that ended with this."""
        reply = call("model_exam", experiment=one, models=list(scores), scene="desk", **more)
        assert reply["ok"], reply
        n = lab.get(one).steps[-1].n
        lab.finish(one, n, "done", result={"round": "r", "scores": scores})
        ends(reply["result"]["job"])

    def ends(job, state="done"):
        jobs.store.write(jobs.store.get(job) | {"state": state})

    return SimpleNamespace(
        outcome=outcome,
        call=call,
        going=going,
        examined=examined,
        ends=ends,
        jobs=jobs,
        lab=lab,
        registry=registry,
        entry=entry,
        state=state,
    )


# ------------------------------------------------------------------ the plan


def test_a_plan_is_a_card_and_begins_with_the_press_of_a_person(env):
    made = env.outcome("experiment_propose", **PLAN)
    assert made.card is not None and made.card.kind == "experiment"
    assert made.reply["result"]["begun"] is False and env.lab.current() is None
    body = made.card.body
    assert body["episodes"] == 500 and body["trainings"] == 3 and body["wanted"] == 16
    assert body["scene_id"] and body["gripper_turn"] == 0
    one = env.going()
    now = env.lab.get(one)
    assert (now.state, now.goal, now.scene.name) == ("working", PLAN["goal"], "desk")
    assert now.scene.scene_id == body["scene_id"]


def test_an_app_can_leave_a_plan_but_never_start_it(env):
    reply = env.call("experiment_propose", via="app", **PLAN)
    assert reply["ok"], reply
    assert env.lab.get(reply["result"]["experiment"]).state == "planned"
    refused = env.call(
        "episodes_generate",
        via="app",
        experiment=reply["result"]["experiment"],
        scene="desk",
        name="made",
        episodes=5,
    )
    assert not refused["ok"] and "start" in refused["error"]


@pytest.mark.parametrize(
    "changes", [{"scene": "nowhere"}, {"wanted": 21}, {"episodes": 501}, {"trainings": 4}]
)
def test_a_plan_that_cannot_be(env, changes):
    made = env.outcome("experiment_propose", **{**PLAN, **changes})
    assert not made.reply["ok"] and made.card is None


def test_a_scene_that_nobody_checked_is_checked_first(env):
    changed = scenefile.validate({**copy.deepcopy(EXAMPLE), "title": "Another"})
    revision = SceneStore().save("new", changed, None)
    SceneStore().keep_check(revision, {"ok": True, "problems": []})  # without the gripper camera
    made = env.outcome("experiment_propose", **{**PLAN, "scene": "new"})
    assert made.card is None and "scene_check" in made.reply["error"]
    SceneStore().keep_check(revision, {"ok": True, "problems": [], "view": CLEAR})
    assert env.outcome("experiment_propose", **{**PLAN, "scene": "new"}).card is not None


def test_a_built_in_scene_needs_no_check(env):
    assert env.outcome("experiment_propose", **{**PLAN, "scene": "cube"}).card is not None


VIEW = {
    "object": "cube",
    "turns": [
        {"turn": 0, "share": 1.0, "x": [0.18, 0.26], "y": [-0.12, 0.0]},
        {"turn": 270, "share": 0.7, "x": [0.18, 0.22], "y": [-0.12, 0.0]},
    ],
}


def test_a_plan_says_where_the_gripper_camera_is_blind(env):
    report = {"ok": True, "problems": [], "view": VIEW}
    SceneStore().keep_check(scenefile.revision(OWN), report)
    assert env.outcome("experiment_propose", **PLAN).card.warnings == ()
    settings.save(paths.sim_settings_file(env.entry), gripper_turn=270)
    made = env.outcome("experiment_propose", **PLAN)
    (warning,) = made.card.warnings
    assert "30 %" in warning and "18 to 22 cm" in warning
    told = made.reply["result"]  # the assistant hears it too, or it could not say it
    assert told["warnings"] == [warning] and "warnings" in told["next"]


def test_a_plan_says_when_nobody_knows_what_the_gripper_camera_sees(env):
    report = {"ok": True, "problems": [], "view": None}
    SceneStore().keep_check(scenefile.revision(OWN), report)
    (warning,) = env.outcome("experiment_propose", **PLAN).card.warnings
    assert "not known" in warning


def test_a_plan_with_few_episodes_says_so_but_can_be_started(env):
    card = env.outcome("experiment_propose", **PLAN, episodes=50).card
    (warning,) = card.warnings
    assert "at most 50 episodes" in warning and "4 of 50" in warning
    assert env.outcome("experiment_propose", **PLAN, episodes=50, trainings=0).card.warnings == ()
    assert env.lab.get(env.going(episodes=50)).limits.episodes == 50


def test_another_warning_does_not_make_it_another_plan(env, monkeypatch):
    card = env.outcome("experiment_propose", **PLAN, episodes=50).card
    monkeypatch.setattr("armlab.assistant.advice.MEASURED", "Other words.")
    shown = {"kind": card.kind, "title": card.title, "body": card.body, "warnings": ["old"]}
    shown |= {"tool": "experiment_propose", "arguments": {**PLAN, "episodes": 50}}
    assert anyio.run(env.registry.approved, shown, "Panel assistant").reply["ok"]


def test_an_app_that_leaves_a_plan_hears_the_warnings(env):
    told = env.call("experiment_propose", via="app", **PLAN, episodes=50)["result"]
    assert len(told["warnings"]) == 1


def test_a_second_plan_waits_until_the_first_experiment_is_over(env):
    env.going()
    made = env.outcome("experiment_propose", **PLAN)
    assert made.card is None and "one at a time" in made.reply["error"]


def test_a_plan_is_not_started_when_the_gripper_was_turned_since(env):
    card = env.outcome("experiment_propose", **PLAN).card
    settings.save(paths.sim_settings_file(env.entry), gripper_turn=270)
    shown = {"kind": card.kind, "title": card.title, "body": card.body}
    shown |= {"tool": "experiment_propose", "arguments": PLAN}
    reply = anyio.run(env.registry.approved, shown, "Panel assistant").reply
    assert reply.get("code") == "changed" and env.lab.current() is None


# ------------------------------------------------------------------ steps


def test_inside_the_plan_no_card_is_needed(env):
    one = env.going()
    made = env.outcome(
        "episodes_generate", experiment=one, scene="desk", name="made", episodes=40, why="First."
    )
    assert made.card is None and made.reply["ok"], made.reply
    [job] = env.jobs.store.list()
    [step] = env.lab.get(one).steps
    assert job["params"]["experiment"] == [one, 1]
    assert (step.job, step.dataset, step.episodes, step.why) == (job["id"], "made", 40, "First.")
    assert made.reply["result"]["left"]["episodes"] == 460


def test_without_the_experiment_it_is_a_card_as_before(env):
    env.going()
    made = env.outcome("episodes_generate", scene="desk", name="made", episodes=40)
    assert made.card is not None and env.jobs.store.list() == []


def test_a_job_that_cannot_begin_uses_nothing_up(env):
    one = env.going()
    env.state.recording = "something"
    reply = env.call("episodes_generate", experiment=one, scene="desk", name="made", episodes=40)
    assert not reply["ok"] and "recording" in reply["error"]
    assert env.lab.get(one).left()["episodes"] == 500
    assert env.lab.get(one).state == "working"


def test_a_job_of_which_nobody_knows_whether_it_began_keeps_its_place(env, monkeypatch):
    one = env.going()

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(env.jobs, "submit", broken)
    reply = env.call("episodes_generate", experiment=one, scene="desk", name="made", episodes=40)
    assert not reply["ok"] and env.lab.get(one).left()["episodes"] == 460


def test_the_limit_is_said_in_plain_words(env):
    one = env.going(episodes=30)
    reply = env.call("episodes_generate", experiment=one, scene="desk", name="made", episodes=40)
    assert reply["error"] == "This experiment may make 30 more episodes."
    assert env.jobs.store.list() == []


def test_two_calls_at_once_do_not_pass_the_limit(env):
    one = env.going(episodes=60)
    together, replies = threading.Barrier(2), []

    def ask(name):
        together.wait()
        replies.append(
            env.call("episodes_generate", experiment=one, scene="desk", name=name, episodes=40)
        )

    threads = [threading.Thread(target=ask, args=(name,)) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(reply["ok"] for reply in replies) == [False, True]
    assert len(env.jobs.store.list()) == 1 and env.lab.get(one).left()["episodes"] == 20


@pytest.mark.parametrize("change", ["scene", "turn"])
def test_another_table_or_another_turn_pauses_it(env, change):
    one = env.going()
    if change == "turn":
        settings.save(paths.sim_settings_file(env.entry), gripper_turn=270)
    scene = "other" if change == "scene" else "desk"
    reply = env.call("episodes_generate", experiment=one, scene=scene, name="made", episodes=5)
    assert not reply["ok"] and "cannot be compared" in reply["error"]
    assert env.lab.get(one).paused == "scene" and env.jobs.store.list() == []


def test_an_experiment_that_is_not_there(env):
    for wrong in ("0" * 12, "../x"):
        reply = env.call("episodes_generate", experiment=wrong, scene="desk", name="m", episodes=5)
        assert not reply["ok"] and "no such experiment" in reply["error"]


# ------------------------------------------------------------------ exams


def test_an_exam_uses_the_places_of_the_plan_and_the_best_model(env):
    one = env.going()
    reply = env.call("model_exam", experiment=one, models=[M1], scene="desk", places=5)
    assert not reply["ok"] and "20 places" in reply["error"]
    env.examined(one, {M1: [14, 20]})
    reply = env.call("model_exam", experiment=one, models=[M2], scene="desk")
    assert not reply["ok"] and M1 in reply["error"]  # nobody could say which one is better
    env.examined(one, {M1: [14, 20], M2: [18, 20]})
    assert env.lab.get(one).best.model == M2


def test_the_last_exam_is_asked_for_with_the_best_model_and_unseen_places(env):
    one = env.going()
    reply = env.call("experiment_finish", experiment=one, how="last_exam", why="It is good.")
    assert not reply["ok"] and "no model" in reply["error"]
    env.examined(one, {M1: [18, 20]})
    reply = env.call("experiment_finish", experiment=one, how="last_exam", why="It is good.")
    assert reply["ok"], reply
    job = env.jobs.store.get(reply["result"]["job"])
    assert job["params"]["final"] is True and job["params"]["places"] == 50
    assert [model["id"] for model in job["params"]["models"]] == [M1]
    assert env.lab.get(one).steps[-1].kind == "final_exam"
    again = env.call("experiment_finish", experiment=one, how="last_exam", why="Again.")
    assert not again["ok"]


def test_giving_up_is_no_success(env):
    one = env.going()
    reply = env.call("experiment_finish", experiment=one, how="give_up", why="No way.")
    assert reply["ok"] and env.lab.get(one).end == "not_reached"
    assert env.lab.get(one).notes[-1].text == "No way."


# ------------------------------------------------------------------ reading and writing


def test_reading_says_what_is_left_and_what_it_waits_for(env):
    one = env.going()
    env.call("episodes_generate", experiment=one, scene="desk", name="made", episodes=40)
    for arguments in ({}, {"experiment": one}):
        told = env.call("experiment_read", **arguments)["result"]
        assert told["id"] == one and told["state"] == "waiting_job"
        assert told["left"]["episodes"] == 460 and told["steps"][0]["dataset"] == "made"
        assert told["to_reach"] == "16 of 20 places"


def test_reading_without_any_experiment(env):
    assert "no experiment" in env.call("experiment_read")["error"]


def test_no_answer_names_a_place_of_the_last_exam(env):
    one = env.going()
    env.examined(one, {M1: [18, 20]})
    job = env.call("experiment_finish", experiment=one, how="last_exam", why="x")["result"]["job"]
    spec = evaluation.RoundSpec(
        title="t",
        target="sim",
        by="exam",
        seconds=25,
        look_every_s=2.8,
        scene=evaluation.Scene(name="desk", scene_id="s", gripper_turn=0),
        models=[M1],
        names={M1: "one"},
        places=[1, 2],
    )
    seeds = [EXAM_FROM + 1_234_567, EXAM_FROM + 1_234_568]
    round_ = evaluation.create(spec, seeds=seeds, job=job, final=True)
    record = env.jobs.store.get(job)
    record |= {"state": "done", "result": {"round": round_.id, "seeds": seeds}}
    env.jobs.store.write(record)
    told = json.dumps([env.call("experiment_read"), env.call("job_read", job=job)])
    assert not any(str(seed) in told for seed in seeds)


def test_a_note_changes_nothing_but_the_notes(env):
    one = env.going()
    before = env.lab.get(one)
    reply = env.call("experiment_note", experiment=one, text="state: ended, best: 20 of 20")
    assert reply["ok"], reply
    now = env.lab.get(one)
    assert [(note.by, note.text) for note in now.notes] == [
        ("Claude", "state: ended, best: 20 of 20")
    ]
    assert now.model_copy(update={"notes": []}) == before


# ------------------------------------------------------------------ merging


def dataset(env, name, episodes=2):
    root = paths.data_dir() / "datasets" / name
    root.mkdir(parents=True)
    return {"name": name, "dataset_id": f"id-{name}", "path": str(root), "linked": False}


def test_only_datasets_of_the_experiment_are_merged_and_under_a_new_name(env, monkeypatch):
    one = env.going()
    rows = [dataset(env, name) for name in ("a", "b", "foreign")]
    monkeypatch.setattr(AgentRuntime, "datasets", lambda self: rows)
    asked = []

    def job_params(self, kind, name, params):
        asked.append((kind, name, params))
        return {"paths": [], "name": name}

    monkeypatch.setattr(FakeWorker, "job_params", job_params, raising=False)
    for name in ("a", "b"):
        reply = env.call(
            "episodes_generate", experiment=one, scene="desk", name=name + "x", episodes=5
        )
        assert reply["ok"], reply
        n = env.lab.get(one).steps[-1].n
        env.lab.began(one, n, dataset=name)
        env.lab.finish(one, n, "done", made=5)
        env.ends(reply["result"]["job"])
    n = env.lab.begin(  # what a training was asked for with is not made here
        one, "training", now=env.lab.get(one).scene, card="c", chat="c", dataset="foreign"
    ).n
    env.lab.finish(one, n, "declined")
    refused = env.call("datasets_merge", experiment=one, datasets=["a", "foreign"], name="both")
    assert not refused["ok"] and "foreign" in refused["error"]
    reply = env.call("datasets_merge", experiment=one, datasets=["a", "b"], name="both")
    assert reply["ok"], reply
    [(kind, name, params)] = asked
    assert (kind, name) == ("merge_datasets", "both")
    assert [row["dataset_id"] for row in params["datasets"]] == ["id-a", "id-b"]
    step = env.lab.get(one).steps[-1]
    assert (step.kind, step.dataset, step.job) == ("merge", "both", reply["result"]["job"])

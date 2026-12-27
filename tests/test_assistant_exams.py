"""An AI app starts an automatic simulation exam, checks its progress, and reads results."""

from __future__ import annotations

import copy
import threading
import time
from types import SimpleNamespace

import anyio
import pytest

from armlab import config, evaluation, paths, policymodels, training
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import data, episodes, exams, instructions
from armlab.assistant.keys import Key
from armlab.assistant.registry import ONLY_LOOK, Registry
from armlab.assistant.scenes import EXAMPLE
from armlab.hw.base import JOINTS
from armlab.jobs import Store, sim_exam
from armlab.jobs.manager import JobManager
from armlab.sim import scenefile
from armlab.sim.scene import EXAM_FROM
from armlab.sim.scenestore import SceneStore
from armlab.web.mergecheck import MergeCheck
from tests.test_web_app import FakeWorker

OWN = scenefile.validate(copy.deepcopy(EXAMPLE))
FIXED_SCENE = scenefile.validate(
    {
        **copy.deepcopy(EXAMPLE),
        "objects": [
            {
                **copy.deepcopy(EXAMPLE["objects"][0]),
                "start": {"x": 0.22, "y": -0.04, "turn": 0},
            }
        ],
    }
)
M1 = "111111111111"
M2 = "222222222222"


def key(access="act"):
    return Key(id="k", name="Claude", access=access, created_at=0.0)


def install_model(run_id: str, *, dataset: str = "cube", steps: int = 10000, downloaded=True):
    spec = training.TrainSpec(
        dataset=f"me/{dataset}", revision="a" * 40, output=f"me/model-{run_id}", steps=steps
    )
    training.RunStore().new(
        spec=spec,
        dataset=dataset,
        account="me",
        flavor="t4-small",
        minutes=60,
        run_id=run_id,
        state="done",
        output_state="verified",
        output_revision="rev111111111",
    )
    if downloaded:
        weights_dir = policymodels.weights(run_id)
        weights_dir.mkdir(parents=True, exist_ok=True)
        (weights_dir / "config.json").write_text("{}", encoding="utf-8")
        policymodels.write(
            run_id,
            {
                "fps": 30,
                "cameras": {"front": [480, 640]},
                "start": {j: 0.0 for j in JOINTS},
                "calibration": None,
                "revision": "rev111111111",
                "files": ["config.json"],
            },
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    SceneStore().save("desk", OWN, None)
    SceneStore().save("fixed-desk", FIXED_SCENE, None)
    install_model(M1)
    install_model(M2, dataset="cube2", steps=20000)
    state = SimpleNamespace(recording=None)
    jobs = JobManager(Store(), recording=lambda: state.recording, model_running=lambda: False)
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    worker = FakeWorker()
    entry = paths.resolve_device("sim")
    worker.device = config.selected_device(entry.path, sim=True)
    runtime = AgentRuntime(worker, entry=entry)
    registry = Registry(
        [
            *episodes.tools(runtime, jobs),
            *exams.tools(runtime, jobs),
            *data.tools(runtime, jobs, MergeCheck()),
        ]
    )

    def call(tool, /, access="act", **arguments):
        episodes.port.set(8123)
        return anyio.run(registry.call, tool, arguments, key(access)).reply

    return SimpleNamespace(call=call, jobs=jobs, runtime=runtime, registry=registry)


def test_model_exam_queues_job_and_forbids_look_final_and_seed(env):
    assert env.call("model_exam", access="look", models=[M1], scene="desk")["error"] == ONLY_LOOK
    assert not env.call("model_exam", models=[M1], scene="desk", final=True)["ok"]
    assert not env.call("model_exam", models=[M1], scene="desk", seed=100)["ok"]
    assert env.jobs.store.list() == []

    reply = env.call("model_exam", models=[M1], scene="desk", places=15)
    assert reply["ok"], reply
    [record] = env.jobs.store.list()
    assert reply["result"]["job"] == record["id"]
    assert record["kind"] == "sim_exam" and record["params"]["final"] is False
    assert record["params"]["places"] == 15

    # Only one active exam job at a time for AI.
    second = env.call("model_exam", models=[M2], scene="desk", places=10)
    assert not second["ok"]
    assert record["id"] in second["error"] and "job_read" in second["error"]
    assert len(env.jobs.store.list()) == 1


def test_concurrent_model_exam_calls_only_start_one(env, monkeypatch):
    submit = env.jobs.submit

    def slow_submit(*args, **kwargs):
        time.sleep(0.04)
        return submit(*args, **kwargs)

    monkeypatch.setattr(env.jobs, "submit", slow_submit)
    replies: list[dict] = []
    barrier = threading.Barrier(2)

    def invoke(mid: str) -> None:
        episodes.port.set(8123)
        barrier.wait()
        replies.append(
            anyio.run(
                env.registry.call,
                "model_exam",
                {"models": [mid], "scene": "desk", "places": 5},
                key("act"),
            ).reply
        )

    threads = [threading.Thread(target=invoke, args=(m,)) for m in (M1, M2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert sum(1 for r in replies if r["ok"]) == 1
    assert len(env.jobs.store.list()) == 1


def test_job_read_for_sim_exam_exposes_round_without_seeds_or_raw_paths(env, tmp_path):
    job_id = env.call("model_exam", models=[M1], scene="desk", places=5)["result"]["job"]
    record = env.jobs.store.get(job_id)
    record.update(
        state="done",
        progress=1.0,
        message="5 of 5 tries",
        result={
            "round": "abcdef012345",
            "done": 5,
            "total": 5,
            "models": {M1: {"worked": 4, "total": 5}},
            "message": f"raw path {tmp_path}/secret",
            "seeds": [EXAM_FROM],
        },
    )
    env.jobs.store.write(record)
    told = env.call("job_read", access="look", job=job_id)["result"]
    assert told["kind"] == "sim_exam" and told["state"] == "done"
    assert told["result"] == {"round": "abcdef012345", "done": 5, "total": 5}
    assert str(tmp_path) not in str(told) and str(EXAM_FROM) not in str(told)


def test_model_results_separates_exam_from_person_hides_seeds_and_shows_areas(env):
    # Person tries on real arm
    policymodels.note(M1, "a" * 12, True, 8.0, "time", "real")

    # Exam round on moving-start scene
    exam_spec = evaluation.RoundSpec(
        title="desk · exam",
        target="sim",
        by="exam",
        seconds=15.0,
        look_every_s=2.8,
        scene=evaluation.Scene(name="desk", scene_id="s1", gripper_turn=0),
        models=[M1],
        names={M1: "cube · 10000 steps"},
        places=[1, 2],
    )
    r_exam = evaluation.create(
        exam_spec, seeds=[EXAM_FROM + 42, EXAM_FROM + 43], answer_ms=100.0, job="deadbeef0001"
    )
    r_exam = evaluation.note(
        r_exam.id,
        0,
        evaluation.TryResult(
            attempt="b" * 12,
            worked=True,
            seconds=6.0,
            end="time",
            seed=EXAM_FROM + 42,
            start_at=(0.24, 0.0),
            auto=True,
        ),
        by="exam",
    )
    r_exam = evaluation.close(r_exam.id, by="exam")  # unfinished (1 of 2)

    # Fixed-start exam round
    fixed_spec = evaluation.RoundSpec(
        title="fixed-desk · exam",
        target="sim",
        by="exam",
        seconds=15.0,
        look_every_s=2.8,
        scene=evaluation.Scene(name="fixed-desk", scene_id="s2", gripper_turn=0),
        models=[M1],
        names={M1: "cube · 10000 steps"},
        places=[1],
    )
    r_fixed = evaluation.create(
        fixed_spec, seeds=[EXAM_FROM + 99], answer_ms=100.0, job="deadbeef0002"
    )
    r_fixed = evaluation.note(
        r_fixed.id,
        0,
        evaluation.TryResult(
            attempt="c" * 12,
            worked=True,
            seconds=5.0,
            end="time",
            seed=EXAM_FROM + 99,
            start_at=(0.22, -0.04),
            auto=True,
        ),
        by="exam",
    )

    reply = env.call("model_results", access="look")
    assert reply["ok"], reply
    # Exam seeds must never appear anywhere in model_results.
    assert str(EXAM_FROM + 42) not in str(reply)
    assert str(EXAM_FROM + 99) not in str(reply)

    # Person tries are NOT summed with exam tries.
    [m1_row] = [m for m in reply["result"]["models"] if m["id"] == M1]
    assert m1_row["tries"] == [
        {"arm": "real", "worked": 1, "total": 1, "between_percent": [21, 100], "few": True}
    ]

    by_id = {r["id"]: r for r in reply["result"]["rounds"]}
    row_exam = by_id[r_exam.id]
    assert row_exam["by"] == "exam"
    assert row_exam["left"] == 1 and row_exam["finished"] is False
    assert row_exam["areas"]["back left"] == {"worked": 1, "total": 1}

    row_fixed = by_id[r_fixed.id]
    assert row_fixed["by"] == "exam"
    assert row_fixed["fixed_start"] is True
    assert "same place" in (row_fixed.get("note") or "").lower()


def test_instructions_mention_model_exam_and_stay_under_limit():
    assert "model_exam" in instructions.text("act")
    assert "model_exam" not in instructions.text("look")
    for access in ("act", "look"):
        assert len(instructions.text(access)) < 4096

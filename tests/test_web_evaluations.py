"""The /api/evaluations routes with a real worker on the mock arm."""

from __future__ import annotations

import pytest

from armlab import evaluation, policymodels
from armlab.protocol import CommandType, State
from tests.test_web_models import DEMO, RUN, lab, trained  # noqa: F401 (a fixture)

C = CommandType


@pytest.fixture
def world(lab):  # noqa: F811
    rig, client = lab.rig, lab.client
    rig.cmd(C.CONNECT)
    assert client.post(f"/api/models/{DEMO}/load").status_code == 200
    assert rig.wait_for(lambda s: s.policy.state == "ready", timeout=10)
    return lab


def body(**changes):
    values = {
        "title": "First",
        "models": [DEMO],
        "places": [1, 2],
        "seconds": 5,
        "look_every_s": 2.8,
        "blind": False,
    }
    return {**values, **changes}


def make(lab, **changes):  # noqa: F811
    answer = lab.client.post("/api/evaluations", json=body(**changes))
    assert answer.status_code == 201, answer.text
    return answer.json()["round"]


def run_one(lab, trial):  # noqa: F811
    """One real run on the mock arm, ended by Stop."""
    rig = lab.rig
    rig.cmd(C.POLICY_HOME, model=DEMO)
    assert rig.wait_for(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)
    rig.cmd(C.POLICY_START, model=DEMO, seconds=5, look_every_s=2.8, trial=trial)
    assert rig.wait_for(lambda s: s.job.phase == "running")
    rig.worker.request_stop("s").result(timeout=1)
    assert rig.wait_for(lambda s: s.policy.attempt is not None)
    return rig.worker.snapshot().policy.attempt


def note(lab, round_, n, attempt, worked, **more):  # noqa: F811
    values = {"n": n, "attempt": attempt, "worked": worked, **more}
    return lab.client.post(f"/api/evaluations/{round_['id']}/try", json=values)


def test_a_round_is_made_listed_and_read(lab):  # noqa: F811
    made = make(lab)
    assert made["target"] == "mock" and made["scene"] is None
    assert made["names"] == {DEMO: "Practice model"} and len(made["plan"]) == 2
    listed = lab.client.get("/api/evaluations").json()
    (row,) = listed["rounds"]
    assert (row["id"], row["title"], row["done"], row["total"]) == (made["id"], "First", 0, 2)
    assert row["results"] == {DEMO: {"worked": 0, "total": 0}}
    assert listed["broken"] == []
    found = lab.client.get(f"/api/evaluations/{made['id']}").json()
    assert found["round"] == made and found["report"]["left"] == 2


def test_the_list_tells_how_each_model_did():
    plan = [{"n": n, "model": "ab"[n % 2] * 12, "place": n // 2 + 1} for n in range(4)]
    tries = [
        {"n": n, "attempt": str(n) * 12, "worked": worked, "at": "2026-12-25T10:00:00"}
        for n, worked in enumerate([True, False, None])
    ]
    spec = {
        **{"id": "c" * 12, "title": "First", "target": "mock", "seconds": 5, "look_every_s": 1},
        **{"created_at": "2026-12-25T10:00:00", "models": ["a" * 12, "b" * 12], "places": [1, 2]},
        **{"names": {"a" * 12: "A", "b" * 12: "B"}, "plan": plan, "tries": tries},
    }
    counts = {"a" * 12: {"worked": 1, "total": 1}, "b" * 12: {"worked": 0, "total": 1}}
    assert evaluation.results(evaluation.Round(**spec)) == counts
    blind = evaluation.Round(**spec, blind=True)
    assert evaluation.results(blind) is None  # it would tell which one is which
    over = blind.model_copy(update={"closed_at": "2026-12-25T11:00:00"})
    assert evaluation.results(over) == counts


def test_the_steps_name_a_trained_model(lab, monkeypatch):  # noqa: F811
    trained(monkeypatch)
    made = make(lab, models=[DEMO, RUN])
    assert made["names"][RUN] == "pencil · 20000 steps"


@pytest.mark.parametrize(
    "wrong, code",
    [
        ({"models": ["ffffffffffff"]}, 404),
        ({"models": []}, 400),
        ({"places": [1, 1]}, 400),
        ({"seconds": "long"}, 400),
        ({"target": "real"}, 400),  # the agent knows which arm it has
        ({"extra": 1}, 400),
    ],
)
def test_a_wrong_round_is_refused(lab, wrong, code):  # noqa: F811
    answer = lab.client.post("/api/evaluations", json=body(**wrong))
    assert answer.status_code == code and answer.json()["error"]
    assert "\n" not in answer.json()["error"] and "pydantic" not in answer.json()["error"]
    assert lab.client.get("/api/evaluations").json()["rounds"] == []


def test_what_is_no_round_is_refused(lab):  # noqa: F811
    for wrong in ("[]", "{", "7"):
        assert lab.client.post("/api/evaluations", content=wrong).status_code == 400
    for path in ("0" * 12, "nothing"):
        assert lab.client.get(f"/api/evaluations/{path}").status_code == 404
        assert lab.client.post(f"/api/evaluations/{path}/close").status_code == 404


def test_a_run_is_noted_in_the_round_and_for_the_model(world):
    round_ = make(world)
    attempt = run_one(world, f"{round_['id']}/0")
    answer = note(world, round_, 0, attempt, False, why="grip", note="slipped")
    assert answer.status_code == 200, answer.text
    (row,) = answer.json()["round"]["tries"]
    assert (row["end"], row["why"], row["note"], row["auto"]) == ("stop", "grip", "slipped", False)
    assert row["seconds"] is not None and answer.json()["report"]["models"][0]["total"] == 1
    (kept,) = policymodels.tries(DEMO)
    assert (kept["worked"], kept["target"]) == (False, "mock")
    # corrected after the model was let go: the agent no longer knows that run, the round does
    world.client.post("/api/models/unload")
    answer = note(world, round_, 0, attempt, True)
    (again,) = answer.json()["round"]["tries"]
    assert again["worked"] is True and again["seconds"] == row["seconds"] and again["why"] is None
    assert [t["worked"] for t in policymodels.tries(DEMO)] == [True]
    assert note(world, round_, 0, attempt, None).status_code == 200
    assert policymodels.tries(DEMO) == []


def test_a_blind_round_tells_nothing_by_the_tries_of_its_models_until_it_ends(world):
    def tries():
        (row,) = [m for m in world.client.get("/api/models").json()["models"] if m["id"] == DEMO]
        return [t["worked"] for t in row["tries"]]

    round_ = make(world, blind=True)
    attempt = run_one(world, f"{round_['id']}/0")
    assert note(world, round_, 0, attempt, True).status_code == 200
    assert tries() == []
    assert world.client.post(f"/api/evaluations/{round_['id']}/close").status_code == 200
    assert tries() == [True]


def test_a_blind_try_noted_while_the_models_are_listed_stays_secret(world, monkeypatch):
    round_ = make(world, blind=True)
    attempt = run_one(world, f"{round_['id']}/0")
    read = policymodels.tries

    def noted_meanwhile(run_id):
        assert note(world, round_, 0, attempt, True).status_code == 200
        return read(run_id)

    monkeypatch.setattr(policymodels, "tries", noted_meanwhile)
    (row,) = [m for m in world.client.get("/api/models").json()["models"] if m["id"] == DEMO]
    assert row["tries"] == []


def test_only_the_run_of_that_try_can_be_noted(world):
    round_ = make(world)
    attempt = run_one(world, None)  # a free try, not one of the round
    assert note(world, round_, 0, attempt, True).status_code == 409
    attempt = run_one(world, f"{round_['id']}/1")
    assert note(world, round_, 0, attempt, True).status_code == 409
    assert note(world, round_, 1, "0" * 12, True).status_code == 409
    assert evaluation.read(round_["id"]).tries == [] and policymodels.tries(DEMO) == []


def test_a_round_of_another_arm_takes_no_result(world, monkeypatch):
    round_ = make(world)
    attempt = run_one(world, f"{round_['id']}/0")
    kept = evaluation.read(round_["id"]).model_copy(update={"target": "real"})
    evaluation._write(kept)
    answer = note(world, round_, 0, attempt, True)
    assert answer.status_code == 409 and "arm" in answer.json()["error"]


@pytest.mark.parametrize(
    "wrong",
    [{"worked": 1}, {"why": "ghosts"}, {"n": "0"}, {"n": True}, {"n": 5}, {"auto": True}, {"x": 1}],
)
def test_a_wrong_result_is_refused(world, wrong):
    round_ = make(world)
    attempt = run_one(world, f"{round_['id']}/0")
    values = {"n": 0, "attempt": attempt, "worked": False, **wrong}
    answer = world.client.post(f"/api/evaluations/{round_['id']}/try", json=values)
    assert answer.status_code in (400, 409), answer.text
    assert evaluation.read(round_["id"]).tries == []


def test_a_round_is_ended_early(lab):  # noqa: F811
    round_ = make(lab)
    answer = lab.client.post(f"/api/evaluations/{round_['id']}/close")
    assert answer.status_code == 200 and answer.json()["round"]["closed_at"]
    assert lab.client.get("/api/evaluations").json()["rounds"][0]["closed_at"]


def test_a_free_try_keeps_which_arm_it_was(world):
    attempt = run_one(world, None)
    answer = world.client.post(f"/api/models/{DEMO}/try", json={"attempt": attempt, "worked": True})
    assert answer.status_code == 200
    assert [t["target"] for t in policymodels.tries(DEMO)] == ["mock"]


@pytest.mark.parametrize("path", ["try", "close"])
def test_the_panel_cannot_change_an_exam(lab, path):  # noqa: F811
    from armlab.sim.scene import EXAM_FROM

    spec = evaluation.RoundSpec(
        title="Exam",
        target="sim",
        by="exam",
        seconds=15,
        look_every_s=2.8,
        blind=False,
        scene={"name": "cube", "scene_id": "scene-1", "gripper_turn": 0},
        models=[DEMO],
        names={DEMO: "Practice model"},
        places=[1, 2],
    )
    exam_round = evaluation.create(spec, seeds=[EXAM_FROM, EXAM_FROM + 1], answer_ms=100.0)
    before = evaluation.round_file(exam_round.id).read_bytes()

    payload = {"n": 0, "attempt": "a" * 12, "worked": True} if path == "try" else None
    answer = lab.client.post(f"/api/evaluations/{exam_round.id}/{path}", json=payload)
    assert answer.status_code == 409 and answer.json()["error"]
    assert evaluation.round_file(exam_round.id).read_bytes() == before


def _install_trained(
    run_id: str,
    *,
    dataset: str = "cube",
    steps: int = 10000,
    revision: str = "rev111111111",
    downloaded: bool = True,
) -> None:
    from armlab import training
    from armlab.hw.base import JOINTS

    spec = training.TrainSpec(
        dataset=f"me/{dataset}",
        revision="a" * 40,
        output=f"me/model-{run_id}",
        steps=steps,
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
        output_revision=revision,
    )
    if downloaded:
        weights_dir = policymodels.weights(run_id)
        weights_dir.mkdir(parents=True, exist_ok=True)
        (weights_dir / "config.json").write_text("{}", encoding="utf-8")
        policymodels.write(
            run_id,
            {
                "fps": 30,
                "cameras": {},
                "start": {j: 0.0 for j in JOINTS},
                "calibration": None,
                "revision": revision,
                "files": ["config.json"],
            },
        )


def test_post_evaluations_exam_queues_job_and_validates_inputs(lab, monkeypatch):  # noqa: F811
    from armlab.jobs import sim_exam

    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    monkeypatch.setattr(lab.jobs, "_spawn", lambda *_: None)
    m1, m2, m3 = "111111111111", "222222222222", "333333333333"
    _install_trained(m1, downloaded=True)
    _install_trained(m2, downloaded=False)
    _install_trained(m3, downloaded=True)

    # Undownloaded model -> 409 "Download this model first."
    r = lab.client.post("/api/evaluations/exam", json={"models": [m2], "scene": "cube"})
    assert r.status_code == 409 and "Download this model first." in r.json()["error"]

    # Three models -> 400
    r = lab.client.post("/api/evaluations/exam", json={"models": [m1, m2, m3], "scene": "cube"})
    assert r.status_code == 400

    # Endpoint refuses seed parameter -> 400
    r = lab.client.post(
        "/api/evaluations/exam", json={"models": [m1], "scene": "cube", "seed": 123}
    )
    assert r.status_code == 400

    # Valid request queues sim_exam -> 202 {"ok": True, "id": ...} without connecting the arm
    r = lab.client.post(
        "/api/evaluations/exam", json={"models": [m1, m3], "scene": "cube", "places": 10}
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    record = lab.jobs.store.get(job_id)
    assert record["kind"] == "sim_exam"
    assert record["params"]["places"] == 10
    assert record["params"]["look_every_s"] == sim_exam.DEFAULT_LOOK_S
    assert 1.0 <= record["params"]["seconds"] <= 60.0


def test_an_exam_turns_the_gripper_as_the_models_learned(lab, monkeypatch):  # noqa: F811
    from armlab.jobs import sim_exam

    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    monkeypatch.setattr(lab.jobs, "_spawn", lambda *_: None)
    m1, m2, m3, m4 = "111111111111", "222222222222", "333333333333", "444444444444"
    for run_id, turn in ((m1, 270), (m2, 270), (m3, 90), (m4, None)):
        _install_trained(run_id)
        policymodels.write(run_id, {**policymodels.read(run_id), "gripper_turn": turn})

    def turn(*models):
        answer = lab.client.post("/api/evaluations/exam", json={"models": models, "scene": "cube"})
        assert answer.status_code == 202, answer.text
        return lab.jobs.store.get(answer.json()["id"])["params"]["gripper_turn"]

    assert turn(m1) == turn(m1, m2) == turn(m1, m4) == 270
    assert turn(m4) == 0  # nobody knows: as it is on the Operate page
    answer = lab.client.post("/api/evaluations/exam", json={"models": [m1, m3], "scene": "cube"})
    assert answer.status_code == 409 and "one at a time" in answer.json()["error"]


def test_exam_default_seconds_and_get_returns_areas(lab, tmp_path, monkeypatch):  # noqa: F811
    import json

    from armlab.config import SafetyConfig
    from armlab.jobs import sim_exam
    from armlab.sim.scene import EXAM_FROM

    monkeypatch.setattr(sim_exam, "unavailable", lambda: None)
    monkeypatch.setattr(lab.jobs, "_spawn", lambda *_: None)
    lab.rig.worker.safety = SafetyConfig(policy_max_speed=30.0, joint_margin_deg=10.0)
    m1 = "444444444444"
    m2 = "555555555555"
    _install_trained(m1, dataset="long-cube", downloaded=True)
    _install_trained(m2, dataset="wrong-rev", downloaded=True)

    # Matching local dataset (repo_id + revision verified, 80 s episode -> capped at 60.0 s,
    # and 2 episodes with sim.seed >= EXAM_FROM).
    ds_root = tmp_path / "ds" / "long-cube"
    (ds_root / "meta").mkdir(parents=True)
    sidecar = {
        "fps": 30,
        "source": "sim",
        "hub": {"repo_id": "me/long-cube", "revision": "a" * 40, "verified": True},
        "episodes": [
            {"index": 0, "wall_s": 8.0, "sim": {"seed": 10}},
            {"index": 1, "wall_s": 80.0, "sim": {"seed": EXAM_FROM + 1}},
            {"index": 2, "wall_s": 12.0, "sim": {"seed": EXAM_FROM + 5}},
        ],
    }
    (ds_root / "meta" / "armlab.json").write_text(json.dumps(sidecar), encoding="utf-8")
    # A matching upload must have locally verifiable content, not only a revision label.
    from armlab.dataset_revision import cached_manifest, content_digest

    (ds_root / "meta" / "info.json").write_text(json.dumps({"total_episodes": 3, "fps": 30}))
    entries = cached_manifest(ds_root)
    sidecar["hub"].update(digest=content_digest(entries), files=len(entries))
    (ds_root / "meta" / "armlab.json").write_text(json.dumps(sidecar), encoding="utf-8")

    # Wrong-revision dataset with matching name must NOT be matched!
    ds_wrong = tmp_path / "ds" / "wrong-rev"
    (ds_wrong / "meta").mkdir(parents=True)
    (ds_wrong / "meta" / "armlab.json").write_text(
        json.dumps(
            {
                "fps": 30,
                "source": "sim",
                "hub": {"repo_id": "me/wrong-rev", "revision": "b" * 40, "verified": True},
                "episodes": [{"index": 0, "wall_s": 10.0, "sim": {"seed": EXAM_FROM + 9}}],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        lab.rig.worker,
        "datasets",
        lambda: [
            {"name": "long-cube", "dataset_id": "ds-1"},
            {"name": "wrong-rev", "dataset_id": "ds-2"},
        ],
    )
    monkeypatch.setattr(
        lab.rig.worker,
        "dataset_path",
        lambda did: ds_root if did == "ds-1" else ds_wrong,
    )

    r = lab.client.post("/api/evaluations/exam", json={"models": [m1, m2], "scene": "cube"})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    params = lab.jobs.store.get(job_id)["params"]
    assert params["seconds"] == 60.0  # capped at 60 s, not 120 s
    assert params["max_speed"] == 30.0
    assert params["joint_margin_deg"] == 10.0
    assert params["training_exam_seeds"] == {m1: 2, m2: None}

    # Model with only unmatched revision falls back to 25.0 s
    r_fb = lab.client.post("/api/evaluations/exam", json={"models": [m2], "scene": "cube"})
    assert r_fb.status_code == 202, r_fb.text
    assert lab.jobs.store.get(r_fb.json()["id"])["params"]["seconds"] == 25.0

    # Round with stored start_area -> per-model areas; without start_area -> no areas/fixed_start.
    spec = evaluation.RoundSpec(
        title="cube · test",
        target="sim",
        by="exam",
        seconds=18.0,
        look_every_s=2.8,
        scene={"name": "cube", "scene_id": "s1", "gripper_turn": 0},
        models=[m1, m2],
        names={m1: "long-cube · 10000 steps", m2: "wrong-rev · 10000 steps"},
        places=[1],
    )
    exam_round = evaluation.create(
        spec,
        seeds=[EXAM_FROM + 10],
        answer_ms=100.0,
        job=job_id,
        start_area=((0.1, 0.3), (-0.2, 0.2)),
        training_exam_seeds={m1: 2, m2: None},
    )
    for item in exam_round.plan:
        evaluation.note(
            exam_round.id,
            item.n,
            evaluation.TryResult(
                attempt=f"{item.n + 1:012x}",
                worked=item.model == m1,
                seconds=6.5,
                end="time",
                seed=EXAM_FROM + 10,
                start_at=(0.24, 0.05),
                auto=True,
            ),
            by="exam",
        )
    got = lab.client.get(f"/api/evaluations/{exam_round.id}").json()
    assert got["report"]["fixed_start"] is False
    assert got["report"]["areas"][m1]["back left"] == {"worked": 1, "total": 1}
    assert got["report"]["areas"][m2]["back left"] == {"worked": 0, "total": 1}

    # Round without start_area must NOT fabricate areas or fixed_start from current scene.
    no_area_round = evaluation.create(spec, seeds=[EXAM_FROM + 11], answer_ms=100.0)
    got_no = lab.client.get(f"/api/evaluations/{no_area_round.id}").json()
    assert got_no["report"].get("areas") is None
    assert got_no["report"].get("fixed_start") is not True

    # GET /api/evaluations list exposes model_names for non-blind rounds.
    listed = lab.client.get("/api/evaluations").json()["rounds"]
    row = next(x for x in listed if x["id"] == exam_round.id)
    assert set(row["model_names"]) == {"long-cube · 10000 steps", "wrong-rev · 10000 steps"}

    rec = lab.jobs.store.get(job_id)
    rec["result"] = {"round": exam_round.id, "done": 2, "total": 2}
    lab.jobs.store.write(rec)
    listed_jobs = lab.client.get("/api/jobs").json()["jobs"]
    [job_row] = [j for j in listed_jobs if j["id"] == job_id]
    assert job_row["round"] == exam_round.id


@pytest.mark.parametrize(
    "side, expected",
    [
        ({"source": "sim", "episodes": [{"sim": {"seed": 5}}, {"sim": {}}]}, None),
        ({"source": "sim", "episodes": [{"sim": {"seed": 5}}, {"sim": {"seed": True}}]}, None),
        ({"source": "sim", "episodes": [], "episodes_saved": 2}, None),
        (
            {
                "source": "mixed",
                "episodes": [{"source": "real"}, {"source": "sim", "sim": {"seed": 7}}],
            },
            0,
        ),
        ({"source": "mixed", "episodes": [{"source": "real"}, {"source": "sim"}]}, None),
        ({"source": "real", "episodes": [{"index": 0}]}, 0),
        ({"source": "sim", "episodes": [{"sim": {"seed": 2000000000}}]}, 1),
    ],
)
def test_training_seed_check_distinguishes_unknown_from_zero(tmp_path, side, expected):
    from armlab.web.simexam import _training_exam_seeds

    assert _training_exam_seeds(["model"], {"model": (tmp_path, side)}) == {"model": expected}


def test_training_match_rejects_unverified_local_content(tmp_path):
    import json
    from types import SimpleNamespace

    from armlab.web.simexam import _match_training_datasets

    model = "666666666666"
    _install_trained(model, dataset="unknown-revision", downloaded=True)
    root = tmp_path / "set"
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "armlab.json").write_text(
        json.dumps(
            {
                "source": "sim",
                "recording_status": "in_progress",
                "hub": {"repo_id": "me/unknown-revision", "revision": "a" * 40, "verified": True},
                "episodes": [{"sim": {"seed": 5}}],
            }
        )
    )
    runtime = SimpleNamespace(datasets=lambda: [{"dataset_id": "one"}], dataset_path=lambda _: root)
    assert _match_training_datasets(runtime, [model]) == {}

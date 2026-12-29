"""The sim_exam job: request validation, full 2-model flow, lifecycle, pause, and seed rules."""

from __future__ import annotations

import copy
import inspect
import json
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

pytest.importorskip("mujoco")

from armlab import config, evaluation, paths, policymodels, training  # noqa: E402
from armlab.assistant.scenes import EXAMPLE  # noqa: E402
from armlab.jobs import KINDS, Stopped, Store, sim_exam  # noqa: E402
from armlab.jobs.manager import JobManager, Refused  # noqa: E402
from armlab.policy import PolicyClient, RunnableModel, fake_command  # noqa: E402
from armlab.sim import generate, scenefile  # noqa: E402
from armlab.sim.scene import EXAM_FROM  # noqa: E402
from tests.test_sim_exam import FOLDED, FakeClient, constant_plan, make_model  # noqa: E402

OWN = scenefile.validate(copy.deepcopy(EXAMPLE))
MODEL_A = "aaaaaaaaaaaa"
MODEL_B = "bbbbbbbbbbbb"


class Context:
    def __init__(self, job_id: str = "1234567890ab") -> None:
        self.record: dict[str, Any] = {"id": job_id, "state": "running", "phase": None}
        self.asked = threading.Event()
        self.phases: list[str] = []
        self.lines: list[str] = []

    def stop_when_asked(self) -> threading.Event:
        return self.asked

    def progress(self, fraction: float | None, phase: str) -> None:
        self.record["phase"] = phase
        self.phases.append(phase)

    def log(self, line: str) -> None:
        self.lines.append(line)


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr(sim_exam, "arm_connected", lambda port: False)
    monkeypatch.setattr(sim_exam, "WAIT_S", 0.01)
    monkeypatch.setattr(sim_exam, "LOOK_S", 0.0)
    return tmp_path


@pytest.fixture
def device(env):
    return config.selected_device(paths.resolve_device("sim").path, sim=True)


def install_model(
    run_id: str,
    *,
    dataset: str = "cube",
    steps: int = 10000,
    revision: str = "rev111111111",
    cameras: dict[str, list[int]] | None = None,
    calibration: str | None = "other-scene-id-99",
    downloaded: bool = True,
) -> None:
    store = training.RunStore()
    spec = training.TrainSpec(
        dataset=f"me/{dataset}",
        revision="a" * 40,
        output=f"me/model-{run_id}",
        steps=steps,
    )
    store.new(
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
                "cameras": {"front": [480, 640]} if cameras is None else cameras,
                "start": dict(generate.START),
                "calibration": calibration,
                "revision": revision,
                "files": ["config.json"],
            },
        )


def make_params(device, models=(MODEL_A,), **changes) -> dict[str, Any]:
    defaults = {
        "models": list(models),
        "scene": "desk",
        "file": OWN,
        "places": 2,
        "seconds": 1.0,
        "look_every_s": 0.5,
        "final": False,
        "gripper_turn": 0,
        "port": 1,
    }
    return sim_exam.request(device, **{**defaults, **changes})


# ------------------------------------------------------------------ request validation


def test_request_checks_models_cameras_and_allows_other_scene_calibration(device):
    assert "sim_exam" in KINDS
    assert "seed" not in inspect.signature(sim_exam.request).parameters

    # Model carrying a different scene's calibration MUST be accepted (matches live sim).
    install_model(MODEL_A, calibration="some-other-scene-id")
    install_model(MODEL_B, calibration="another-scene-id")
    params = make_params(device, models=(MODEL_A, MODEL_B))
    assert json.loads(json.dumps(params)) == params
    assert params["file"] == scenefile.content(OWN)
    assert [m["id"] for m in params["models"]] == [MODEL_A, MODEL_B]
    assert [m["revision"] for m in params["models"]] == ["rev111111111", "rev111111111"]

    # Unknown model -> KeyError; undownloaded -> Refused; camera mismatch -> ValueError.
    with pytest.raises(KeyError):
        make_params(device, models=("ffffffffffff",))
    install_model("cccccccccccc", downloaded=False)
    with pytest.raises(Refused, match="Download this model first"):
        make_params(device, models=("cccccccccccc",))
    install_model("dddddddddddd", cameras={"missing": [480, 640]})
    with pytest.raises(ValueError, match="needs a camera named 'missing'"):
        make_params(device, models=("dddddddddddd",))
    install_model("eeeeeeeeeeee", cameras={"front": [240, 320]})
    with pytest.raises(ValueError, match="learned from 320x240"):
        make_params(device, models=("eeeeeeeeeeee",))

    for bad in (
        {"models": []},
        {"models": [MODEL_A, MODEL_A]},
        {"models": [MODEL_A, MODEL_B, "cccccccccccc"]},
        {"places": 0},
        {"places": 51},
        {"places": True},
        {"seconds": 0.5},
        {"look_every_s": 50.0},
    ):
        with pytest.raises(ValueError):
            make_params(device, **bad)


# ------------------------------------------------------------------ end-to-end with PolicyClient


def test_two_model_exam_end_to_end_with_real_fake_policy_processes(device, monkeypatch):
    install_model(MODEL_A, dataset="a", steps=1000)
    install_model(MODEL_B, dataset="b", steps=2000)
    params = make_params(device, models=(MODEL_A, MODEL_B), places=2, seconds=1.0, look_every_s=0.5)

    spawned: list[PolicyClient] = []

    def open_fake(entry: dict[str, Any], found: dict[str, Any]) -> RunnableModel:
        client = PolicyClient(fake_command())
        spawned.append(client)
        return RunnableModel(
            id=entry["id"],
            name=entry["name"],
            fps=float(found["fps"]),
            start=found["start"],
            calibration=found["calibration"],
            client=client,
        )

    monkeypatch.setattr(sim_exam, "_open_model", open_fake)
    ctx = Context("abcdef012345")
    result = sim_exam.run(params, ctx)

    assert len(spawned) == 2
    assert all(client.process.poll() is not None for client in spawned), "leftover model process"
    assert result["done"] == 4 and result["total"] == 4
    round_ = evaluation.read(result["round"])
    assert round_.by == "exam" and round_.job == "abcdef012345" and round_.closed_at is not None
    assert round_.answer_ms == 100.0 and len(round_.tries) == 4
    assert [t.n for t in round_.tries] == [0, 1, 2, 3]
    assert all(t.auto is True and t.start_at is not None for t in round_.tries)
    # Must NOT write into tries/<model>.json
    assert policymodels.tries(MODEL_A) == [] and policymodels.tries(MODEL_B) == []


# ------------------------------------------------------------------ revision, cancel, load, crash


def test_changed_revision_refuses_to_run_without_opening_round(device, env):
    install_model(MODEL_A, revision="rev-old-1111")
    params = make_params(device, models=(MODEL_A,))
    install_model(MODEL_A, revision="rev-new-2222")

    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, Context())
    assert exc.value.state == "failed"
    assert str(env) not in str(exc.value)
    assert evaluation.rounds()[0] == []


def test_changed_scene_id_refuses_to_run_without_opening_round(device, env, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,))
    params["scene_id"] = "0000000000000000"
    opened = [False]
    monkeypatch.setattr(sim_exam, "_open_model", lambda *a, **kw: opened.__setitem__(0, True))

    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, Context())
    assert exc.value.state == "failed"
    assert "scene" in str(exc.value).lower() and "changed" in str(exc.value).lower()
    assert str(env) not in str(exc.value)
    assert opened[0] is False
    assert evaluation.rounds()[0] == []


def test_cancel_while_loading_creates_no_round_and_closes_process(device, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,))
    spawned: list[PolicyClient] = []

    def open_fake(entry, found):
        client = PolicyClient(fake_command())
        spawned.append(client)
        return RunnableModel(
            id=entry["id"],
            name=entry["name"],
            fps=30.0,
            start=found["start"],
            calibration=None,
            client=client,
        )

    monkeypatch.setattr(sim_exam, "_open_model", open_fake)
    ctx = Context()
    ctx.asked.set()
    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, ctx)
    assert exc.value.state == "cancelled"
    assert evaluation.rounds()[0] == []
    assert all(c.process.poll() is not None for c in spawned)


def test_model_that_never_loads_gives_up_after_load_s_with_no_round(device, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,))
    closed = [False]

    class StuckLoader:
        def status(self, now: float):
            from armlab.policy import PolicyStatus

            return PolicyStatus("loading")

        def close(self) -> None:
            closed[0] = True

    monkeypatch.setattr(sim_exam, "LOAD_S", 0.12)
    monkeypatch.setattr(
        sim_exam,
        "_open_model",
        lambda entry, found: RunnableModel(
            id=entry["id"],
            name=entry["name"],
            fps=30.0,
            start=found["start"],
            calibration=None,
            client=StuckLoader(),  # type: ignore[arg-type]
        ),
    )
    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, Context())
    assert exc.value.state == "failed" and "load" in str(exc.value).lower()
    assert closed[0] is True
    assert evaluation.rounds()[0] == []


def test_cancel_mid_try_closes_round_and_keeps_only_completed_tries(device, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,), places=3, seconds=1.0, look_every_s=0.5)
    ctx = Context("aaaa11112222")
    closed = [False]

    class ClosingFake(FakeClient):
        def close(self) -> None:
            closed[0] = True

    calls = [0]

    def responder(obs, at):
        calls[0] += 1
        if calls[0] == 4:  # during try 2
            ctx.asked.set()
        return constant_plan(FOLDED, frames=45)

    client = ClosingFake(responder)
    monkeypatch.setattr(
        sim_exam,
        "_open_model",
        lambda entry, found: make_model(client, start=found["start"]),
    )
    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, ctx)
    assert exc.value.state == "cancelled"
    assert closed[0] is True
    [round_] = evaluation.rounds()[0]
    assert round_.closed_at is not None
    assert 1 <= len(round_.tries) < 3
    assert evaluation.report(round_)["left"] > 0


def test_model_crash_closes_round_and_leaves_no_process(device, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,), places=2, seconds=1.0, look_every_s=0.5)
    spawned: list[PolicyClient] = []

    def open_dying(entry, found):
        client = PolicyClient(fake_command("policy_dies"))
        spawned.append(client)
        return RunnableModel(
            id=entry["id"],
            name=entry["name"],
            fps=30.0,
            start=found["start"],
            calibration=None,
            client=client,
        )

    monkeypatch.setattr(sim_exam, "_open_model", open_dying)
    with pytest.raises(Stopped) as exc:
        sim_exam.run(params, Context("bbbb11112222"))
    assert exc.value.state == "failed"
    assert all(c.process.poll() is not None for c in spawned)
    [round_] = evaluation.rounds()[0]
    assert round_.closed_at is not None and len(round_.tries) == 0
    assert evaluation.report(round_)["left"] == 2


# ------------------------------------------------------------------ arm pause, seeds, kill/restart


def test_waits_while_arm_connected_without_marking_model_stuck(device, monkeypatch):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,), places=1, seconds=1.0, look_every_s=0.5)
    connected = [True, True, False]
    monkeypatch.setattr(
        sim_exam, "arm_connected", lambda port: connected.pop(0) if connected else False
    )
    closed = [False]

    class ClosingFake(FakeClient):
        def close(self) -> None:
            closed[0] = True

    client = ClosingFake(lambda obs, at: constant_plan(FOLDED, frames=45))
    monkeypatch.setattr(
        sim_exam, "_open_model", lambda entry, found: make_model(client, start=found["start"])
    )
    ctx = Context("cccc11112222")
    result = sim_exam.run(params, ctx)
    assert result["done"] == 1
    assert sim_exam.CONNECTED in ctx.phases
    assert closed[0] is True


def test_dev_seeds_repeat_and_three_final_exams_never_repeat_seeds(device, monkeypatch):
    install_model(MODEL_A)

    class ClosingFake(FakeClient):
        def close(self) -> None:
            pass

    monkeypatch.setattr(
        sim_exam,
        "_open_model",
        lambda entry, found: make_model(
            ClosingFake(lambda obs, at: constant_plan(FOLDED, frames=45)),
            start=found["start"],
        ),
    )

    dev_params = make_params(device, models=(MODEL_A,), places=2, final=False, seconds=1.0)
    dev1 = evaluation.read(sim_exam.run(dev_params, Context("d00000000001"))["round"])
    dev2 = evaluation.read(sim_exam.run(dev_params, Context("d00000000002"))["round"])
    assert {i.seed for i in dev1.plan} == {i.seed for i in dev2.plan}

    final_params = make_params(device, models=(MODEL_A,), places=50, final=True, seconds=1.0)
    seen: set[int] = set()
    for n in range(3):
        r = evaluation.read(sim_exam.run(final_params, Context(f"f0000000000{n}"))["round"])
        seeds = {i.seed for i in r.plan}
        assert len(seeds) == 50 and min(seeds) >= EXAM_FROM + 1_000_000
        assert not (seen & seeds)
        seen |= seeds
    assert len(seen) == 150

    # Unreadable round file must block a final exam rather than silently skipping it.
    bad_file = evaluation.round_file("999999999999")
    bad_file.write_text("{", encoding="utf-8")
    with pytest.raises(Stopped) as exc:
        sim_exam.run(final_params, Context("f00000000009"))
    assert exc.value.state == "failed"


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL cannot be caught on POSIX")
def test_killed_exam_runner_and_restart_close_round_keeping_finished_tries(device, env):
    install_model(MODEL_A)
    params = make_params(device, models=(MODEL_A,), places=5, seconds=1.0, look_every_s=0.5)
    store = Store()
    record = store.new("sim_exam", None, params)

    # Run real runner subprocess using fake_command via a tiny startup shim whose argv matches
    # runner_identity (" armlab.jobs.runner <id> ") while alive and stops matching once killed.
    shim = (
        f"# armlab.jobs.runner {record['id']} \n"
        "import sys; from armlab.jobs import runner, sim_exam; "
        "from armlab.policy import PolicyClient, RunnableModel, fake_command; "
        "sim_exam.arm_connected = lambda p: False; "
        "sim_exam._open_model = lambda e, f: RunnableModel("
        "id=e['id'], name=e['name'], fps=30.0, start=f['start'], calibration=None, "
        "client=PolicyClient(fake_command())); "
        "sys.exit(runner.main(sys.argv[1:]))"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", shim, record["id"], str(store.folder)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 45
        target_round = None
        while time.monotonic() < deadline:
            assert child.poll() is None, child.stderr.read().decode("utf-8", "replace")
            found = evaluation.rounds()[0]
            if found and len(found[0].tries) >= 1:
                target_round = found[0]
                break
            time.sleep(0.05)
        assert target_round is not None, "exam did not finish its first try in time"
        assert target_round.closed_at is None
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(10)

    # Simulate arm-lab restarting: a fresh JobManager polls and marks the killed job lost.
    fresh_manager = JobManager(Store())
    fresh_manager.poll()
    assert Store().get(record["id"])["state"] == "lost"

    # Both rounds() and direct read() see the round closed, with completed tries preserved.
    closed = evaluation.read(target_round.id)
    assert closed.closed_at is not None
    assert 1 <= len(closed.tries) < 5
    assert evaluation.report(closed)["left"] > 0


# ------------------------------------------------------------------ review fixes


def test_request_uses_live_safety_rejects_non_60hz_and_enforces_50_for_final(device):
    """Codex 1, 4, 12: live safety snapshot, 60 Hz check, final=50 places, 'test' title."""
    from armlab.config import SafetyConfig

    install_model(MODEL_A)
    safety = SafetyConfig(policy_max_speed=30.0, joint_margin_deg=10.0)
    params = make_params(device, models=(MODEL_A,), safety=safety)
    assert params["max_speed"] == 30.0
    assert params["joint_margin_deg"] == 10.0
    assert params["title"] == "desk · test"

    # Non-60 Hz device is rejected with a clear message.
    slow_dev = device.model_copy(update={"loop": device.loop.model_copy(update={"teleop_hz": 50})})
    with pytest.raises(ValueError, match="teleop_hz"):
        make_params(slow_dev, models=(MODEL_A,), safety=safety)

    # Final test must always be 50 places.
    with pytest.raises(ValueError, match="50"):
        make_params(device, models=(MODEL_A,), final=True, places=10, safety=safety)
    final_p = make_params(device, models=(MODEL_A,), final=True, places=50, safety=safety)
    assert final_p["title"] == "desk · final test"


def test_exam_close_error_still_closes_all_model_processes(device, monkeypatch):
    """Codex 9: if exam.close() raises, every model process is still closed."""
    from armlab.sim.exam import Exam

    install_model(MODEL_A)
    install_model(MODEL_B)
    params = make_params(device, models=(MODEL_A, MODEL_B), places=1, seconds=1.0)
    closed: list[str] = []

    class TrackingFake(FakeClient):
        def __init__(self, mid: str) -> None:
            super().__init__(lambda obs, at: constant_plan(FOLDED, frames=45))
            self.mid = mid

        def close(self) -> None:
            closed.append(self.mid)

    monkeypatch.setattr(
        sim_exam,
        "_open_model",
        lambda entry, found: make_model(TrackingFake(entry["id"]), start=found["start"]),
    )
    monkeypatch.setattr(Exam, "close", lambda self: (_ for _ in ()).throw(RuntimeError("gl boom")))
    res = sim_exam.run(params, Context("e00000000001"))
    assert res["done"] == 2
    assert set(closed) == {MODEL_A, MODEL_B}


def test_run_writes_safety_start_area_and_training_exam_seeds_into_round(device, monkeypatch):
    """Codex 1, 2, 3: round persists safety settings, start_area, and training_exam_seeds."""
    from armlab.config import SafetyConfig

    install_model(MODEL_A)
    safety = SafetyConfig(policy_max_speed=45.0, joint_margin_deg=8.0)
    params = make_params(
        device,
        models=(MODEL_A,),
        places=1,
        seconds=1.0,
        safety=safety,
        training_exam_seeds={MODEL_A: 3},
    )

    class ClosingFake(FakeClient):
        def close(self) -> None:
            pass

    monkeypatch.setattr(
        sim_exam,
        "_open_model",
        lambda entry, found: make_model(
            ClosingFake(lambda obs, at: constant_plan(FOLDED, frames=45)),
            start=found["start"],
        ),
    )
    res = sim_exam.run(params, Context("e00000000002"))
    round_ = evaluation.read(res["round"])
    assert round_.max_speed == 45.0
    assert round_.joint_margin_deg == 8.0
    assert round_.start_area is not None
    assert round_.training_exam_seeds == {MODEL_A: 3}

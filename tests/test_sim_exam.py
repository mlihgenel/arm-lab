"""Automatic simulation exam: steady clock, shared free places, replay pass, and failure why."""

from __future__ import annotations

import contextlib
import copy
import inspect
import threading
import time
from typing import Any

import numpy as np
import pytest

pytest.importorskip("mujoco")

from armlab.assistant.scenes import EXAMPLE  # noqa: E402
from armlab.config import CameraConfig  # noqa: E402
from armlab.hw.base import JOINTS, Positions  # noqa: E402
from armlab.policy import Plan, PolicyRun, PolicyStatus, RunnableModel  # noqa: E402
from armlab.sim import exam as exam_module  # noqa: E402
from armlab.sim import generate, scenebuild, scenefile  # noqa: E402
from armlab.sim.scene import EXAM_FROM  # noqa: E402

SMALL = (64, 48)
CUBE_TRAY = scenefile.validate(copy.deepcopy(EXAMPLE))
CAMERAS = {
    "front": CameraConfig(type="sim", path="sim://gripper", width=SMALL[0], height=SMALL[1], fps=30)
}
FOLDED: Positions = dict(generate.START)
OTHER: Positions = {**generate.START, "shoulder_pan": -25.0, "wrist_roll": -10.0}


def make_exam(
    file: scenefile.SceneFile | None = CUBE_TRAY,
    *,
    scene: str = "mine",
    cameras: dict[str, CameraConfig] | None = None,
    between: Any = lambda: None,
    **more: Any,
) -> exam_module.Exam:
    options = {
        "scene": scene,
        "file": file,
        "cameras": CAMERAS if cameras is None else cameras,
        "gripper_turn": 0,
        "max_speed": 150.0,
        "max_relative_target": 10.0,
        "joint_margin_deg": 3.0,
        "between": between,
        **more,
    }
    return exam_module.Exam(**options)


class FakeClient:
    """In-memory stand-in for PolicyClient with configurable real-clock answer delay or hang."""

    def __init__(
        self,
        responder: Any,
        *,
        delay: float = 0.0,
        hang: bool = False,
        stuck_s: float = 10.0,
        cameras: dict[str, tuple[int, int]] | None = None,
    ) -> None:
        self._responder = responder
        self._delay = delay
        self._hang = hang
        self._stuck_s = stuck_s
        self._lock = threading.Lock()
        self._status = PolicyStatus("ready", None, "cpu", dict(cameras or {}))
        self._asked: tuple[int, float, float] | None = None
        self._next_id = 0
        self._wanted = 0
        self._plan: Plan | None = None
        self.asked_at: list[float] = []
        self.forget_calls = 0

    def ask(self, observation: dict[str, Any], at: float) -> bool:
        with self._lock:
            if self._status.state != "ready" or self._asked is not None:
                return False
            self._next_id += 1
            number = self._next_id
            self._asked = (number, at, time.perf_counter())
            self.asked_at.append(at)
        if self._hang:
            return True

        def finish() -> None:
            if self._delay > 0:
                time.sleep(self._delay)
            actions = np.asarray(self._responder(observation, at), dtype=float)
            with self._lock:
                if self._asked is None or self._asked[0] != number:
                    return
                self._asked = None
                if self._status.state != "ready":
                    return
                if number >= self._wanted:
                    self._plan = Plan(at, actions)

        if self._delay > 0:
            threading.Thread(target=finish, daemon=True).start()
        else:
            finish()
        return True

    def take(self) -> Plan | None:
        with self._lock:
            plan, self._plan = self._plan, None
            return plan

    @property
    def waiting(self) -> bool:
        with self._lock:
            return self._asked is not None

    def forget(self) -> None:
        with self._lock:
            self._wanted = self._next_id + 1
            self._plan = None
            self.forget_calls += 1

    def status(self, now: float) -> PolicyStatus:
        with self._lock:
            if self._asked is not None and now - self._asked[2] > self._stuck_s:
                self._status = PolicyStatus(
                    "failed", f"the model did not answer for {self._stuck_s:g} seconds"
                )
                self._plan = None
            return self._status


def make_model(
    client: FakeClient, *, start: Positions = FOLDED, fps: float = 30.0
) -> RunnableModel:
    return RunnableModel(
        id="a" * 12,
        name="fake-model",
        fps=fps,
        start=dict(start),
        calibration=None,
        client=client,  # type: ignore[arg-type]
    )


def constant_plan(pose: Positions, frames: int = 90) -> np.ndarray:
    row = [pose[j] for j in JOINTS]
    return np.tile(row, (frames, 1))


# ------------------------------------------------------------------ clock and why


def test_the_live_run_keeps_its_clock() -> None:
    assert inspect.signature(PolicyRun).parameters["clock"].default is time.perf_counter


@pytest.mark.parametrize(
    "seen, expected",
    [
        (exam_module.Watched(moved=0.004, raised=0.0, beside=0.2), "reach"),
        (exam_module.Watched(moved=0.004, raised=0.09, beside=0.2), "drop"),
        (exam_module.Watched(moved=0.06, raised=0.01, beside=0.2), "grip"),
        (exam_module.Watched(moved=0.15, raised=0.09, beside=0.03), "miss"),
    ],
)
def test_why(seen: exam_module.Watched, expected: str) -> None:
    assert exam_module.why(seen) == expected


# ------------------------------------------------------------------ steady clock & isolation


def test_the_same_goals_however_slow_the_model_is() -> None:
    def responder(obs: dict[str, Any], at: float) -> np.ndarray:
        target = {**FOLDED, "shoulder_pan": FOLDED["shoulder_pan"] + 15.0}
        start_row = np.array([obs[f"{j}.pos"] for j in JOINTS], dtype=float)
        end_row = np.array([target[j] for j in JOINTS], dtype=float)
        return np.linspace(start_row, end_row, 45)

    def run_with(delay: float):
        sent: list[Positions] = []
        client = FakeClient(responder, delay=delay)
        with contextlib.closing(make_exam()) as ex:
            orig_send = ex._send

            def spy_send(goal: Positions, here: Positions) -> Positions:
                given = orig_send(goal, here)
                sent.append(dict(given))
                return given

            ex._send = spy_send  # type: ignore[method-assign]
            res = ex.run(make_model(client), seed=EXAM_FROM, seconds=1.2, look_every_s=0.5)
        return client.asked_at, sent, res

    fast_at, fast_sent, fast_res = run_with(0.0)
    slow_at, slow_sent, slow_res = run_with(0.15)
    assert fast_at == slow_at
    assert fast_sent == slow_sent
    assert (fast_res.worked, fast_res.why, fast_res.seconds) == (
        slow_res.worked,
        slow_res.why,
        slow_res.seconds,
    )


def test_nothing_of_the_last_try_reaches_the_next() -> None:
    def responder(obs: dict[str, Any], at: float) -> np.ndarray:
        target = {**FOLDED, "shoulder_pan": FOLDED["shoulder_pan"] + 12.0}
        return constant_plan(target, frames=45)

    client = FakeClient(responder, delay=0.05)
    model = make_model(client)
    with contextlib.closing(make_exam()) as ex:
        first = ex.run(model, seed=EXAM_FROM, seconds=1.0, look_every_s=0.6)
        assert client.forget_calls >= 1
        ex.run(model, seed=EXAM_FROM + 1, seconds=1.0, look_every_s=0.6)
        again = ex.run(model, seed=EXAM_FROM, seconds=1.0, look_every_s=0.6)
    assert client.forget_calls >= 3
    assert (first.worked, first.why, first.start_at, first.seconds) == (
        again.worked,
        again.why,
        again.start_at,
        again.seconds,
    )


def test_a_model_that_hangs_is_given_up_by_the_real_clock() -> None:
    client = FakeClient(lambda obs, at: constant_plan(FOLDED), hang=True, stuck_s=0.15)
    started = time.perf_counter()
    with contextlib.closing(make_exam()) as ex:
        with pytest.raises(exam_module.ModelFailed, match="did not answer"):
            ex.run(make_model(client), seed=EXAM_FROM, seconds=5.0, look_every_s=1.0)
    assert time.perf_counter() - started < 1.5
    assert client.forget_calls >= 1


def test_between_cancels_while_waiting_for_model() -> None:
    class StopNow(Exception):
        pass

    started = time.perf_counter()

    def cancel_soon() -> None:
        if time.perf_counter() - started >= 0.08:
            raise StopNow()

    client = FakeClient(lambda obs, at: constant_plan(FOLDED), hang=True, stuck_s=10.0)
    with contextlib.closing(make_exam(between=cancel_soon)) as ex:
        with pytest.raises(StopNow):
            ex.run(make_model(client), seed=EXAM_FROM, seconds=5.0, look_every_s=1.0)
    assert time.perf_counter() - started < 1.0


def test_missing_or_wrong_camera_is_refused() -> None:
    missing = FakeClient(lambda obs, at: constant_plan(FOLDED), cameras={"wrist": (48, 64)})
    wrong_size = FakeClient(lambda obs, at: constant_plan(FOLDED), cameras={"front": (120, 160)})
    with contextlib.closing(make_exam()) as ex:
        with pytest.raises(ValueError, match="needs a camera named 'wrist'"):
            ex.run(make_model(missing), seed=EXAM_FROM, seconds=1.0, look_every_s=0.5)
        with pytest.raises(ValueError, match="gives 64x48, and the model learned from 160x120"):
            ex.run(make_model(wrong_size), seed=EXAM_FROM, seconds=1.0, look_every_s=0.5)


# ------------------------------------------------------------------ shared places & replay


def test_a_place_must_be_free_for_every_model() -> None:
    seeds = [EXAM_FROM + i for i in range(10)]
    # Find an arm pose that touches the cube at base_places[2] but leaves [0], [1], [3] free.
    with contextlib.closing(make_exam()) as ex:
        base_places = ex.places([FOLDED], seeds, 4)
        blocked_seed = base_places[2]
        keep = (base_places[0], base_places[1], base_places[3])
        tx, ty, _ = scenebuild.places(CUBE_TRAY, blocked_seed)["cube"]
        blocker: Positions | None = None
        for pan in range(-40, 41, 5):
            for lift in (20, 35, 50, 65):
                for elbow in (-20, 0, 20, 40):
                    cand = {
                        "shoulder_pan": float(pan),
                        "shoulder_lift": float(lift),
                        "elbow_flex": float(elbow),
                        "wrist_flex": 60.0,
                        "wrist_roll": 0.0,
                        "gripper": 0.0,
                    }
                    if not ex._is_free(cand, blocked_seed) and all(
                        ex._is_free(cand, s) for s in keep
                    ):
                        blocker = cand
                        break
                if blocker is not None:
                    break
            if blocker is not None:
                break
        assert blocker is not None, f"could not find pose blocking ({tx:.3f}, {ty:.3f})"
        chosen = ex.places([FOLDED, blocker], seeds, 3)
        assert chosen == list(keep)


def test_both_models_begin_with_the_object_in_the_same_pose() -> None:
    with contextlib.closing(make_exam()) as ex:
        [seed] = ex.places([FOLDED, OTHER], [EXAM_FROM + i for i in range(10)], 1)
        one = ex.begun(FOLDED, seed)
        two = ex.begun(OTHER, seed)
    assert np.allclose(one.object, two.object, atol=1e-4)


@pytest.fixture(scope="module")
def sample_take():
    with contextlib.closing(
        generate.Generator(scene="mine", file=CUBE_TRAY, variation="place", size=SMALL)
    ) as maker:
        return maker.take(5)


def _replaying_model(actions: np.ndarray, start_row: np.ndarray) -> RunnableModel:
    start = dict(zip(JOINTS, map(float, start_row), strict=True))

    def responder(obs: dict[str, Any], at: float) -> np.ndarray:
        idx = max(0, min(len(actions) - 2, round(at * generate.RECORD_HZ)))
        chunk = actions[idx:]
        if len(chunk) < 2:
            chunk = np.vstack([actions[-1], actions[-1]])
        return chunk

    return make_model(FakeClient(responder), start=start, fps=float(generate.RECORD_HZ))


def test_a_model_that_replays_a_generated_episode_passes(sample_take) -> None:
    model = _replaying_model(sample_take.actions, sample_take.states[0])
    duration = len(sample_take.actions) / generate.RECORD_HZ + 1.0
    with contextlib.closing(make_exam()) as ex:
        res = ex.run(model, seed=sample_take.place, seconds=duration, look_every_s=2.8)
    assert res.worked is True
    assert res.why is None
    assert res.auto is True
    assert res.end == "time"
    assert res.seed == sample_take.place
    assert res.start_at == pytest.approx(sample_take.start_at, abs=0.003)


def test_an_object_that_falls_out_again_did_not_work(sample_take) -> None:
    model = _replaying_model(sample_take.actions, sample_take.states[0])
    duration = len(sample_take.actions) / generate.RECORD_HZ + 1.0
    knocked = [False]
    with contextlib.closing(make_exam()) as ex:
        orig_step = ex._step_physics

        def knock_out_near_end(moved: float, raised: float, start_xyz: np.ndarray):
            done, moved, raised = orig_step(moved, raised, start_xyz)
            if done and not knocked[0]:
                # Once the cube has been inside the container, knock it back outside onto the table.
                ex.data.qpos[ex._target_qpos : ex._target_qpos + 3] = [0.22, -0.05, 0.02]
                ex.data.qvel[ex._target_qvel : ex._target_qvel + 6] = 0.0
                knocked[0] = True
            return done, moved, raised

        ex._step_physics = knock_out_near_end  # type: ignore[method-assign]
        res = ex.run(model, seed=sample_take.place, seconds=duration, look_every_s=2.8)
    assert knocked[0] is True
    assert res.worked is False
    assert res.why in ("miss", "drop")


# ------------------------------------------------------------------ review fixes


def test_begun_keeps_physics_clock_for_actuator_delay() -> None:
    """Codex 6: begun must not rewind d.time to 0.0; actuator delay history must stay intact."""
    import mujoco

    with contextlib.closing(make_exam()) as ex:
        ex.begun(FOLDED, EXAM_FROM)
        # Construct reference independently, with an uninterrupted clock and actuator history.
        from armlab.motion import clip
        from armlab.sim import scene

        ref = mujoco.MjData(ex.model)
        probe = mujoco.MjData(ex.model)
        start, _ = clip(FOLDED, ex.limits)
        ref.qpos[ex._qpos] = ex._to_radians(start)
        scene.rise_from_table(ex.model, ref, ex._box._arm, exam_module.SETTLE_S)
        scene.hold(ex.model, ref)
        mujoco.mj_forward(ex.model, ref)
        assert ex.setup.reset(ex.model, ref, probe, EXAM_FROM) == EXAM_FROM
        scene.hold(ex.model, ref)
        mujoco.mj_forward(ex.model, ref)
        mujoco.mj_step(ex.model, ref, nstep=round(exam_module.SETTLE_S / ex.model.opt.timestep))
        # Re-step both identically: 0.1 s hold then +0.2 rad step on shoulder_pan.
        pan_joint = int(ex.model.joint("shoulder_pan").qposadr[0])
        pan_act = int(ex.model.actuator("shoulder_pan").id)
        for step in range(80):
            if step == 20:
                ex.data.ctrl[pan_act] += 0.2
                ref.ctrl[pan_act] += 0.2
            mujoco.mj_step(ex.model, ex.data)
            mujoco.mj_step(ex.model, ref)
            assert ex.data.qpos[pan_joint] == pytest.approx(ref.qpos[pan_joint], abs=1e-12)
        assert ex.data.time == pytest.approx(ref.time, abs=1e-12)


def test_begun_error_does_not_leak_seed() -> None:
    """Codex 5: Exam.begun error message must not contain the raw exam seed."""
    with contextlib.closing(make_exam()) as ex:
        # Place the gripper right on the cube start pose so the seed is blocked.
        [good] = ex.places([FOLDED], [EXAM_FROM + i for i in range(10)], 1)
        blocker = None
        for pan in range(-40, 41, 5):
            for lift in (20, 35, 50, 65):
                for elbow in (-20, 0, 20, 40):
                    cand = {
                        "shoulder_pan": float(pan),
                        "shoulder_lift": float(lift),
                        "elbow_flex": float(elbow),
                        "wrist_flex": 60.0,
                        "wrist_roll": 0.0,
                        "gripper": 0.0,
                    }
                    if not ex._is_free(cand, good):
                        blocker = cand
                        break
                if blocker is not None:
                    break
            if blocker is not None:
                break
        assert blocker is not None
        with pytest.raises(ValueError) as exc:
            ex.begun(blocker, good)
        assert str(good) not in str(exc.value)


def test_beside_uses_real_container_inner_bottom() -> None:
    """Item 14: _beside lower z bound is the container's inner bottom, not 0 / bz."""
    # User scene: tray inner bottom is scenebuild.BOTTOM (0.006 m).
    with contextlib.closing(make_exam(file=CUBE_TRAY, scene="mine")) as ex:
        into = ex._box._into
        ex.data.qpos[ex._target_qpos : ex._target_qpos + 3] = [into.at[0], into.at[1], 0.0]
        assert ex._beside() == pytest.approx(scenebuild.BOTTOM, abs=1e-5)

    # Built-in cube scene: bin inner bottom is bz + bottom_thickness (0.006 m).
    with contextlib.closing(make_exam(file=None, scene="cube")) as ex:
        bx, by, bz = ex._box._container_pos
        ex.data.qpos[ex._target_qpos : ex._target_qpos + 3] = [bx, by, bz]
        assert ex._beside() == pytest.approx(ex._box._bottom_thickness, abs=1e-5)


def test_steady_continues_when_answer_arrives_during_long_pause() -> None:
    """Codex 8 regression: if real clock advances > STUCK_S during between(), an answer arriving
    during the pause is still picked up and the try continues."""
    wall = [0.0]
    sim_t = [0.0]
    delivered = [False]

    class PausingClient:
        def __init__(self) -> None:
            self._asked_at: float | None = None
            self._plan: Plan | None = None
            self._status = PolicyStatus("ready", None, "cpu", {})

        def ask(self, obs: dict[str, Any], at: float) -> bool:
            self._asked_at = wall[0]
            return True

        def deliver(self, at: float) -> None:
            self._asked_at = None
            self._plan = Plan(at, constant_plan(FOLDED, frames=10))

        def take(self) -> Plan | None:
            plan, self._plan = self._plan, None
            return plan

        @property
        def waiting(self) -> bool:
            return self._asked_at is not None

        def status(self, now: float) -> PolicyStatus:
            if self._asked_at is not None and now - self._asked_at > 10.0:
                self._status = PolicyStatus("failed", "stuck")
            return self._status

        def forget(self) -> None:
            self._asked_at = None
            self._plan = None

    client = PausingClient()

    def between() -> None:
        if not delivered[0] and client.waiting:
            wall[0] += 12.0  # > STUCK_S pause while an arm is connected
            client.deliver(0.0)  # model finishes computing during the pause
            delivered[0] = True

    steady = exam_module.Steady(
        client,  # type: ignore[arg-type]
        clock=lambda: sim_t[0],
        between=between,
        answer_s=0.1,
        real_clock=lambda: wall[0],
    )
    assert steady.ask({}, 0.0)
    sim_t[0] = 0.1
    plan = steady.take()
    assert plan is not None
    assert steady.status(sim_t[0]).state == "ready"


@pytest.mark.parametrize(("aside", "seen"), [(0.0, True), (-2.0, False)])
def test_a_try_says_whether_the_first_picture_showed_the_object(aside: float, seen: bool) -> None:
    client = FakeClient(
        lambda obs, at: [[FOLDED[j] for j in JOINTS]] * 30, cameras={"front": (48, 64)}
    )
    with make_exam() as ex:
        place = next(s for s in range(EXAM_FROM, EXAM_FROM + 40) if _shows(ex, s))
        begun = ex.begun

        def moved(start: Positions, seed: int) -> exam_module.Begun:
            found = begun(start, seed)
            ex.data.qpos[ex._target_qpos] += aside
            return found

        ex.begun = moved  # type: ignore[method-assign]
        res = ex.run(make_model(client), seed=place, seconds=0.2, look_every_s=0.5)
        assert res.seen_at_start is seen
        # the pictures for the model are ordinary ones again
        assert ex._observe()["front"].std() > 2


def _shows(ex: exam_module.Exam, seed: int) -> bool:
    if not ex._is_free(FOLDED, seed):
        return False
    ex.begun(FOLDED, seed)
    return ex.shows_target(["front"])

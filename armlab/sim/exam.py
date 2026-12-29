"""Automatic simulation exam: run a trained model on fixed places under a steady virtual clock.

Two clocks are kept strictly apart:
- The virtual clock advances only with MuJoCo physics ticks; ``PolicyRun``, ``ask(at=...)`` and
  ``ANSWER_S`` all use it, so slower hardware gets the same goals as faster hardware.
- The real clock (``time.perf_counter``) is only for loading timeouts and detecting a hung model
  via ``PolicyClient.status(time.perf_counter())``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any, NamedTuple

import mujoco
import numpy as np

from armlab.config import CameraConfig
from armlab.evaluation import TryResult, Why
from armlab.hw.base import JOINTS, Positions
from armlab.jobs.sim_exam import LOAD_S
from armlab.motion import clip
from armlab.policy import Plan, PolicyClient, PolicyRun, PolicyStatus, RunnableModel
from armlab.sim import renderer as _renderer
from armlab.sim import scene as _scene
from armlab.sim import scenebuild, units
from armlab.sim.generate import MIN_TARGET_SHARE, bound_goal
from armlab.sim.scenefile import SceneFile

__all__ = [
    "ANSWER_S",
    "LOAD_S",
    "REST_S",
    "Begun",
    "Exam",
    "ModelFailed",
    "Steady",
    "Watched",
    "why",
]

ANSWER_S = 0.1  # simulated answer delay
REST_S = 1.0  # simulated, after the time is over; then the scene says whether it worked
CONTROL_HZ = 60
SETTLE_S = 0.5  # simulated settling after placing arm and objects
POLL_S = 0.005  # real sleep while waiting for a model answer

REACH_M = 0.01  # moved less than 1 cm (and not lifted) -> reach
LIFT_M = 0.05  # raised less than 5 cm -> reach or grip; >= 5 cm -> miss or drop
BESIDE_M = 0.05  # within 5 cm of the inside of the container -> miss, else drop


class ModelFailed(RuntimeError):
    """The model process stopped, hung, or failed to answer during an exam try."""


class Begun(NamedTuple):
    """Arm joints and target 7-value pose right after placing a seed."""

    joints: Positions
    object: np.ndarray


class Watched(NamedTuple):
    """What the target did over the course of a try."""

    moved: float  # farthest from its start on the table, metres
    raised: float  # highest above its start
    beside: float  # at the end: from the inside of the container, 0 = in it


def why(seen: Watched) -> Why:
    """Classify an unsuccessful try from the simulated motion of the target."""
    if seen.raised < LIFT_M:
        return "reach" if seen.moved < REACH_M else "grip"
    return "miss" if seen.beside < BESIDE_M else "drop"


class Steady:
    """A model whose answers always take ``answer_s``: the simulation waits for them."""

    def __init__(
        self,
        client: PolicyClient,
        clock: Callable[[], float],
        between: Callable[[], None],
        answer_s: float = ANSWER_S,
        *,
        real_clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._client = client
        self._clock = clock
        self._between = between
        self._answer_s = answer_s
        self._real_clock = real_clock
        self._due: float | None = None

    def status(self, now: float) -> PolicyStatus:
        """Always judge stuckness by the real wall clock, never the simulated ``now``."""
        del now
        return self._client.status(self._real_clock())

    def ask(self, observation: dict[str, Any], at: float) -> bool:
        if self._due is not None:
            return False
        if not self._client.ask(observation, at):
            return False
        self._due = at + self._answer_s
        return True

    def take(self) -> Plan | None:
        if self._due is None:
            return None
        if self._clock() + 1e-9 < self._due:
            return None
        while True:
            self._between()
            plan = self._client.take()
            if plan is not None:
                self._due = None
                return plan
            st = self._client.status(self._real_clock())
            if st.state != "ready":
                self._due = None
                return None
            if not self._client.waiting:
                plan = self._client.take()
                self._due = None
                return plan
            time.sleep(POLL_S)

    @property
    def waiting(self) -> bool:
        return self._due is not None

    def forget(self) -> None:
        """Discard any in-flight answer and wait for it to drain so the next try starts clean."""
        self._due = None
        self._client.forget()
        while self._client.waiting:
            self._between()
            if self._client.status(self._real_clock()).state != "ready":
                break
            time.sleep(POLL_S)
        self._client.forget()


class Exam:
    """In-process MuJoCo simulation for automatic model exams (no variation, live look)."""

    def __init__(
        self,
        *,
        scene: str,
        file: SceneFile | None,
        cameras: dict[str, CameraConfig],
        gripper_turn: int,
        max_speed: float,
        max_relative_target: float | None,
        joint_margin_deg: float,
        between: Callable[[], None] = lambda: None,
    ) -> None:
        self.scene = scene
        self.file = file
        self.cameras = dict(cameras)
        self.gripper_turn = gripper_turn
        self.max_speed = max_speed
        self._max_step = max_relative_target
        self._margin = joint_margin_deg
        self.between = between

        self.setup = scenebuild.setup(scene, file)
        for name, cfg in self.cameras.items():
            if cfg.path not in self.setup.cameras:
                raise ValueError(f"camera {name!r}: unknown simulated source {cfg.path!r}")
        max_w = max((cfg.width for cfg in self.cameras.values()), default=640)
        max_h = max((cfg.height for cfg in self.cameras.values()), default=480)

        xml = self.setup.xml(0, max_w, max_h)
        self.model = m = mujoco.MjModel.from_xml_string(xml)
        _scene.turn_gripper(m, m.body("gripper").quat.copy(), gripper_turn)
        self.data = mujoco.MjData(m)
        self._probe = mujoco.MjData(m)
        self._drawn = mujoco.MjData(m)

        self._radians = _scene.joint_limits(m)
        self.limits = units.limits_to_arm_units(self._radians, joint_margin_deg)
        self._hard = units.limits_to_arm_units(self._radians, 0.0)
        self._qpos = np.array([m.joint(j).qposadr[0] for j in JOINTS])
        self._motor = np.array([m.actuator(j).id for j in JOINTS])
        if file is None:
            spec = _scene._scene_spec(scene)
            joint = m.joint(spec.joint_name)
        else:
            joint = m.joint(scenebuild.item(file.task.put))
        self._target_qpos = int(joint.qposadr[0])
        self._target_qvel = int(joint.dofadr[0])
        self._is_target = m.geom_bodyid == m.jnt_bodyid[joint.id]
        self._box = self.setup.success(m)
        self._risen: dict[tuple[float, ...], np.ndarray] = {}  # by start pose
        self._renderers: dict[tuple[int, int], mujoco.Renderer] = {}

    def close(self) -> None:
        renderers = list(self._renderers.values())
        self._renderers.clear()
        for renderer in renderers:
            renderer.close()

    def __enter__(self) -> Exam:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ placing

    def _joints(self) -> Positions:
        here = dict(zip(JOINTS, self.data.qpos[self._qpos].tolist(), strict=True))
        return units.radians_to_positions(here, self._radians)

    def _to_radians(self, positions: Positions) -> list[float]:
        return [units.to_radians(j, positions[j], self._radians[j]) for j in JOINTS]

    def _start(self, start: Positions) -> None:
        """Only the arm, where the model wants to begin, but not in the table."""
        m, d = self.model, self.data
        clipped, _ = clip(start, self.limits)
        key = tuple(clipped[j] for j in JOINTS)
        mujoco.mj_resetData(m, d)
        if key not in self._risen:
            d.qpos[self._qpos] = self._to_radians(clipped)
            _scene.rise_from_table(m, d, self._box._arm, SETTLE_S)
            self._risen[key] = d.qpos[self._qpos].copy()
            mujoco.mj_resetData(m, d)
        d.qpos[self._qpos] = self._risen[key]
        _scene.hold(m, d)
        mujoco.mj_forward(m, d)

    def _is_free(self, start: Positions, seed: int) -> bool:
        self._start(start)
        return self.setup.reset(self.model, self.data, self._probe, seed) == seed

    def places(self, starts: list[Positions], seeds: Iterable[int], count: int) -> list[int]:
        """Choose ``count`` seeds whose place is free for every model's start pose."""
        if count < 0:
            raise ValueError("count must not be negative")
        chosen: list[int] = []
        for seed in seeds:
            self.between()
            if all(self._is_free(start, seed) for start in starts):
                chosen.append(seed)
                if len(chosen) == count:
                    return chosen
        raise ValueError(f"only {len(chosen)} of {count} free places were found")

    def begun(self, start: Positions, seed: int) -> Begun:
        """Reset to ``start`` and ``seed`` cleanly and settle; return arm joints and target pose."""
        m, d = self.model, self.data
        self._start(start)
        used = self.setup.reset(m, d, self._probe, seed)
        if used != seed:
            raise ValueError("the place is not free for the model's start pose")
        _scene.hold(m, d)
        mujoco.mj_forward(m, d)
        mujoco.mj_step(m, d, nstep=round(SETTLE_S / m.opt.timestep))
        self._box.reset()
        return Begun(
            joints=self._joints(),
            object=d.qpos[self._target_qpos : self._target_qpos + 7].copy(),
        )

    # ------------------------------------------------------------------ rendering & physics

    def draw(self, pose: np.ndarray, *, camera: str, size: tuple[int, int]) -> np.ndarray:
        if size not in self._renderers:
            self._renderers[size] = _renderer(self.model, *size)
        renderer = self._renderers[size]
        self._drawn.qpos[:] = pose
        mujoco.mj_forward(self.model, self._drawn)
        renderer.update_scene(self._drawn, camera=camera)
        return np.ascontiguousarray(renderer.render(), dtype=np.uint8)

    def shows_target(self, names: Iterable[str]) -> bool:
        """Whether one of these cameras has the target in its picture now."""
        for name in names:
            cfg = self.cameras[name]
            camera, size = self.setup.cameras[cfg.path], (cfg.width, cfg.height)
            self.draw(self.data.qpos, camera=camera, size=size)
            renderer = self._renderers[size]
            renderer.enable_segmentation_rendering()
            try:
                renderer.update_scene(self._drawn, camera=camera)
                seen = renderer.render()
            finally:
                renderer.disable_segmentation_rendering()
            geoms = seen[..., 0][seen[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM)]
            if self._is_target[geoms].sum() >= MIN_TARGET_SHARE * size[0] * size[1]:
                return True
        return False

    def _observe(self) -> dict[str, Any]:
        obs: dict[str, Any] = {f"{j}.pos": v for j, v in self._joints().items()}
        pose = self.data.qpos
        for name, cfg in self.cameras.items():
            cam_name = self.setup.cameras[cfg.path]
            obs[name] = self.draw(pose, camera=cam_name, size=(cfg.width, cfg.height))
        return obs

    def _check_cameras(self, required: dict[str, tuple[int, int]]) -> None:
        """Match ``policymodels.device_problems`` messages for missing or mismatched cameras."""
        for name, (height, width) in required.items():
            camera = self.cameras.get(name)
            if camera is None:
                raise ValueError(f"The model needs a camera named {name!r}")
            if (camera.width, camera.height) != (width, height):
                raise ValueError(
                    f"Camera {name!r} gives {camera.width}x{camera.height}, and the model learned "
                    f"from {width}x{height}"
                )

    def _send(self, goal: Positions, here: Positions) -> Positions:
        sent = bound_goal(goal, here, self.limits, self._hard, self._max_step)
        self.data.ctrl[self._motor] = self._to_radians(sent)
        return sent

    def _step_physics(
        self, moved: float, raised: float, start_xyz: np.ndarray
    ) -> tuple[bool, float, float]:
        m, d = self.model, self.data
        mujoco.mj_step(m, d)
        if _scene.is_broken(d):
            raise _scene.Unstable
        done = self._box.update(d)
        pos = d.qpos[self._target_qpos : self._target_qpos + 3]
        dist = math.dist(pos.tolist(), start_xyz.tolist())
        if dist > moved:
            moved = dist
        lift = float(pos[2] - start_xyz[2])
        if lift > raised:
            raised = lift
        return done, moved, raised

    def _beside(self) -> float:
        """Distance in metres from the target's center to the inside of its container."""
        x, y, z = self.data.qpos[self._target_qpos : self._target_qpos + 3].tolist()
        if self.file is None:
            bx, by, bz = self._box._container_pos
            hx, hy = self._box._container_inner[0] / 2, self._box._container_inner[1] / 2
            z_lo = bz + self._box._bottom_thickness
            z_hi = z_lo + self._box._wall_height
            dx = max(0.0, abs(x - bx) - hx)
            dy = max(0.0, abs(y - by) - hy)
            dz = max(0.0, z_lo - z, z - z_hi)
            return math.hypot(dx, dy, dz)
        into = self._box._into
        [(along, across)] = scenebuild._turned(
            [(x - into.at[0], y - into.at[1])], 0.0, 0.0, -into.turn
        )
        hx, hy = into.inner[0] / 2, into.inner[1] / 2
        if into.shape == "cup":
            d_xy = max(0.0, math.hypot(along, across) - hx)
        else:
            d_xy = math.hypot(max(0.0, abs(along) - hx), max(0.0, abs(across) - hy))
        z_lo = scenebuild.BOTTOM
        z_hi = z_lo + into.height
        dz = max(0.0, z_lo - z, z - z_hi)
        return math.hypot(d_xy, dz)

    # ------------------------------------------------------------------ one try

    def run(
        self,
        model: RunnableModel,
        seed: int,
        *,
        seconds: float,
        look_every_s: float,
        answer_s: float = ANSWER_S,
    ) -> TryResult:
        """Run one try for ``model`` at ``seed`` and return its ``TryResult``."""
        status = model.client.status(time.perf_counter())
        if status.state != "ready":
            raise ModelFailed(f"The model is not ready: {status.message or status.state}.")
        self._check_cameras(status.cameras)

        started = self.begun(model.start, seed)
        seen_at_start = self.shows_target(status.cameras or self.cameras)
        start_xyz = started.object[:3].copy()
        start_at = (round(float(start_xyz[0]), 4), round(float(start_xyz[1]), 4))

        sim_now = 0.0

        def sim_clock() -> float:
            return sim_now

        steady = Steady(model.client, sim_clock, self.between, answer_s=answer_s)
        steady_model = replace(model, client=steady)  # type: ignore[arg-type]
        run = PolicyRun(
            steady_model,
            seconds=seconds,
            look_every_s=look_every_s,
            max_speed=self.max_speed,
            position=started.joints,
            now=sim_now,
            scene_seed=seed,
            clock=sim_clock,
        )

        m, d = self.model, self.data
        dt = float(m.opt.timestep)
        tick, steps = 0, 0
        moved, raised, done = 0.0, 0.0, False
        try:
            while run.ended is None:
                self.between()
                sim_now = tick / CONTROL_HZ
                goal = run.step(sim_now, self._observe)
                if run.ended is not None:
                    break
                if goal is not None:
                    given = self._send(goal, self._joints())
                    run.sent(given)
                tick += 1
                target_steps = round(tick / CONTROL_HZ / dt)
                while steps < target_steps:
                    steps += 1
                    done, moved, raised = self._step_physics(moved, raised, start_xyz)

            if run.ended == "problem":
                raise ModelFailed(run.problem or "The model stopped.")

            # Same rule as a live round: hold for 1 simulated second, then check whether it lies in.
            _scene.hold(m, d)
            rest_steps = round(REST_S / dt)
            for _ in range(rest_steps):
                self.between()
                done, moved, raised = self._step_physics(moved, raised, start_xyz)
        finally:
            steady.forget()

        worked = bool(done)
        reason = None if worked else why(Watched(moved=moved, raised=raised, beside=self._beside()))
        return TryResult(
            attempt=run.id,
            worked=worked,
            why=reason,
            seconds=round(run.elapsed(sim_now), 1),
            end="time",
            seed=seed,
            start_at=start_at,
            auto=True,
            seen_at_start=seen_at_start,
        )

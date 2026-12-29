"""Simulated episodes without a person and without real time (``armlab sim generate``).

One attempt is a function of its seed: it places the target and the arm, lets the scripted expert
do the task, and refuses the episode unless it passes every gate. Physics comes first and pictures
are only drawn of a motion that is kept, from the poses it went through.

An episode holds what the recorder (``worker._record_step``) would have written: the joints and the
picture first, then the goal that was sent because of them. Where the target is never gets into it.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

import mujoco
import numpy as np

from armlab import episodechecks
from armlab.hw.base import JOINTS, Positions
from armlab.motion import clip
from armlab.sim import expert, pickplace, scenebuild, scenelook, units
from armlab.sim import renderer as _renderer
from armlab.sim import scene as _scene
from armlab.sim.scenebuild import VARIATIONS, Area
from armlab.sim.scenefile import SceneFile

__all__ = [
    "Area",
    "Generator",
    "PictureCheck",
    "Rejected",
    "Take",
    "bound_goal",
    "check_motion",
    "replace",
    "vary",
    "vary_own",
]

CONTROL_HZ = 60
RECORD_HZ = 30
CAMERA = _scene.RECORDED_CAMERAS["sim://gripper"]
SIZE = (640, 480)

# Where the 30 recorded pencil episodes begin: the mean of their first frames, and how far they
# spread (one standard deviation, drawn evenly to each side).
START: Positions = {
    "shoulder_pan": 14.9,
    "shoulder_lift": -99.9,
    "elbow_flex": 92.1,
    "wrist_flex": 64.3,
    "wrist_roll": 12.1,
    "gripper": 13.5,
}
START_SPREAD: Positions = {
    "shoulder_pan": 4.2,
    "shoulder_lift": 0.1,
    "elbow_flex": 1.6,
    "wrist_flex": 5.9,
    "wrist_roll": 4.0,
    "gripper": 4.5,
}
STRETCH = (1.3, 2.3)  # how much slower than it could the arm does each phase
LOOKING_S = 60.0  # at most, for a way to do the task of a scene of the user
SLOWER = (1.0, 1.6)  # and in a scene of the user the whole way
PHASES = ("approach", "descend", "close", "lift", "carry", "lower", "release", "retract")
SETTLE_S = 0.5  # before the first frame
REST_S = 0.5  # after the last motion, for the arm to arrive
END_S = 2.0  # at most, until the target lies still too

MAX_PLACES = 50
MAX_PLACES_IN_AREA = 400  # a part of the start area can be a small one

# How late the simulated arm follows: ``GOAL_DELAY_S`` and its motors. Faster than this allows, it
# would be more than ``max_relative_target`` behind, and what is sent would jump back and forth.
BEHIND_S = 0.1
MAX_SPEED = 140.0  # units per second, the fastest joint of the recorded episodes
# Good grasps press the gripper up to 1.5 mm into the target (a soft contact), and a dropped one
# falls at up to 1.4 m/s.
MAX_DEPTH_M = 0.003
MAX_TARGET_SPEED = 2.0
MIN_TARGET_SHARE = 0.0005  # of the first picture
MIN_BRIGHTNESS, MIN_CONTRAST = 5.0, 2.0
MOVED = 0.5  # units: after that much the picture must have changed


class Rejected(Exception):
    """This attempt is not kept. ``gate`` counts it; the message is for the log."""

    def __init__(self, gate: str, detail: str) -> None:
        super().__init__(detail)
        self.gate = gate


@dataclass(frozen=True)
class Take:
    """One accepted motion: a row per frame, joints in the order of ``JOINTS``."""

    seed: int
    place: int  # the scene seed that puts the target there again
    values: dict[str, Any]  # what varied, see ``vary``
    states: np.ndarray
    actions: np.ndarray
    poses: np.ndarray  # MuJoCo qpos of every frame, for the pictures
    start_at: tuple[float, float]  # where the target lay, in metres on the table


def _colour(rng: random.Random, low: float, high: float, tint: float) -> list[float]:
    grey = rng.uniform(low, high)
    return [round(min(1.0, max(0.0, grey + rng.uniform(-tint, tint))), 4) for _ in range(3)]


def vary(seed: int, variation: str, scene_name: str) -> dict[str, Any]:
    """What differs in the episode of ``seed``, as plain numbers that go into the dataset. Each
    kind has its own random numbers, so that adding one leaves the others as they were."""
    if variation not in VARIATIONS:
        raise ValueError(f"unknown variation {variation!r}; expected one of {VARIATIONS}")
    rng = random.Random(f"{seed}/place")
    values: dict[str, Any] = {
        "start": {
            j: round(START[j] + rng.uniform(-START_SPREAD[j], START_SPREAD[j]), 3) for j in JOINTS
        },
        "stretch": {phase: round(rng.uniform(*STRETCH), 3) for phase in PHASES},
    }
    if variation == "place":
        return values
    rng = random.Random(f"{seed}/look")
    values |= {
        "camera_mm": [round(rng.uniform(-5, 5), 3) for _ in range(3)],
        "camera_deg": [round(rng.uniform(-2, 2), 3) for _ in range(3)],
        "light_tilt_deg": round(rng.uniform(0, 40), 2),
        "light_from_deg": round(rng.uniform(-180, 180), 2),
        "light": round(rng.uniform(0.35, 1.0), 4),
        "ambient": round(rng.uniform(0.05, 0.35), 4),
        "table": _colour(rng, 0.45, 0.95, 0.08),
        "background": _colour(rng, 0.15, 0.95, 0.15),
        "object": (
            _colour(rng, 0.05, 0.12, 0.02)
            if scene_name == "pencil"
            else [round(c + rng.uniform(-0.08, 0.08), 4) for c in _scene.CUBE_RGBA[:3]]
        ),
    }
    if variation == "all":
        rng = random.Random(f"{seed}/physics")
        values |= {
            "friction": round(rng.uniform(0.8, 1.2), 4),
            "mass": round(rng.uniform(0.8, 1.2), 4),
        }
    return values


def vary_own(seed: int, variation: str, file: SceneFile) -> dict[str, Any]:
    """The same for a scene of the user. How it looks was their choice: its lamps and colours only
    change a little, and there is no light that they did not put there."""
    if variation not in VARIATIONS:
        raise ValueError(f"unknown variation {variation!r}; expected one of {VARIATIONS}")
    rng = random.Random(f"{seed}/place")
    values: dict[str, Any] = {
        "start": {
            j: round(START[j] + rng.uniform(-START_SPREAD[j], START_SPREAD[j]), 3) for j in JOINTS
        },
        "slower": round(rng.uniform(*SLOWER), 3),
    }
    if variation == "place":
        return values
    rng = random.Random(f"{seed}/look")
    values |= {
        "camera_mm": [round(rng.uniform(-5, 5), 3) for _ in range(3)],
        "camera_deg": [round(rng.uniform(-2, 2), 3) for _ in range(3)],
        "lamps": [
            {
                "level": round(rng.uniform(0.6, 1.2), 4),
                "mm": [round(rng.uniform(-50, 50), 2) for _ in range(3)],
            }
            for _ in scenelook.shown(file.look, file.light).sources
        ],
        "colours": {  # what is added to each of red, green and blue
            part.id: [round(rng.uniform(-0.08, 0.08), 4) for _ in range(3)]
            for part in (*file.objects, *file.containers)
        },
    }
    if variation == "all":
        rng = random.Random(f"{seed}/physics")
        values |= {
            "friction": round(rng.uniform(0.8, 1.2), 4),
            "mass": round(rng.uniform(0.8, 1.2), 4),
        }
    return values


def slower(goals: list[Any], factor: float) -> list[Any]:
    """The same way in ``factor`` times as many ticks."""
    at = np.linspace(0, len(goals) - 1, round(len(goals) * factor))
    first = np.minimum(at.astype(int), len(goals) - 2)
    rows = np.asarray(goals, dtype=float)
    return list(rows[first] + (at - first)[:, None] * (rows[first + 1] - rows[first]))


def check_motion(actions: np.ndarray, states: np.ndarray) -> None:
    """The checks every recorded dataset gets, and the speed of the recorded episodes."""
    names = [f"{joint}.pos" for joint in JOINTS]
    spans = [np.ptp(np.asarray(rows, dtype=float), axis=0) for rows in (actions, states)]
    if found := episodechecks.warnings([episodechecks._motion(0, names, *spans)]):
        raise Rejected("motion", found[0])
    fastest = float(np.abs(np.diff(actions, axis=0)).max()) * RECORD_HZ
    if fastest > MAX_SPEED:
        raise Rejected("motion", f"a joint moved at {fastest:.0f} units/s")


class PictureCheck:
    """Refuses a black, empty or frozen picture. The same picture twice is fine while the arm
    rests: nothing else moves here, and there is no camera noise."""

    def __init__(self) -> None:
        self._last: np.ndarray | None = None
        self._joints = np.zeros(len(JOINTS))

    def add(self, picture: np.ndarray, joints: np.ndarray) -> None:
        if picture.mean() < MIN_BRIGHTNESS or picture.std() < MIN_CONTRAST:
            raise Rejected("picture", "a picture is black or empty")
        if self._last is None or not np.array_equal(picture, self._last):
            self._last, self._joints = picture, np.array(joints, dtype=float)
        elif np.abs(joints - self._joints)[:-1].max() >= MOVED:  # a jaw can close unseen
            raise Rejected("picture", "the picture stood still while the arm moved")


def bound_goal(
    goal: Positions,
    here: Positions,
    limits: dict[str, tuple[float, float]],
    hard: dict[str, tuple[float, float]],
    max_step: float | None,
) -> Positions:
    """What the worker and the simulated arm make of a goal, and what the recorder keeps."""
    sent = clip(clip(goal, limits)[0], hard)[0]
    if max_step is not None:
        sent = {j: min(max(v, here[j] - max_step), here[j] + max_step) for j, v in sent.items()}
    return sent


class Generator:
    """Makes episodes of one scene: a built-in one, or that of ``file``. ``between`` is called all
    the time: it may wait or raise."""

    # Everything ``vary`` and ``vary_own`` change in the model, set back before each episode.
    CHANGED = (
        "body_mass",
        "body_inertia",
        "cam_pos",
        "cam_quat",
        "geom_friction",
        "geom_rgba",
        "light_pos",
        "light_dir",
        "light_diffuse",
        "light_specular",
        "tex_data",
    )

    def __init__(
        self,
        *,
        scene: str,
        variation: str,
        file: SceneFile | None = None,
        area: Area | None = None,
        gripper_turn: int = 0,
        size: tuple[int, int] = SIZE,
        other_sizes: Sequence[tuple[int, int]] = (),  # of pictures that ``draw`` is asked for
        max_relative_target: float | None = 10.0,
        joint_margin_deg: float = 3.0,
        between: Callable[[], None] = lambda: None,
    ) -> None:
        if variation not in VARIATIONS:
            raise ValueError(f"unknown variation {variation!r}; expected one of {VARIATIONS}")
        self.scene, self.variation, self.between = scene, variation, between
        self.file, self.area = file, area
        self.gripper_turn, self._margin = gripper_turn, joint_margin_deg
        if area is not None:
            scenebuild.check_area(area, file)
        self.setup = scenebuild.setup(scene, file)
        self.size = size
        self._max_step = max_relative_target
        width, height = (max(sides) for sides in zip(size, *other_sizes, strict=True))
        xml = self.setup.xml(0, width, height)
        self.model = m = mujoco.MjModel.from_xml_string(xml)
        _scene.turn_gripper(m, m.body("gripper").quat.copy(), gripper_turn)
        if file is None:  # recordings have shadows, and here nobody waits for them
            m.light_castshadow[:] = 1
        self.base = {name: getattr(m, name).copy() for name in self.CHANGED}
        self._ambient = np.array(m.vis.headlight.ambient)
        self.data, self._probe, self._drawn = (mujoco.MjData(m) for _ in range(3))

        self._radians = _scene.joint_limits(m)
        self.limits = units.limits_to_arm_units(self._radians, joint_margin_deg)
        self._hard = units.limits_to_arm_units(self._radians, 0.0)
        self._qpos = np.array([m.joint(j).qposadr[0] for j in JOINTS])
        self._motor = np.array([m.actuator(j).id for j in JOINTS])
        if file is None:
            spec = _scene._scene_spec(scene)
            joint, body = m.joint(spec.joint_name), m.body(spec.body_name)
        else:
            joint, body = (find(scenebuild.item(file.task.put)) for find in (m.joint, m.body))
        self.target_qpos, self.target_qvel = int(joint.qposadr[0]), int(joint.dofadr[0])
        self._target = int(body.id)
        self.name = scene if file is None else file.task.put
        loose = [] if file is None else [p.id for p in file.objects if not p.fixed]
        self._loose = [name for name in loose if name != self.name]
        starts = [int(m.joint(scenebuild.item(name)).qposadr[0]) for name in self._loose]
        self._others = np.array(starts, dtype=int).reshape(-1, 1) + np.arange(3)
        self._box = self.setup.success(m)
        self._is_target = m.geom_bodyid == self._target
        self._is_arm = np.array(self._box._arm)
        fixed_ids = (
            []
            if file is None
            else [int(m.body(scenebuild.item(p.id)).id) for p in file.objects if p.fixed]
        )
        self._is_fixed = np.isin(m.geom_bodyid, fixed_ids)
        self._has_fixed = bool(self._is_fixed.any())
        self._arm_or_target = self._is_arm | self._is_target
        self._renderers: dict[tuple[int, int], mujoco.Renderer] = {}
        self._kept: set[str] = set()
        self._physics_changed = False
        self.place = 0
        self.values: dict[str, Any] = {}

    def close(self) -> None:
        for renderer in self._renderers.values():
            renderer.close()
        self._renderers.clear()

    # ------------------------------------------------------------ the scene of a seed

    def dress(self, values: dict[str, Any]) -> None:
        """Give the model the look and the physics of ``values``, whatever it had before."""
        m = self.model
        for name, value in self.base.items():
            getattr(m, name)[:] = value
        m.vis.headlight.ambient[:] = self._ambient
        self.close()  # a renderer keeps the textures it was made with
        if "camera_mm" in values:
            camera = m.camera(CAMERA).id
            m.cam_pos[camera] += np.array(values["camera_mm"]) / 1000
            turn = np.array(values["camera_deg"])
            angle = float(np.linalg.norm(turn))
            if angle > 0:
                extra = np.zeros(4)
                mujoco.mju_axisAngle2Quat(extra, turn / angle, math.radians(angle))
                mujoco.mju_mulQuat(m.cam_quat[camera], m.cam_quat[camera].copy(), extra)
        for n, lamp in enumerate(values.get("lamps", ())):
            m.light_diffuse[n] *= lamp["level"]
            m.light_specular[n] *= lamp["level"]
            m.light_pos[n] += np.array(lamp["mm"]) / 1000
        for name, change in values.get("colours", {}).items():
            its = m.geom_bodyid == m.body(scenebuild.item(name)).id
            m.geom_rgba[its, :3] = np.clip(m.geom_rgba[its, :3] + change, 0, 1)
        if "light" in values:
            tilt, side = (math.radians(values[k]) for k in ("light_tilt_deg", "light_from_deg"))
            up = np.array(
                [math.sin(tilt) * math.cos(side), math.sin(tilt) * math.sin(side), math.cos(tilt)]
            )
            m.light_pos[0] = np.array([0.2, 0.0, 0.0]) + 1.2 * up
            m.light_dir[0] = -up
            m.light_diffuse[0] = values["light"]
            m.vis.headlight.ambient[:] = values["ambient"]
            m.geom_rgba[m.geom("table").id, :3] = values["table"]
            m.geom_rgba[self._is_target, :3] = values["object"]
            colour = np.round(255 * np.array(values["background"])).astype(np.uint8)
            m.tex_data[:] = np.resize(colour, m.tex_data.shape)  # the sky is the only texture
        if "friction" in values:
            _scene.change_physics(m, self._target, values["friction"], values["mass"])
            self._physics_changed = True
        elif self._physics_changed:
            mujoco.mj_setConst(m, self._probe)
            self._physics_changed = False

    def prepare(self, seed: int) -> None:
        """Arm and target at rest where the episode of ``seed`` begins."""
        if not 0 <= seed < _scene.EXAM_FROM:
            raise ValueError(
                f"the seed of an episode is from 0 to {_scene.EXAM_FROM - 1}: the ones above are "
                "for the exams of models"
            )
        m, d = self.model, self.data
        if self.file is None:
            self.values = vary(seed, self.variation, self.scene)
        else:
            self.values = vary_own(seed, self.variation, self.file)
        self.dress(self.values)
        mujoco.mj_resetData(m, d)
        start, _ = clip(self.values["start"], self.limits)
        d.qpos[self._qpos] = self._to_radians(start)
        try:
            _scene.rise_from_table(m, d, self._is_arm, SETTLE_S)
        except _scene.Unstable as exc:
            raise Rejected("physics", str(exc)) from None
        # The folded arm may be in the way. The scene would go on with the next seed, and so would
        # the next attempt: two episodes with one place. Other seeds are drawn here instead.
        rng = random.Random(f"{seed}/again")
        self.place = seed
        for _ in range(MAX_PLACES if self.area is None else MAX_PLACES_IN_AREA):
            self.between()
            if self._in_area():
                used = self.setup.reset(m, d, self._probe, self.place)
                if used == self.place:
                    break
                if used is None:  # nor do the next ones have one
                    raise Rejected("plan", "no free place for what is on the table")
            self.place = rng.randint(0, _scene.MAX_SEED)
            while self.place >= _scene.EXAM_FROM:
                self.place = rng.randint(0, _scene.MAX_SEED)
        else:
            raise Rejected("plan", "no free place for the target")
        _scene.hold(m, d)
        mujoco.mj_forward(m, d)
        mujoco.mj_step(m, d, nstep=round(SETTLE_S / m.opt.timestep))

    def _in_area(self) -> bool:
        if self.area is None:
            return True
        assert self.file is not None
        try:
            x, y, _ = scenebuild.places(self.file, self.place)[self.file.task.put]
        except scenebuild.NoPlace:
            return False
        return all(low <= at <= high for at, (low, high) in zip((x, y), self.area, strict=True))

    # ------------------------------------------------------------ one attempt

    def take(self, seed: int) -> Take:
        """The motion of ``seed``. ``Rejected`` when a gate refuses it; pictures come later."""
        self.prepare(seed)
        m, d = self.model, self.data
        step = self._scripted() if self.file is None else self._planned(self.file)
        x, y, start_z = d.qpos[self.target_qpos : self.target_qpos + 3].tolist()
        highest_z = start_z
        others = d.qpos[self._others].copy()
        others_sq = pickplace.OTHERS_M**2
        allowed_arm = self._initial_arm_contacts() if self.file is not None else None
        states, actions, poses = [], [], []
        self._box.reset()
        dt, steps = m.opt.timestep, 0
        tick, rest, done = 0, 0, False
        goal: Positions = {}
        while True:
            self.between()
            planned = step()
            if planned is None:
                rest += 1
                if rest > (REST_S if done else END_S) * CONTROL_HZ:
                    break
            else:
                goal = planned
            here = self._joints()
            sent = self._send(goal, here)
            if tick % (CONTROL_HZ // RECORD_HZ) == 0:
                states.append([here[j] for j in JOINTS])
                actions.append([sent[j] for j in JOINTS])
                poses.append(d.qpos.copy())
            tick += 1
            while steps < round(tick / CONTROL_HZ / dt):
                steps += 1
                mujoco.mj_step(m, d)
                done = self._box.update(d)
                if allowed_arm is not None:
                    self._check_own_step(allowed_arm, others, others_sq)
                    z = float(d.qpos[self.target_qpos + 2])
                    if z > highest_z:
                        highest_z = z
            self.check_physics()
        if not done:
            raise Rejected("task", f"the {self.name} did not end up in its container")
        if allowed_arm is not None and highest_z - start_z < pickplace.LIFTED_M:
            raise Rejected("task", f"the {self.name} was not lifted")
        take = Take(
            seed,
            self.place,
            self.values,
            np.array(states, dtype=np.float32),
            np.array(actions, dtype=np.float32),
            np.array(poses),
            (round(x, 4), round(y, 4)),
        )
        check_motion(take.actions, take.states)
        if episodechecks.fingerprint(take.actions, take.states) in self._kept:
            raise Rejected("copy", "the same motion is in the dataset already")
        return take

    def _scripted(self) -> Callable[[], Positions | None]:
        """What gives the goal of each tick, and None at the end."""
        episode, reason = expert.plan_episode(
            self.model, self.data, scene=self.scene, stretch=self.values["stretch"]
        )
        if episode is None:
            raise Rejected("plan", str(reason))
        return episode.step

    def _planned(self, file: SceneFile) -> Callable[[], Positions | None]:
        """The same for a scene of the user. The way is looked for in the physics of this episode,
        from how everything lies now; whether it still works more slowly is seen in ``take``."""
        at = {
            part.id: self.data.joint(scenebuild.item(part.id)).qpos.tolist()
            for part in file.objects
            if not part.fixed
        }
        fastest = MAX_SPEED if self._max_step is None else self._max_step / BEHIND_S
        try:
            hand = pickplace.Hand(
                file,
                max_speed=min(MAX_SPEED, fastest),
                joints=self._joints(),
                objects=at,
                gripper_turn=self.gripper_turn,
                max_relative_target=self._max_step,
                joint_margin_deg=self._margin,
                friction=self.values.get("friction", 1.0),
                mass=self.values.get("mass", 1.0),
                between=self.between,
            )
            goals = slower(hand.find(LOOKING_S), self.values["slower"])
        except pickplace.NoWay as exc:
            raise Rejected("plan", str(exc)) from None
        steps = (dict(zip(JOINTS, goal.tolist(), strict=True)) for goal in goals)
        return lambda: next(steps, None)

    def keep(self, take: Take) -> None:
        """Remember a saved episode, to refuse the same motion later."""
        self._kept.add(episodechecks.fingerprint(take.actions, take.states))

    def _initial_arm_contacts(self) -> np.ndarray:
        """Body pairs of the arm already touching at the start of ``take``."""
        m, d = self.model, self.data
        allowed = np.zeros((m.nbody, m.nbody), dtype=bool)
        if d.ncon:
            a, b = d.contact.geom.T
            arm_arm = self._is_arm[a] & self._is_arm[b]
            if arm_arm.any():
                ba, bb = m.geom_bodyid[a[arm_arm]], m.geom_bodyid[b[arm_arm]]
                allowed[ba, bb] = True
                allowed[bb, ba] = True
        return allowed

    def _check_own_step(
        self, allowed_arm: np.ndarray, others: np.ndarray, others_sq: float
    ) -> None:
        """Per-step collision and disturbance gates for the slowed motion of a user's scene."""
        m, d = self.model, self.data
        if d.ncon:
            a, b = d.contact.geom.T
            arm_arm = self._is_arm[a] & self._is_arm[b]
            if arm_arm.any():
                ba, bb = m.geom_bodyid[a[arm_arm]], m.geom_bodyid[b[arm_arm]]
                if not allowed_arm[ba, bb].all():
                    raise Rejected("task", "the arm touched itself")
            if self._has_fixed:
                hit = (self._arm_or_target[a] & self._is_fixed[b]) | (
                    self._arm_or_target[b] & self._is_fixed[a]
                )
                if hit.any():
                    raise Rejected("task", "touched a fixed object")
        if self._loose:
            moved_sq = ((d.qpos[self._others] - others) ** 2).sum(axis=1)
            if (moved_sq > others_sq).any():
                raise Rejected("task", f"the {self._loose[int(moved_sq.argmax())]} was pushed away")

    def check_physics(self) -> None:
        """The target must not be inside the gripper, nor shot away, nor the numbers broken."""
        d = self.data
        if _scene.is_broken(d):
            raise Rejected("physics", str(_scene.Unstable()))
        speed = float(np.linalg.norm(d.qvel[self.target_qvel : self.target_qvel + 3]))
        if speed > MAX_TARGET_SPEED:
            raise Rejected("physics", f"the target flew at {speed:.1f} m/s")
        if d.ncon:
            a, b = d.contact.geom.T
            held = (self._is_target[a] & self._is_arm[b]) | (self._is_target[b] & self._is_arm[a])
            depth = -float(d.contact.dist[held].min(initial=0.0))
            if depth > MAX_DEPTH_M:
                raise Rejected("physics", f"the gripper is {1000 * depth:.1f} mm in the target")

    def _joints(self) -> Positions:
        here = dict(zip(JOINTS, self.data.qpos[self._qpos].tolist(), strict=True))
        return units.radians_to_positions(here, self._radians)

    def _to_radians(self, positions: Positions) -> list[float]:
        return [units.to_radians(j, positions[j], self._radians[j]) for j in JOINTS]

    def _send(self, goal: Positions, here: Positions) -> Positions:
        """What the worker and the simulated arm make of a goal, and what the recorder keeps."""
        sent = bound_goal(goal, here, self.limits, self._hard, self._max_step)
        self.data.ctrl[self._motor] = self._to_radians(sent)
        return sent

    # ------------------------------------------------------------ pictures

    def draw(
        self, pose: np.ndarray, *, camera: str = CAMERA, size: tuple[int, int] | None = None
    ) -> np.ndarray:
        size = size or self.size
        if size not in self._renderers:
            self._renderers[size] = _renderer(self.model, *size)
        renderer = self._renderers[size]
        self._drawn.qpos[:] = pose
        mujoco.mj_forward(self.model, self._drawn)
        renderer.update_scene(self._drawn, camera=camera)
        return np.ascontiguousarray(renderer.render(), dtype=np.uint8)

    def _target_share(self, pose: np.ndarray) -> float:
        """How much of the picture at ``pose`` shows the target."""
        self.draw(pose)
        renderer = self._renderers[self.size]
        renderer.enable_segmentation_rendering()
        try:
            renderer.update_scene(self._drawn, camera=CAMERA)
            seen = renderer.render()
        finally:
            renderer.disable_segmentation_rendering()
        geoms = seen[..., 0][seen[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM)]
        return float(self._is_target[geoms].sum()) / (seen.shape[0] * seen.shape[1])

    def pictures(self, take: Take) -> Iterator[np.ndarray]:
        """What the gripper camera sees in every frame; ``Rejected`` at the first unusable one."""
        self.dress(take.values)
        if self._target_share(take.poses[0]) < MIN_TARGET_SHARE:
            raise Rejected("unseen", "the target is not in the first picture")
        check = PictureCheck()
        for pose, joints in zip(take.poses, take.states, strict=True):
            self.between()
            picture = self.draw(pose)
            check.add(picture, joints)
            yield picture

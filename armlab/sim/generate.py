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
from armlab.sim import expert, units
from armlab.sim import scene as _scene

__all__ = ["Generator", "PictureCheck", "Rejected", "Take", "check_motion", "replace", "vary"]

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
PHASES = ("approach", "descend", "close", "lift", "carry", "lower", "release", "retract")
SETTLE_S = 0.5  # before the first frame
REST_S = 0.5  # after the last motion, for the arm to arrive
END_S = 2.0  # at most, until the target lies still too

VARIATIONS = ("place", "look", "all")  # each adds to the one before
MAX_PLACES = 50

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
        elif np.abs(joints - self._joints).max() >= MOVED:
            raise Rejected("picture", "the picture stood still while the arm moved")


class Generator:
    """Makes episodes of one scene. ``between`` is called all the time: it may wait or raise."""

    # Everything ``vary`` changes in the model, set back before each episode.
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
        "tex_data",
    )

    def __init__(
        self,
        *,
        scene: str,
        variation: str,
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
        self.size = size
        self._max_step = max_relative_target
        width, height = (max(sides) for sides in zip(size, *other_sizes, strict=True))
        xml = _scene.build_scene_xml(0, scene=scene, offwidth=width, offheight=height)
        self.model = m = mujoco.MjModel.from_xml_string(xml)
        gripper = m.body("gripper").id
        m.body_quat[gripper] = _scene.turned(m.body_quat[gripper].copy(), gripper_turn)
        m.light_castshadow[:] = 1  # recordings have shadows, and here nobody waits for them
        self.base = {name: getattr(m, name).copy() for name in self.CHANGED}
        self._ambient = np.array(m.vis.headlight.ambient)
        self.data, self._probe, self._drawn = (mujoco.MjData(m) for _ in range(3))

        self._radians = _scene.joint_limits(m)
        self.limits = units.limits_to_arm_units(self._radians, joint_margin_deg)
        self._hard = units.limits_to_arm_units(self._radians, 0.0)
        self._qpos = np.array([m.joint(j).qposadr[0] for j in JOINTS])
        self._motor = np.array([m.actuator(j).id for j in JOINTS])
        spec = _scene._scene_spec(scene)
        joint = m.joint(spec.joint_name)
        self.target_qpos, self.target_qvel = int(joint.qposadr[0]), int(joint.dofadr[0])
        self._target = m.body(spec.body_name).id
        still = [m.body(name).id for name in ("world", spec.container_name, spec.body_name)]
        self._is_target = m.geom_bodyid == self._target
        self._is_arm = ~np.isin(m.geom_bodyid, still)
        self._box = _scene.InBin(m, scene=scene)
        self._renderers: dict[tuple[int, int], mujoco.Renderer] = {}
        self._kept: set[str] = set()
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
            m.geom_friction[:, 0] *= values["friction"]
            m.body_mass[self._target] *= values["mass"]
            m.body_inertia[self._target] *= values["mass"]

    def prepare(self, seed: int) -> None:
        """Arm and target at rest where the episode of ``seed`` begins."""
        m, d = self.model, self.data
        self.values = vary(seed, self.variation, self.scene)
        self.dress(self.values)
        mujoco.mj_resetData(m, d)
        start, _ = clip(self.values["start"], self.limits)
        d.qpos[self._qpos] = self._to_radians(start)
        # The folded arm may be in the way. The scene would go on with the next seed, and so would
        # the next attempt: two episodes with one place. Other seeds are drawn here instead.
        rng = random.Random(f"{seed}/again")
        self.place = seed % (_scene.MAX_SEED + 1)
        for _ in range(MAX_PLACES):
            used = _scene.reset_object(m, d, self._probe, self.place, scene=self.scene)
            if used == self.place:
                break
            self.place = rng.randint(0, _scene.MAX_SEED)
        else:
            raise Rejected("plan", "no free place for the target")
        _scene.hold(m, d)
        mujoco.mj_forward(m, d)
        mujoco.mj_step(m, d, nstep=round(SETTLE_S / m.opt.timestep))

    # ------------------------------------------------------------ one attempt

    def take(self, seed: int) -> Take:
        """The motion of ``seed``. ``Rejected`` when a gate refuses it; pictures come later."""
        self.prepare(seed)
        m, d = self.model, self.data
        episode, reason = expert.plan_episode(
            m, d, scene=self.scene, stretch=self.values["stretch"]
        )
        if episode is None:
            raise Rejected("plan", str(reason))
        states, actions, poses = [], [], []
        self._box.reset()
        dt, steps = m.opt.timestep, 0
        tick, rest, done = 0, 0, False
        goal: Positions = {}
        while True:
            self.between()
            planned = episode.step()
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
            self.check_physics()
        if not done:
            raise Rejected("task", f"the {self.scene} did not end up in its container")
        take = Take(
            seed,
            self.place,
            self.values,
            np.array(states, dtype=np.float32),
            np.array(actions, dtype=np.float32),
            np.array(poses),
        )
        check_motion(take.actions, take.states)
        if episodechecks.fingerprint(take.actions, take.states) in self._kept:
            raise Rejected("copy", "the same motion is in the dataset already")
        return take

    def keep(self, take: Take) -> None:
        """Remember a saved episode, to refuse the same motion later."""
        self._kept.add(episodechecks.fingerprint(take.actions, take.states))

    def check_physics(self) -> None:
        """The target must not be inside the gripper, nor shot away, nor the numbers broken."""
        d = self.data
        broken = (
            mujoco.mjtWarning.mjWARN_BADQPOS,
            mujoco.mjtWarning.mjWARN_BADQVEL,
            mujoco.mjtWarning.mjWARN_BADQACC,
        )
        if not (np.isfinite(d.qpos).all() and np.isfinite(d.qvel).all()) or any(
            d.warning[kind].number for kind in broken
        ):
            raise Rejected("physics", "the simulation became unstable")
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
        sent = clip(clip(goal, self.limits)[0], self._hard)[0]
        if (most := self._max_step) is not None:
            sent = {j: min(max(v, here[j] - most), here[j] + most) for j, v in sent.items()}
        self.data.ctrl[self._motor] = self._to_radians(sent)
        return sent

    # ------------------------------------------------------------ pictures

    def draw(
        self, pose: np.ndarray, *, camera: str = CAMERA, size: tuple[int, int] | None = None
    ) -> np.ndarray:
        size = size or self.size
        if size not in self._renderers:
            self._renderers[size] = mujoco.Renderer(self.model, height=size[1], width=size[0])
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
            raise Rejected("picture", "the target is not in the first picture")
        check = PictureCheck()
        for pose, joints in zip(take.poses, take.states, strict=True):
            self.between()
            picture = self.draw(pose)
            check.add(picture, joints)
            yield picture

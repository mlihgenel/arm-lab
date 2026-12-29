"""MuJoCo scene definitions, placement, and ``scene_id`` hashing."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE

log = logging.getLogger("armlab.sim.scene")

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
SO101_XML = ASSETS_DIR / "so101.xml"

SCENES = ("cube", "pencil")
DEFAULT_SCENE = "cube"

# Table (top surface at z = 0)
TABLE_POS = (0.15, 0.0, -0.02)
TABLE_HALF = (0.45, 0.45, 0.02)
TABLE_RGBA = (0.96, 0.96, 0.96, 1.0)

# 3 cm cube
CUBE_HALF = 0.015
CUBE_MASS = 0.03
CUBE_RGBA = (0.90, 0.25, 0.20, 1.0)
CUBE_JOINT = "cube_free"
CUBE_START_Z = CUBE_HALF + 0.0005
MAX_SEED = 2**31 - 1
MAX_RESET_ATTEMPTS = 50
# The seeds from here on are for testing models: no episode may begin in one of their places.
EXAM_FROM = 2_000_000_000

# Common firm contact profile shared by built-in and user scenes (1 ms step, 20 solver iterations).
# With less than 50 for its line search the solver gives up now and then while the fingers close,
# and what they hold is shot away.
FIRM_TIMESTEP_S = 0.001
FIRM_ITERATIONS = 20
FIRM_LS_ITERATIONS = 50
FIRM_SOLREF = "0.003 1"
FIRM_SOLIMP = "0.99 0.999 0.0001"
PENCIL_ROLLING_FRICTION = 0.007


def any_seed(rng: random.Random) -> int:
    """Not one for testing models, and neither are the next ones, which ``reset_object`` tries."""
    return rng.randint(0, EXAM_FROM - MAX_RESET_ATTEMPTS)


def change_physics(model: Any, body: int, friction: float, mass: float) -> None:
    """``friction`` times as much between all things, and ``body`` that much heavier."""
    import mujoco

    model.geom_friction[:, 0] *= friction
    model.body_mass[body] *= mass
    model.body_inertia[body] *= mass
    mujoco.mj_setConst(model, mujoco.MjData(model))


# How late a goal reaches the motors, so that the arm follows as late as a real SO-101 does
# (measured with tools/measure_sim_response.py). A hold is not late: see ``hold``.
GOAL_DELAY_S = 0.085

# Open-top bin
BIN_POS = (0.18, 0.17, 0.0)
BIN_INNER = (0.10, 0.10)
BIN_WALL_THICKNESS = 0.008
BIN_WALL_HEIGHT = 0.045
BIN_BOTTOM_THICKNESS = 0.006
BIN_RGBA = (0.20, 0.45, 0.80, 1.0)

# Pencil and holder dimensions (estimated from the recorded frames)
PENCIL_LENGTH = 0.14
PENCIL_COLLISION_RADIUS = 0.0065  # 13 mm at center grip (dataset: 11-14 mm)
PENCIL_MAX_RADIUS = 0.008  # 16 mm visual bulge near tip
PENCIL_MASS = 0.02
PENCIL_RGBA = (0.08, 0.08, 0.09, 1.0)
PENCIL_ARM_RGBA = "0.92 0.92 0.90 1"
PENCIL_TABLE_RGBA = (0.78, 0.79, 0.81, 1.0)
PENCIL_LIGHT_DIFFUSE = "0.72 0.72 0.72"
PENCIL_JOINT = "pencil_free"
PENCIL_START_Z = PENCIL_COLLISION_RADIUS + 0.0005


def _pencil_mesh_data() -> tuple[str, str]:
    """Build a single-piece triangulated surface-of-revolution mesh for the pencil."""
    knots = (
        (-0.070, 0.0045),
        (-0.045, 0.0055),
        (-0.015, 0.0062),
        (0.000, PENCIL_COLLISION_RADIUS),
        (0.025, PENCIL_MAX_RADIUS),
        (0.040, PENCIL_MAX_RADIUS),
        (0.055, 0.0050),
        (0.066, 0.0020),
        (0.070, 0.0003),
    )
    n_ring = 20
    verts: list[float] = [-0.070, 0.0, 0.0]  # tail cap center (idx 0)
    for x, r in knots:
        for k in range(n_ring):
            ang = 2.0 * math.pi * k / n_ring
            verts.extend((x, r * math.cos(ang), r * math.sin(ang)))
    tip_idx = 1 + len(knots) * n_ring
    verts.extend((0.070, 0.0, 0.0))  # tip cap center

    faces: list[int] = []
    # Tail cap
    for k in range(n_ring):
        k2 = (k + 1) % n_ring
        faces.extend((0, 1 + k2, 1 + k))
    # Side quads split into two triangles
    for ring in range(len(knots) - 1):
        b0 = 1 + ring * n_ring
        b1 = 1 + (ring + 1) * n_ring
        for k in range(n_ring):
            k2 = (k + 1) % n_ring
            faces.extend((b0 + k, b0 + k2, b1 + k2))
            faces.extend((b0 + k, b1 + k2, b1 + k))
    # Tip cap
    last_base = 1 + (len(knots) - 1) * n_ring
    for k in range(n_ring):
        k2 = (k + 1) % n_ring
        faces.extend((tip_idx, last_base + k, last_base + k2))

    v_str = " ".join(f"{v:.6f}" for v in verts)
    f_str = " ".join(str(i) for i in faces)
    return v_str, f_str


PENCIL_MESH_VERTEX, PENCIL_MESH_FACE = _pencil_mesh_data()

# In front of the arm, where the recorded episodes let go of the pencil: x 0.37 to 0.42, y -0.045.
HOLDER_POS = (0.41, -0.045, 0.0)
# Estimated size, enlarged to 16x16 cm after the first drop tests: to be measured on the real one.
HOLDER_INNER = (0.16, 0.16)
HOLDER_WALL_THICKNESS = 0.006
HOLDER_WALL_HEIGHT = 0.075
HOLDER_BOTTOM_THICKNESS = 0.006
HOLDER_RGBA = (0.08, 0.08, 0.09, 1.0)

# Cube placement bounds (excludes far unreachable corner x >= 0.28, y <= -0.12)
REACH_X_MIN = 0.13
REACH_X_MAX = 0.26
REACH_Y_MIN = -0.13
REACH_Y_MAX = 0.06
FAR_CORNER_X = 0.28
FAR_CORNER_Y = -0.12
# The pencil lies where the recorded episodes grasped it and up to 3 cm around, as far as the holder
# leaves room, but not further to the right (-y) than theirs: the wrist camera would not see it when
# an episode begins. Its tip (+x) points forward like theirs, up to 15 degrees further to each side.
PENCIL_REACH_X_MIN = 0.162 - 0.03
PENCIL_REACH_X_MAX = 0.252 + 0.03
PENCIL_REACH_Y_MIN = -0.110
PENCIL_REACH_Y_MAX = -0.079 + 0.03
PENCIL_YAW_MIN = math.radians(-9 - 15)
PENCIL_YAW_MAX = math.radians(4 + 15)
ARM_BASE_CLEARANCE = 0.11
PAN_X = 0.0388  # where the arm turns to the side
BIN_CLEARANCE = 0.025  # room for the gripper beside the cube
HOLDER_CLEARANCE = 0.005  # the pencil is grasped in the middle, far from its ends
MAX_PLACEMENT_ATTEMPTS = 200


@dataclass(frozen=True)
class _SceneSpec:
    name: str
    body_name: str
    joint_name: str
    start_z: float
    container_name: str
    container_pos: tuple[float, float, float]
    container_inner: tuple[float, float]
    wall_thickness: float
    wall_height: float
    bottom_thickness: float
    corner_radius: float
    clearance_radius: float
    reach_x: tuple[float, float]
    reach_y: tuple[float, float]
    container_clearance: float
    yaw: tuple[float, float] = (-math.pi, math.pi)
    far_corner: tuple[float, float] | None = None


_CUBE_SPEC = _SceneSpec(
    name="cube",
    body_name="cube",
    joint_name=CUBE_JOINT,
    start_z=CUBE_START_Z,
    container_name="bin",
    container_pos=BIN_POS,
    container_inner=BIN_INNER,
    wall_thickness=BIN_WALL_THICKNESS,
    wall_height=BIN_WALL_HEIGHT,
    bottom_thickness=BIN_BOTTOM_THICKNESS,
    corner_radius=CUBE_HALF * math.sqrt(3),
    clearance_radius=CUBE_HALF,
    reach_x=(REACH_X_MIN, REACH_X_MAX),
    reach_y=(REACH_Y_MIN, REACH_Y_MAX),
    container_clearance=BIN_CLEARANCE,
    far_corner=(FAR_CORNER_X, FAR_CORNER_Y),
)
_PENCIL_SPEC = _SceneSpec(
    name="pencil",
    body_name="pencil",
    joint_name=PENCIL_JOINT,
    start_z=PENCIL_START_Z,
    container_name="holder",
    container_pos=HOLDER_POS,
    container_inner=HOLDER_INNER,
    wall_thickness=HOLDER_WALL_THICKNESS,
    wall_height=HOLDER_WALL_HEIGHT,
    bottom_thickness=HOLDER_BOTTOM_THICKNESS,
    corner_radius=PENCIL_LENGTH / 2.0,
    clearance_radius=PENCIL_COLLISION_RADIUS,
    reach_x=(PENCIL_REACH_X_MIN, PENCIL_REACH_X_MAX),
    reach_y=(PENCIL_REACH_Y_MIN, PENCIL_REACH_Y_MAX),
    container_clearance=HOLDER_CLEARANCE,
    yaw=(PENCIL_YAW_MIN, PENCIL_YAW_MAX),
)
_SCENE_SPECS = {"cube": _CUBE_SPEC, "pencil": _PENCIL_SPEC}

# Overview cameras (640x480, non-recording)
OVERVIEW_CAMERA = "overview"
OVERVIEW_ANGLES = ("behind", "side", "top")
DEFAULT_OVERVIEW_ANGLE = "behind"
# What a recorded camera shows (config.SIM_CAMERAS), and the camera of the model that sees it.
RECORDED_CAMERAS = {"sim://gripper": "wrist_cam", "sim://scene": "behind"}
OVERVIEW_SIZE = (640, 480)
# Behind the arm and to its right: the picture moves like the hand on the leader, and the arm does
# not cover the cube under the gripper. Closer than the whole reach of an upright arm needs.
OVERVIEW_POS = (-0.12, -0.26, 0.41)
OVERVIEW_TARGET = (0.22, -0.02, 0.09)
OVERVIEW_FOVY = 45.0
# The wrist picture in the top right corner of the overview: its size, and the corner it takes.
INSET_SIZE = (213, 160)
INSET_MARGIN = 8
INSET_BORDER = 2
INSET_SPAN = tuple(n + INSET_MARGIN + 2 * INSET_BORDER for n in INSET_SIZE)
OVERVIEW_CAMERAS: dict[
    str,
    tuple[
        tuple[float, float, float], tuple[float, float, float], float, tuple[float, float, float]
    ],
] = {
    "behind": (OVERVIEW_POS, OVERVIEW_TARGET, OVERVIEW_FOVY, (0.0, 0.0, 1.0)),
    "side": ((0.24, -0.55, 0.22), (0.20, 0.03, 0.06), 45.0, (0.0, 0.0, 1.0)),
    "top": ((0.10, 0.0, 0.72), (0.20, 0.03, 0.0), 48.0, (1.0, 0.0, 0.0)),
}


def _lookat_xyaxes(
    pos: tuple[float, float, float],
    target: tuple[float, float, float],
    up: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> str:
    """Compute MuJoCo ``xyaxes`` string looking from ``pos`` toward ``target``."""
    fx = target[0] - pos[0]
    fy = target[1] - pos[1]
    fz = target[2] - pos[2]
    fn = math.sqrt(fx * fx + fy * fy + fz * fz) or 1.0
    fx, fy, fz = fx / fn, fy / fn, fz / fn
    # right = forward x up
    rx = fy * up[2] - fz * up[1]
    ry = fz * up[0] - fx * up[2]
    rz = fx * up[1] - fy * up[0]
    rn = math.sqrt(rx * rx + ry * ry + rz * rz) or 1.0
    rx, ry, rz = rx / rn, ry / rn, rz / rn
    # Camera +Y = (-Z_cam) x X_cam = (-forward) x right.
    ux = -fy * rz + fz * ry
    uy = -fz * rx + fx * rz
    uz = -fx * ry + fy * rx
    un = math.sqrt(ux * ux + uy * uy + uz * uz) or 1.0
    ux, uy, uz = ux / un, uy / un, uz / un
    return f"{rx:.6f} {ry:.6f} {rz:.6f} {ux:.6f} {uy:.6f} {uz:.6f}"


def validate_scene(scene_name: str) -> str:
    """Validate and return ``scene_name``."""
    if scene_name not in SCENES:
        raise ValueError(f"unknown scene {scene_name!r}; expected one of {SCENES}")
    return scene_name


def objects(scene: str) -> tuple[str, str]:
    """What is picked up in ``scene`` and what it is put in, as messages call them."""
    spec = _scene_spec(scene)
    return spec.body_name, spec.container_name


def _scene_spec(scene_name: str) -> _SceneSpec:
    return _SCENE_SPECS[validate_scene(scene_name)]


def overlaps_arm_base(x: float, y: float, *, yaw: float = 0.0, scene: str = DEFAULT_SCENE) -> bool:
    spec = _scene_spec(scene)
    if spec.name == "cube":
        return math.hypot(x, y) < ARM_BASE_CLEARANCE
    dx, dy = math.cos(yaw), math.sin(yaw)
    half_len = PENCIL_LENGTH / 2.0
    t = max(-half_len, min(half_len, -(x * dx + y * dy)))
    return math.hypot(x + t * dx, y + t * dy) < ARM_BASE_CLEARANCE + spec.clearance_radius


def overlaps_bin(x: float, y: float, *, yaw: float = 0.0, scene: str = DEFAULT_SCENE) -> bool:
    spec = _scene_spec(scene)
    room = spec.wall_thickness + spec.clearance_radius + spec.container_clearance
    half_x, half_y = (inner / 2 + room for inner in spec.container_inner)
    bx, by, _ = spec.container_pos
    if spec.name == "cube":
        return abs(x - bx) < half_x and abs(y - by) < half_y
    dx, dy = math.cos(yaw), math.sin(yaw)
    half_len = PENCIL_LENGTH / 2.0
    for frac in (-1.0, -0.5, 0.0, 0.5, 1.0):
        px = x + frac * half_len * dx
        py = y + frac * half_len * dy
        if abs(px - bx) < half_x and abs(py - by) < half_y:
            return True
    return False


def sample_cube_pose(seed: int) -> tuple[float, float, float]:
    """Sample ``(x, y, yaw_rad)`` for the cube from ``seed`` in the reachable table area."""
    return _sample_pose_for_spec(_CUBE_SPEC, seed)


def _sample_pose_for_spec(spec: _SceneSpec, seed: int) -> tuple[float, float, float]:
    rng = random.Random(seed)
    for _ in range(MAX_PLACEMENT_ATTEMPTS):
        x = rng.uniform(*spec.reach_x)
        y = rng.uniform(*spec.reach_y)
        far = spec.far_corner
        if far is not None and x >= far[0] and y <= far[1]:
            continue
        yaw = rng.uniform(*spec.yaw)
        if spec.name == "cube":
            if overlaps_arm_base(x, y) or overlaps_bin(x, y):
                continue
        elif overlaps_arm_base(x, y, yaw=yaw, scene=spec.name) or overlaps_bin(
            x, y, yaw=yaw, scene=spec.name
        ):
            continue
        return x, y, yaw
    raise RuntimeError(
        f"could not find valid {spec.name} pose in {MAX_PLACEMENT_ATTEMPTS} attempts"
    )


def sample_pose(seed: int, *, scene: str = DEFAULT_SCENE) -> tuple[float, float, float]:
    """Sample ``(x, y, yaw_rad)`` for the target object in ``scene``."""
    spec = _scene_spec(scene)
    if spec.name == "cube":
        return sample_cube_pose(seed)
    return _sample_pose_for_spec(spec, seed)


def _yaw_quat(yaw: float) -> tuple[float, float, float, float]:
    return math.cos(yaw / 2.0), 0.0, 0.0, math.sin(yaw / 2.0)


def delay_goals(root: ET.Element, delay_s: float) -> None:
    """Let every motor of the MJCF ``root`` get its ``ctrl`` ``delay_s`` late."""
    option = root.find("option")
    step = float(option.get("timestep", "0.002")) if option is not None else 0.002
    for motor in root.iterfind("actuator/position"):
        if delay_s > 0:
            motor.set("delay", f"{delay_s:g}")
            motor.set("nsample", str(math.ceil(delay_s / step - 1e-9) + 1))


def hold(model: Any, data: Any) -> None:
    """Aim every motor at where its joint is now, at once: goals on their way are dropped.

    Also needed after ``data`` was made or reset and the arm was put in its pose: MuJoCo fills the
    goals on their way with zeros.
    """
    import mujoco
    import numpy as np

    for joint in JOINTS:
        motor, goal = model.actuator(joint).id, float(data.joint(joint).qpos[0])
        data.ctrl[motor] = goal
        count = int(model.actuator_history[motor][0])
        if count:
            times = data.time - model.opt.timestep * np.arange(count, 0, -1.0)
            mujoco.mj_initCtrlHistory(model, data, motor, times, np.full(count, goal))


def reset_object(
    model: Any, data: Any, probe: Any, seed: int, *, scene: str = DEFAULT_SCENE
) -> int | None:
    """Put the scene target at rest in ``seed``'s place, or the next free seed.

    Returns the seed used; None if no place was free, and the object stays. ``probe`` is an
    ``MjData`` for the contact checks: in ``data`` only the target's position and velocity change.
    """
    import mujoco

    spec = _scene_spec(scene)
    joint = model.joint(spec.joint_name)
    pos, vel = int(joint.qposadr[0]), int(joint.dofadr[0])
    target_body = int(model.body(spec.body_name).id)
    target_geoms = {i for i, b in enumerate(model.geom_bodyid) if int(b) == target_body}
    table = int(model.geom("table").id)
    probe.qpos[:] = data.qpos
    for step in range(MAX_RESET_ATTEMPTS):
        used = (seed + step) % (MAX_SEED + 1)
        x, y, yaw = sample_pose(used, scene=scene)
        place = (x, y, spec.start_z, *_yaw_quat(yaw))
        probe.qpos[pos : pos + 7] = place
        mujoco.mj_forward(model, probe)
        pairs = probe.contact.geom
        if not any(
            (pair[0] in target_geoms or pair[1] in target_geoms) and table not in pair
            for pair in pairs.tolist()
        ):
            data.qpos[pos : pos + 7] = place
            data.qvel[vel : vel + 6] = 0.0
            return used
    log.warning(
        "no free place for %s in %d attempts from seed %d",
        spec.body_name,
        MAX_RESET_ATTEMPTS,
        seed,
    )
    return None


def reset_cube(model: Any, data: Any, probe: Any, seed: int) -> int | None:
    """Put the cube at rest in the place of ``seed``, or of the next seed whose place is free."""
    return reset_object(model, data, probe, seed, scene=DEFAULT_SCENE)


# Target is in the container when it lay there, let go and still, for this long (sim time).
IN_BIN_S = 0.5
# m/s of target's fastest corner/tip. One leaning on a wall at rest trembles up to 0.007.
STILL_SPEED = 0.02


class InBin:
    """Whether the target is in the container: inside walls, untouched by arm, and still."""

    def __init__(self, model: Any, *, scene: str = DEFAULT_SCENE) -> None:
        spec = _scene_spec(scene)
        self._container_pos = spec.container_pos
        self._container_inner = spec.container_inner
        self._bottom_thickness = spec.bottom_thickness
        self._wall_height = spec.wall_height
        self._corner_radius = spec.corner_radius
        joint = model.joint(spec.joint_name)
        self._pos, self._vel = int(joint.qposadr[0]), int(joint.dofadr[0])
        target_body = int(model.body(spec.body_name).id)
        self._target_geoms = {i for i, b in enumerate(model.geom_bodyid) if int(b) == target_body}
        others = [model.body(name).id for name in ("world", spec.container_name, spec.body_name)]
        self._arm = [int(body) not in others for body in model.geom_bodyid]  # by geom
        self._since: float | None = None

    def reset(self) -> None:
        self._since = None

    def update(self, data: Any) -> bool:
        """Call after each step or two of the physics."""
        if not self._lies_there(data):
            self._since = None
            return False
        if self._since is None:
            self._since = float(data.time)
        return data.time - self._since >= IN_BIN_S

    def _is_still(self, data: Any) -> bool:
        velocity = data.qvel[self._vel : self._vel + 6].tolist()
        return (
            math.hypot(*velocity[:3]) + math.hypot(*velocity[3:]) * self._corner_radius
            < STILL_SPEED
        )

    def _is_held(self, data: Any) -> bool:
        """The arm touches it."""
        return any(
            (pair[0] in self._target_geoms or pair[1] in self._target_geoms)
            and (self._arm[pair[0]] or self._arm[pair[1]])
            for pair in data.contact.geom.tolist()
        )

    def _lies_there(self, data: Any) -> bool:
        x, y, z = data.qpos[self._pos : self._pos + 3].tolist()
        bx, by, bz = self._container_pos
        if (
            abs(x - bx) >= self._container_inner[0] / 2
            or abs(y - by) >= self._container_inner[1] / 2
            or not bz < z < bz + self._bottom_thickness + self._wall_height
        ):
            return False
        return self._is_still(data) and not self._is_held(data)


CubeInBin = InBin


# The model's gripper opens up and down when the wrist roll reads 0. Where a real arm reads 0 comes
# from how it was held during calibration, so the simulated gripper can be turned to match.
GRIPPER_TURNS = (0, 90, 180, 270)


def turned(quat: Any, turn: int) -> list[float]:
    """``quat`` followed by ``turn`` degrees about the wrist roll axis (z of the gripper)."""
    w, x, y, z = map(float, quat)
    c, s = math.cos(math.radians(turn) / 2), math.sin(math.radians(turn) / 2)
    return [w * c - z * s, x * c + y * s, y * c - x * s, z * c + w * s]


def turn_gripper(model: Any, quat: Any, turn: int) -> None:
    """The gripper ``turn`` degrees from ``quat``, where it is without a turn. What MuJoCo works
    out from the masses follows, or the same scene would move differently after ``change_physics``.
    """
    import mujoco

    model.body_quat[model.body("gripper").id] = turned(quat, turn)
    mujoco.mj_setConst(model, mujoco.MjData(model))


def is_broken(data: Any) -> bool:
    """The numbers ran away. MuJoCo then starts again by itself and only counts it."""
    import mujoco
    import numpy as np

    kinds = (
        mujoco.mjtWarning.mjWARN_BADQPOS,
        mujoco.mjtWarning.mjWARN_BADQVEL,
        mujoco.mjtWarning.mjWARN_BADQACC,
    )
    return not (np.isfinite(data.qpos).all() and np.isfinite(data.qvel).all()) or any(
        data.warning[kind].number for kind in kinds
    )


class Unstable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("the simulation became unstable")


def rise_from_table(model: Any, data: Any, is_arm: Any, settle_s: float) -> None:
    """Let an arm that was just put into the table come out of it, with nothing else there yet:
    the firm table throws it out, and it would sweep the things away. ``is_arm``: for each geom.
    Call it after ``mj_resetData``; the things on the table have to be placed after it.
    """
    import mujoco
    import numpy as np

    table = int(model.geom("table").id)
    free = model.jnt_qposadr[model.jnt_type == mujoco.mjtJoint.mjJNT_FREE]
    for n, first in enumerate(free):
        data.qpos[first : first + 3] = [5.0 + 0.5 * n, 5.0, 0.5]
    hold(model, data)
    mujoco.mj_forward(model, data)
    pairs = data.contact.geom.tolist()
    if not any(table in pair and (is_arm[pair[0]] or is_arm[pair[1]]) for pair in pairs):
        return
    mujoco.mj_step(model, data, nstep=round(settle_s / model.opt.timestep))
    if is_broken(data):
        raise Unstable
    joints = [model.joint(joint).qposadr[0] for joint in JOINTS]
    settled = np.array(data.qpos[joints])
    mujoco.mj_resetData(model, data)
    data.qpos[joints] = settled


def compute_scene_id(*, scene: str = DEFAULT_SCENE, model_xml_path: Path = SO101_XML) -> str:
    """Stable hash of the final scene XML (normalized meshdir), mesh files, and REST_POSE."""
    xml = build_scene_xml(
        0,
        scene=scene,
        model_xml_path=model_xml_path,
        cube_pose=(0.20, 0.0, 0.0),
        meshdir="assets",
    )
    return identity(xml, model_xml_path)


def identity(xml: str, model_xml_path: Path = SO101_XML) -> str:
    h = hashlib.sha256()
    h.update(xml.encode("utf-8"))
    assets_dir = model_xml_path.parent / "assets"
    for stl in sorted(assets_dir.glob("*.stl")):
        h.update(stl.name.encode("utf-8"))
        h.update(stl.read_bytes())
    h.update(json.dumps(REST_POSE, sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:16]


def _add_container(
    worldbody: ET.Element,
    name: str,
    pos: tuple[float, float, float],
    inner: tuple[float, float],
    wt: float,
    wh: float,
    bt: float,
    rgba: tuple[float, float, float, float],
) -> None:
    bx, by, bz = pos
    iw, il = inner[0] / 2.0, inner[1] / 2.0
    rgba_str = " ".join(map(str, rgba))
    body = ET.SubElement(worldbody, "body", name=name, pos=f"{bx} {by} {bz}")
    ET.SubElement(
        body,
        "geom",
        name=f"{name}_bottom",
        type="box",
        pos=f"0 0 {bt / 2}",
        size=f"{iw + wt} {il + wt} {bt / 2}",
        rgba=rgba_str,
    )
    for suffix, px, py, sx, sy in (
        ("wall_px", iw + wt / 2, 0.0, wt / 2, il + wt),
        ("wall_nx", -(iw + wt / 2), 0.0, wt / 2, il + wt),
        ("wall_py", 0.0, il + wt / 2, iw, wt / 2),
        ("wall_ny", 0.0, -(il + wt / 2), iw, wt / 2),
    ):
        ET.SubElement(
            body,
            "geom",
            name=f"{name}_{suffix}",
            type="box",
            pos=f"{px} {py} {bt + wh / 2}",
            size=f"{sx} {sy} {wh / 2}",
            rgba=rgba_str,
        )


def grip_firmly(root: ET.Element) -> None:
    """Settings with which the gripper holds a thin round thing."""
    option = root.find("option")
    if option is not None:
        # Contact recipe from hashtag-robotics-app/src/hashtag_robotics/sim_scene.py:322
        option.set("noslip_iterations", "10")
        option.set("timestep", "0.002")
    for default_el in root.iter("default"):
        if default_el.get("class") in ("collision_gripper", "collision_gripper_mesh"):
            geom_el = default_el.find("geom")
            if geom_el is not None:
                # Gripper-only contact settings (sim_scene.py:348-355); priority=1 keeps
                # pencil-table and pencil-holder contacts soft so the pencil settles cleanly.
                geom_el.set("friction", "2.0 0.05 0.01")
                geom_el.set("solref", "0.005 1")
                geom_el.set("solimp", "0.95 0.99 0.001")


JAW_BODIES = ("gripper", "moving_jaw_so101_v1")
JAW_CLASSES = ("collision_gripper", "collision_gripper_mesh")


def firm_contact(root: ET.Element) -> None:
    """Apply common firm contact settings (1 ms step, table + free objects + jaws) and keep
    the 85 ms motor delay aligned with the new timestep."""
    option = root.find("option")
    if option is not None:
        option.set("timestep", f"{FIRM_TIMESTEP_S:g}")
        option.set("iterations", str(FIRM_ITERATIONS))
        option.set("ls_iterations", str(FIRM_LS_ITERATIONS))
    delay_goals(root, GOAL_DELAY_S)
    worldbody = root.find("worldbody")
    if worldbody is None:
        return
    table = worldbody.find("geom[@name='table']")
    if table is not None:
        table.set("solref", FIRM_SOLREF)
        table.set("solimp", FIRM_SOLIMP)
    for body_name in JAW_BODIES:
        jaw_body = worldbody.find(f".//body[@name='{body_name}']")
        if jaw_body is None:
            continue
        for geom in jaw_body.findall("geom"):
            if geom.get("class") in JAW_CLASSES:
                geom.set("solref", FIRM_SOLREF)
                geom.set("solimp", FIRM_SOLIMP)
    for body in worldbody.findall("body"):
        if body.find("freejoint") is None:
            continue
        for geom in body.findall("geom"):
            if geom.get("contype") == "0":
                continue
            geom.set("solref", FIRM_SOLREF)
            geom.set("solimp", FIRM_SOLIMP)


def set_meshdir(root: ET.Element, model_xml_path: Path, meshdir: str | None) -> None:
    """Where the meshes are; ``meshdir`` instead for a text that is the same everywhere."""
    compiler = root.find("compiler")
    if compiler is not None:
        compiler.set(
            "meshdir",
            meshdir if meshdir is not None else str((model_xml_path.parent / "assets").resolve()),
        )


def add_pencil_mesh(asset: ET.Element) -> None:
    """The form that is drawn; ``add_pencil`` uses it."""
    ET.SubElement(
        asset,
        "mesh",
        name="pencil_mesh",
        vertex=PENCIL_MESH_VERTEX,
        face=PENCIL_MESH_FACE,
    )


def add_sky(asset: ET.Element) -> None:
    """A plain light background."""
    ET.SubElement(
        asset,
        "texture",
        type="skybox",
        builtin="flat",
        rgb1="0.88 0.90 0.92",
        rgb2="0.88 0.90 0.92",
        width="64",
        height="64",
    )


def set_picture_size(root: ET.Element, offwidth: int, offheight: int) -> None:
    """The largest picture that can be drawn."""
    visual = root.find("visual")
    if visual is None:
        visual = ET.SubElement(root, "visual")
    glob = visual.find("global")
    if glob is None:
        glob = ET.SubElement(visual, "global")
    glob.set("offwidth", str(offwidth))
    glob.set("offheight", str(offheight))


def add_light(worldbody: ET.Element, diffuse: str) -> None:
    """One light above the table, without shadows."""
    ET.SubElement(
        worldbody,
        "light",
        pos="0.2 0.0 1.2",
        dir="0 0 -1",
        diffuse=diffuse,
        specular="0.1 0.1 0.1",
        castshadow="false",
    )


def add_camera(
    worldbody: ET.Element,
    name: str,
    pos: tuple[float, float, float],
    target: tuple[float, float, float],
    fov: float,
    up: tuple[float, float, float],
) -> None:
    ET.SubElement(
        worldbody,
        "camera",
        name=name,
        mode="fixed",
        pos=" ".join(map(str, pos)),
        xyaxes=_lookat_xyaxes(pos, target, up),
        fovy=str(fov),
    )


def add_table(
    worldbody: ET.Element, half: tuple[float, float, float], rgba: tuple[float, ...]
) -> None:
    """The table; its top is at z = 0."""
    ET.SubElement(
        worldbody,
        "geom",
        name="table",
        type="box",
        pos=" ".join(map(str, TABLE_POS)),
        size=" ".join(map(str, half)),
        rgba=" ".join(map(str, rgba)),
        condim="3",
        friction="0.8 0.005 0.0001",
    )


def add_pencil(body: ET.Element, name: str, mass: float, rgba: tuple[float, ...]) -> None:
    """What is drawn, and a capsule that is touched in its place."""
    pencil_rgba = " ".join(map(str, rgba))
    ET.SubElement(
        body,
        "geom",
        name=f"{name}_visual",
        type="mesh",
        mesh="pencil_mesh",
        mass="0",
        contype="0",
        conaffinity="0",
        group="2",
        rgba=pencil_rgba,
    )
    ET.SubElement(
        body,
        "geom",
        name=f"{name}_col",
        type="capsule",
        pos="0 0 0",
        euler="0 1.5707963 0",
        size=(f"{PENCIL_COLLISION_RADIUS:.6f} {PENCIL_LENGTH / 2 - PENCIL_COLLISION_RADIUS:.6f}"),
        mass=str(mass),
        group="3",
        rgba=pencil_rgba,
        condim="6",
        friction=f"1.0 0.005 {PENCIL_ROLLING_FRICTION:g}",
    )


def build_scene_xml(
    seed: int,
    *,
    scene: str = DEFAULT_SCENE,
    model_xml_path: Path = SO101_XML,
    offwidth: int = 640,
    offheight: int = 480,
    cube_pose: tuple[float, float, float] | None = None,
    meshdir: str | None = None,
) -> str:
    """Build the complete MJCF XML string for ``seed`` and ``scene``."""
    validate_scene(scene)
    x, y, yaw = cube_pose if cube_pose is not None else sample_pose(seed, scene=scene)
    tree = ET.parse(model_xml_path)
    root = tree.getroot()

    if scene == "pencil":
        grip_firmly(root)

    set_meshdir(root, model_xml_path, meshdir)

    delay_goals(root, GOAL_DELAY_S)

    asset = root.find("asset")
    if asset is None:
        asset = ET.SubElement(root, "asset")
    if scene == "pencil":
        for mat in asset.findall("material"):
            if mat.get("rgba") == "1 0.82 0.12 1":
                mat.set("rgba", PENCIL_ARM_RGBA)
        add_pencil_mesh(asset)
    add_sky(asset)

    set_picture_size(root, offwidth, offheight)

    worldbody = root.find("worldbody")
    assert worldbody is not None

    # Lights (shadows off)
    add_light(worldbody, PENCIL_LIGHT_DIFFUSE if scene == "pencil" else "0.9 0.9 0.9")

    # Overview cameras (default alias + behind/side/top)
    add_camera(worldbody, OVERVIEW_CAMERA, *OVERVIEW_CAMERAS[DEFAULT_OVERVIEW_ANGLE])
    for cam_name, view in OVERVIEW_CAMERAS.items():
        add_camera(worldbody, cam_name, *view)

    # Table (top at z = 0)
    table_rgba = PENCIL_TABLE_RGBA if scene == "pencil" else TABLE_RGBA
    add_table(worldbody, TABLE_HALF, table_rgba)

    qw, _, _, qz = _yaw_quat(yaw)
    if scene == "cube":
        _add_container(
            worldbody,
            "bin",
            BIN_POS,
            BIN_INNER,
            BIN_WALL_THICKNESS,
            BIN_WALL_HEIGHT,
            BIN_BOTTOM_THICKNESS,
            BIN_RGBA,
        )
        cube_body = ET.SubElement(
            worldbody,
            "body",
            name="cube",
            pos=f"{x:.6f} {y:.6f} {CUBE_START_Z:.6f}",
            quat=f"{qw:.6f} 0 0 {qz:.6f}",
        )
        ET.SubElement(cube_body, "freejoint", name=CUBE_JOINT)
        ET.SubElement(
            cube_body,
            "geom",
            name="cube_geom",
            type="box",
            size=f"{CUBE_HALF} {CUBE_HALF} {CUBE_HALF}",
            mass=str(CUBE_MASS),
            rgba=" ".join(map(str, CUBE_RGBA)),
            condim="6",
            friction="1.0 0.005 0.0005",
        )
    else:
        _add_container(
            worldbody,
            "holder",
            HOLDER_POS,
            HOLDER_INNER,
            HOLDER_WALL_THICKNESS,
            HOLDER_WALL_HEIGHT,
            HOLDER_BOTTOM_THICKNESS,
            HOLDER_RGBA,
        )
        pencil_body = ET.SubElement(
            worldbody,
            "body",
            name="pencil",
            pos=f"{x:.6f} {y:.6f} {PENCIL_START_Z:.6f}",
            quat=f"{qw:.6f} 0 0 {qz:.6f}",
        )
        ET.SubElement(pencil_body, "freejoint", name=PENCIL_JOINT)
        add_pencil(pencil_body, "pencil", PENCIL_MASS, PENCIL_RGBA)

    firm_contact(root)
    return ET.tostring(root, encoding="unicode")


def joint_limits(model: Any) -> dict[str, tuple[float, float]]:
    """Read ``(lo, hi)`` joint limits in radians from a MuJoCo ``MjModel``."""
    import mujoco

    out: dict[str, tuple[float, float]] = {}
    for joint in JOINTS:
        jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, joint)
        if jid >= 0:
            lo, hi = model.jnt_range[jid]
            out[joint] = (float(lo), float(hi))
    return out

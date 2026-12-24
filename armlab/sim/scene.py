"""Cube-and-bin MuJoCo scene definition, placement, and ``scene_id`` hashing."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE

log = logging.getLogger("armlab.sim.scene")

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
SO101_XML = ASSETS_DIR / "so101.xml"

# Table (top surface at z = 0)
TABLE_POS = (0.15, 0.0, -0.02)
TABLE_HALF = (0.45, 0.45, 0.02)
TABLE_RGBA = (0.96, 0.96, 0.96, 1.0)

# 3 cm cube
CUBE_HALF = 0.015
CUBE_MASS = 0.02
CUBE_RGBA = (0.90, 0.25, 0.20, 1.0)
CUBE_JOINT = "cube_free"
CUBE_START_Z = CUBE_HALF + 0.0005
MAX_SEED = 2**31 - 1
MAX_RESET_ATTEMPTS = 50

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

# Cube placement bounds (excludes far unreachable corner x >= 0.28, y <= -0.12)
REACH_X_MIN = 0.13
REACH_X_MAX = 0.26
REACH_Y_MIN = -0.13
REACH_Y_MAX = 0.06
FAR_CORNER_X = 0.28
FAR_CORNER_Y = -0.12
ARM_BASE_CLEARANCE = 0.11
BIN_CLEARANCE = 0.025
MAX_PLACEMENT_ATTEMPTS = 200

# Overview cameras (640x480, non-recording)
OVERVIEW_CAMERA = "overview"
OVERVIEW_ANGLES = ("behind", "side", "top")
DEFAULT_OVERVIEW_ANGLE = "behind"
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


def overlaps_arm_base(x: float, y: float) -> bool:
    return math.hypot(x, y) < ARM_BASE_CLEARANCE


def overlaps_bin(x: float, y: float) -> bool:
    half_x = BIN_INNER[0] / 2 + BIN_WALL_THICKNESS + CUBE_HALF + BIN_CLEARANCE
    half_y = BIN_INNER[1] / 2 + BIN_WALL_THICKNESS + CUBE_HALF + BIN_CLEARANCE
    return abs(x - BIN_POS[0]) < half_x and abs(y - BIN_POS[1]) < half_y


def sample_cube_pose(seed: int) -> tuple[float, float, float]:
    """Sample ``(x, y, yaw_rad)`` for the cube from ``seed`` in the reachable table area."""
    rng = random.Random(seed)
    for _ in range(MAX_PLACEMENT_ATTEMPTS):
        x = rng.uniform(REACH_X_MIN, REACH_X_MAX)
        y = rng.uniform(REACH_Y_MIN, REACH_Y_MAX)
        if x >= FAR_CORNER_X and y <= FAR_CORNER_Y:
            continue
        if overlaps_arm_base(x, y) or overlaps_bin(x, y):
            continue
        yaw = rng.uniform(-math.pi, math.pi)
        return x, y, yaw
    raise RuntimeError(f"could not find valid cube pose in {MAX_PLACEMENT_ATTEMPTS} attempts")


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


def reset_cube(model: Any, data: Any, probe: Any, seed: int) -> int | None:
    """Put the cube at rest in the place of ``seed``, or of the next seed whose place is free.

    Returns the seed used; None if no place was free, and the cube stays. ``probe`` is an
    ``MjData`` for the contact checks: in ``data`` only the cube's position and velocity change.
    """
    import mujoco

    joint = model.joint(CUBE_JOINT)
    pos, vel = int(joint.qposadr[0]), int(joint.dofadr[0])
    cube, table = model.geom("cube_geom").id, model.geom("table").id
    probe.qpos[:] = data.qpos
    for step in range(MAX_RESET_ATTEMPTS):
        used = (seed + step) % (MAX_SEED + 1)
        x, y, yaw = sample_cube_pose(used)
        place = (x, y, CUBE_START_Z, *_yaw_quat(yaw))
        probe.qpos[pos : pos + 7] = place
        mujoco.mj_forward(model, probe)
        pairs = probe.contact.geom
        if not any(cube in pair and table not in pair for pair in pairs.tolist()):
            data.qpos[pos : pos + 7] = place
            data.qvel[vel : vel + 6] = 0.0
            return used
    log.warning("no free place for the cube in %d attempts from seed %d", MAX_RESET_ATTEMPTS, seed)
    return None


# The cube is in the bin when it lay there, let go and still, for this long (simulated time).
IN_BIN_S = 0.5
# m/s of the cube's fastest corner. One that leans on a wall at rest trembles at up to 0.007.
STILL_SPEED = 0.02


class CubeInBin:
    """Whether the cube was put in the bin: inside its walls, not touched by the arm, and still."""

    def __init__(self, model: Any) -> None:
        joint = model.joint(CUBE_JOINT)
        self._pos, self._vel = int(joint.qposadr[0]), int(joint.dofadr[0])
        self._cube = int(model.geom("cube_geom").id)
        others = [model.body(name).id for name in ("world", "bin", "cube")]
        self._arm = [int(body) not in others for body in model.geom_bodyid]  # by geom
        self._since: float | None = None

    def reset(self) -> None:
        self._since = None

    def update(self, data: Any) -> bool:
        """Call after every physics step."""
        if not self._lies_there(data):
            self._since = None
            return False
        if self._since is None:
            self._since = float(data.time)
        return data.time - self._since >= IN_BIN_S

    def _lies_there(self, data: Any) -> bool:
        x, y, z = data.qpos[self._pos : self._pos + 3].tolist()
        bx, by, bz = BIN_POS
        if (
            abs(x - bx) >= BIN_INNER[0] / 2
            or abs(y - by) >= BIN_INNER[1] / 2
            or not bz < z < bz + BIN_BOTTOM_THICKNESS + BIN_WALL_HEIGHT
        ):
            return False
        velocity = data.qvel[self._vel : self._vel + 6].tolist()
        corner = CUBE_HALF * math.sqrt(3)
        if math.hypot(*velocity[:3]) + math.hypot(*velocity[3:]) * corner >= STILL_SPEED:
            return False
        return not any(
            self._cube in pair and (self._arm[pair[0]] or self._arm[pair[1]])
            for pair in data.contact.geom.tolist()
        )


# The model's gripper opens up and down when the wrist roll reads 0. Where a real arm reads 0 comes
# from how it was held during calibration, so the simulated gripper can be turned to match.
GRIPPER_TURNS = (0, 90, 180, 270)


def turned(quat: Any, turn: int) -> list[float]:
    """``quat`` followed by ``turn`` degrees about the wrist roll axis (z of the gripper)."""
    w, x, y, z = map(float, quat)
    c, s = math.cos(math.radians(turn) / 2), math.sin(math.radians(turn) / 2)
    return [w * c - z * s, x * c + y * s, y * c - x * s, z * c + w * s]


def compute_scene_id(*, model_xml_path: Path = SO101_XML) -> str:
    """Stable hash of the final scene XML (normalized meshdir), mesh files, and REST_POSE."""
    xml = build_scene_xml(
        0,
        model_xml_path=model_xml_path,
        cube_pose=(0.20, 0.0, 0.0),
        meshdir="assets",
    )
    h = hashlib.sha256()
    h.update(xml.encode("utf-8"))
    assets_dir = model_xml_path.parent / "assets"
    for stl in sorted(assets_dir.glob("*.stl")):
        h.update(stl.name.encode("utf-8"))
        h.update(stl.read_bytes())
    h.update(json.dumps(REST_POSE, sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:16]


def build_scene_xml(
    seed: int,
    *,
    model_xml_path: Path = SO101_XML,
    offwidth: int = 640,
    offheight: int = 480,
    cube_pose: tuple[float, float, float] | None = None,
    meshdir: str | None = None,
) -> str:
    """Build the complete MJCF XML string for ``seed``."""
    x, y, yaw = cube_pose if cube_pose is not None else sample_cube_pose(seed)
    tree = ET.parse(model_xml_path)
    root = tree.getroot()

    compiler = root.find("compiler")
    if compiler is not None:
        compiler.set(
            "meshdir",
            meshdir if meshdir is not None else str((model_xml_path.parent / "assets").resolve()),
        )

    delay_goals(root, GOAL_DELAY_S)

    asset = root.find("asset")
    if asset is None:
        asset = ET.SubElement(root, "asset")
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

    visual = root.find("visual")
    if visual is None:
        visual = ET.SubElement(root, "visual")
    glob = visual.find("global")
    if glob is None:
        glob = ET.SubElement(visual, "global")
    glob.set("offwidth", str(offwidth))
    glob.set("offheight", str(offheight))

    worldbody = root.find("worldbody")
    assert worldbody is not None

    # Lights (shadows off)
    ET.SubElement(
        worldbody,
        "light",
        pos="0.2 0.0 1.2",
        dir="0 0 -1",
        diffuse="0.9 0.9 0.9",
        specular="0.1 0.1 0.1",
        castshadow="false",
    )

    # Overview cameras (default alias + behind/side/top)
    for cam_name, (cpos, ctgt, cfov, cup) in [
        (OVERVIEW_CAMERA, OVERVIEW_CAMERAS[DEFAULT_OVERVIEW_ANGLE]),
        *OVERVIEW_CAMERAS.items(),
    ]:
        ET.SubElement(
            worldbody,
            "camera",
            name=cam_name,
            mode="fixed",
            pos=" ".join(map(str, cpos)),
            xyaxes=_lookat_xyaxes(cpos, ctgt, cup),
            fovy=str(cfov),
        )

    # White table (top at z = 0)
    ET.SubElement(
        worldbody,
        "geom",
        name="table",
        type="box",
        pos=" ".join(map(str, TABLE_POS)),
        size=" ".join(map(str, TABLE_HALF)),
        rgba=" ".join(map(str, TABLE_RGBA)),
        condim="3",
        friction="0.8 0.005 0.0001",
    )

    # Open-top bin
    bx, by, bz = BIN_POS
    iw, il = BIN_INNER[0] / 2.0, BIN_INNER[1] / 2.0
    wt = BIN_WALL_THICKNESS
    wh = BIN_WALL_HEIGHT
    bt = BIN_BOTTOM_THICKNESS
    bin_rgba = " ".join(map(str, BIN_RGBA))
    bin_body = ET.SubElement(worldbody, "body", name="bin", pos=f"{bx} {by} {bz}")
    ET.SubElement(
        bin_body,
        "geom",
        name="bin_bottom",
        type="box",
        pos=f"0 0 {bt / 2}",
        size=f"{iw + wt} {il + wt} {bt / 2}",
        rgba=bin_rgba,
    )
    for name, px, py, sx, sy in (
        ("bin_wall_px", iw + wt / 2, 0.0, wt / 2, il + wt),
        ("bin_wall_nx", -(iw + wt / 2), 0.0, wt / 2, il + wt),
        ("bin_wall_py", 0.0, il + wt / 2, iw, wt / 2),
        ("bin_wall_ny", 0.0, -(il + wt / 2), iw, wt / 2),
    ):
        ET.SubElement(
            bin_body,
            "geom",
            name=name,
            type="box",
            pos=f"{px} {py} {bt + wh / 2}",
            size=f"{sx} {sy} {wh / 2}",
            rgba=bin_rgba,
        )

    # 3 cm cube
    qw, _, _, qz = _yaw_quat(yaw)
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

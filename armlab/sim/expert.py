"""Physics-free, step-by-step expert trajectory planner for ``cube`` and ``pencil`` scenes."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import mujoco
import numpy as np

from armlab.hw.base import JOINTS, Positions
from armlab.sim import scene, units

CONTROL_HZ = 60.0
MAX_SPEED_UNITS_PER_S = 140.0
SAFE_SPEED_UNITS_PER_S = 135.0
OPEN_RAD = 1.0
MAX_IK_ERR_MM = 60.0
MIN_LIFT_M = 0.095
# The recorded episodes let go of the pencil at this height with its tip up (37 to 54 degrees),
# after they carried it over the holder at 0.18 to 0.23 m.
PENCIL_DROP_Z = 0.10
PENCIL_OVER_Z = 0.18
PENCIL_DROP_PITCH = math.radians(47)
PATH_SAMPLES = 12


def _rot_yaw(yaw: float) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _rot_pitch(heading: float, pitch: float) -> np.ndarray:
    """Turn that raises what points at ``heading`` by ``pitch``."""
    c, s = math.cos(pitch), math.sin(pitch)
    up = np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]])
    return _rot_yaw(heading) @ up @ _rot_yaw(-heading)


def solve_ik(
    model: mujoco.MjModel,
    kdata: mujoco.MjData,
    qa: np.ndarray,
    da: np.ndarray,
    lo: np.ndarray,
    hi: np.ndarray,
    gripper_id: int,
    q0: np.ndarray,
    target_pt: np.ndarray,
    yaw: float,
    local_grasp: np.ndarray,
    w: float = 0.05,
    tilt: np.ndarray | None = None,
) -> tuple[np.ndarray, float, float, np.ndarray]:
    """Solve 5-DOF damped least-squares IK; returns ``(q, err_mm, tilt_deg, achieved_pt)``.
    The gripper points straight down, turned by ``yaw`` and then by ``tilt``."""
    q = q0.copy()
    R_des = _rot_yaw(yaw) if tilt is None else tilt @ _rot_yaw(yaw)
    jp = np.zeros((3, model.nv))
    jr = np.zeros((3, model.nv))
    Rg = np.eye(3)
    p = np.zeros(3)
    ep = np.zeros(3)
    for _ in range(200):
        kdata.qpos[qa] = q
        mujoco.mj_kinematics(model, kdata)
        mujoco.mj_comPos(model, kdata)
        Rg = kdata.xmat[gripper_id].reshape(3, 3)
        p = kdata.xpos[gripper_id] + Rg @ local_grasp
        ep = target_pt - p
        er = 0.5 * sum(np.cross(Rg[:, i], R_des[:, i]) for i in range(3))
        mujoco.mj_jac(model, kdata, jp, jr, p, gripper_id)
        J = np.vstack([jp[:, da[:5]], w * jr[:, da[:5]]])
        err = np.r_[ep, w * er]
        dq = np.linalg.solve(J.T @ J + 1e-6 * np.eye(5), J.T @ err)
        q[:5] = np.clip(q[:5] + np.clip(dq, -0.1, 0.1), lo[:5], hi[:5])
    kdata.qpos[qa] = q
    mujoco.mj_kinematics(model, kdata)
    Rg = kdata.xmat[gripper_id].reshape(3, 3)
    p = kdata.xpos[gripper_id] + Rg @ local_grasp
    ep = target_pt - p
    tilt_deg = float(np.degrees(np.arccos(np.clip(Rg[2, 2], -1.0, 1.0))))
    return q, float(np.linalg.norm(ep) * 1e3), tilt_deg, p.copy()


def _has_obstacle_contact(
    model: mujoco.MjModel,
    kdata: mujoco.MjData,
    qa: np.ndarray,
    q_rad: np.ndarray,
    arm_geoms: set[int],
    container_geoms: set[int],
    table_geom: int,
    *,
    allow_shallow_table: bool = False,
) -> bool:
    kdata.qpos[qa] = q_rad
    mujoco.mj_forward(model, kdata)
    for i in range(kdata.ncon):
        g0, g1 = int(kdata.contact[i].geom[0]), int(kdata.contact[i].geom[1])
        if (g0 in arm_geoms and g1 in container_geoms) or (
            g1 in arm_geoms and g0 in container_geoms
        ):
            return True
        if (g0 in arm_geoms and g1 == table_geom) or (g1 in arm_geoms and g0 == table_geom):
            if not allow_shallow_table or float(kdata.contact[i].dist) < -0.003:
                return True
    return False


def _clears_container(
    model: mujoco.MjModel,
    kdata: mujoco.MjData,
    qa: np.ndarray,
    path: list[np.ndarray],
    held: tuple[np.ndarray, np.ndarray],
    target_name: str,
    moving_geoms: set[int],
    container_geoms: set[int],
) -> bool:
    """Whether the arm and the target in its gripper miss the container all along ``path``.
    ``held`` is the target's position and rotation in the gripper's frame."""
    gripper = model.body("gripper").id
    place = int(model.jnt_qposadr[model.body_jntadr[model.body(target_name).id]])
    for start, end in zip(path, path[1:], strict=False):
        for step in range(PATH_SAMPLES + 1):
            kdata.qpos[qa] = start + (end - start) * step / PATH_SAMPLES
            mujoco.mj_kinematics(model, kdata)
            turn = kdata.xmat[gripper].reshape(3, 3)
            kdata.qpos[place : place + 3] = kdata.xpos[gripper] + turn @ held[0]
            quat = np.zeros(4)
            mujoco.mju_mat2Quat(quat, (turn @ held[1]).ravel())
            kdata.qpos[place + 3 : place + 7] = quat
            mujoco.mj_forward(model, kdata)
            for g0, g1 in kdata.contact.geom.tolist():
                if (g0 in moving_geoms and g1 in container_geoms) or (
                    g1 in moving_geoms and g0 in container_geoms
                ):
                    return False
    return True


@dataclass
class _Segment:
    phase: str
    start_units: np.ndarray
    end_units: np.ndarray
    n_ticks: int


class ExpertEpisode:
    """Step-by-step 60 Hz trajectory generator in ``units.py`` arm units."""

    def __init__(self, segments: list[_Segment]) -> None:
        self._segments = segments
        self._seg_idx = 0
        self._tick_idx = 0
        self._phase = segments[0].phase if segments else "done"

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def done(self) -> bool:
        return self._seg_idx >= len(self._segments)

    def step(self) -> Positions | None:
        """Return the next 60 Hz joint target in arm units, or ``None`` when finished."""
        if self._seg_idx >= len(self._segments):
            self._phase = "done"
            return None
        seg = self._segments[self._seg_idx]
        self._phase = seg.phase
        self._tick_idx += 1
        u = 0.5 - 0.5 * math.cos(math.pi * min(1.0, self._tick_idx / seg.n_ticks))
        vals = seg.start_units + (seg.end_units - seg.start_units) * u
        if self._tick_idx >= seg.n_ticks:
            self._seg_idx += 1
            self._tick_idx = 0
        return {j: float(vals[i]) for i, j in enumerate(JOINTS)}


def _to_units_vec(q_rad: np.ndarray, limits: dict[str, tuple[float, float]]) -> np.ndarray:
    pos = units.radians_to_positions({j: float(q_rad[i]) for i, j in enumerate(JOINTS)}, limits)
    return np.array([pos[j] for j in JOINTS], dtype=np.float64)


def _clamp_rad(q_rad: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.clip(q_rad, lo, hi)


def plan_episode(
    model: mujoco.MjModel,
    data: Any,
    *,
    scene: str = scene.DEFAULT_SCENE,
    stretch: Mapping[str, float] | None = None,
) -> tuple[ExpertEpisode | None, str | None]:
    """Plan a collision-free grasp-and-drop episode for the current state in ``data``.

    ``stretch`` makes phases longer by a factor of at least 1 each.
    Returns ``(episode, None)`` on success, or ``(None, reason)`` if no valid trajectory exists.
    """
    from armlab.sim import scene as scene_mod

    scene_mod.validate_scene(scene)
    limits = scene_mod.joint_limits(model)
    kdata = mujoco.MjData(model)
    kdata.qpos[:] = data.qpos
    mujoco.mj_kinematics(model, kdata)

    act = np.array([model.actuator(j).id for j in JOINTS])
    qa = np.array([model.joint(j).qposadr[0] for j in JOINTS])
    da = np.array([model.joint(j).dofadr[0] for j in JOINTS])
    lo, hi = model.actuator_ctrlrange[act].T

    target_name = "cube" if scene == "cube" else "pencil"
    container_name = "bin" if scene == "cube" else "holder"
    target_id = int(model.body(target_name).id)
    container_id = int(model.body(container_name).id)
    world_id = int(model.body("world").id)
    gripper_id = int(model.body("gripper").id)
    table_geom = int(model.geom("table").id)

    arm_geoms = {
        i
        for i, b in enumerate(model.geom_bodyid)
        if int(b) not in (world_id, container_id, target_id)
    }
    container_geoms = {i for i, b in enumerate(model.geom_bodyid) if int(b) == container_id}

    if scene == "cube":
        local_grasp = np.array([-0.0075 + scene_mod.CUBE_HALF + 0.004, 0.0, -0.092])
        grasp_offsets = (0.0,)
        w_up = 0.05
        yaw_offsets = (0.0, math.pi / 2.0, math.pi, -math.pi / 2.0)
        c_pos = scene_mod.BIN_POS
        c_top = c_pos[2] + scene_mod.BIN_BOTTOM_THICKNESS + scene_mod.BIN_WALL_HEIGHT
    else:
        local_grasp = np.array([-0.0075 + scene_mod.PENCIL_COLLISION_RADIUS + 0.004, 0.0, -0.096])
        grasp_offsets = (0.0, 0.02, -0.02)
        w_up = 0.005  # it may lean once lifted: near the arm it cannot go up straight
        yaw_offsets = (math.pi / 2.0, -math.pi / 2.0)
        c_pos = scene_mod.HOLDER_POS
        c_top = c_pos[2] + scene_mod.HOLDER_BOTTOM_THICKNESS + scene_mod.HOLDER_WALL_HEIGHT

    q_start = data.qpos[qa].copy()
    c = kdata.xpos[target_id].copy()
    R_target = kdata.xmat[target_id].reshape(3, 3).copy()
    yaw = math.atan2(float(R_target[1, 0]), float(R_target[0, 0]))
    axis_xy = np.array([math.cos(yaw), math.sin(yaw), 0.0])

    pan = math.atan2(float(c[1]), float(c[0]) - scene_mod.PAN_X)
    q0 = q_start.copy()
    q0[0] = -pan
    q0[5] = OPEN_RAD

    grasps: list[tuple[float, float, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    fail_reasons: list[str] = []

    for off in grasp_offsets:
        grasp_pt = c + off * axis_xy
        for yoff in yaw_offsets:
            yy = yaw + yoff
            q_above, e_ab, t_ab, _ = solve_ik(
                model,
                kdata,
                qa,
                da,
                lo,
                hi,
                gripper_id,
                q0,
                grasp_pt + np.array([0.0, 0.0, 0.06]),
                yy,
                local_grasp,
            )
            q_at, e_at, t_at, p_at = solve_ik(
                model, kdata, qa, da, lo, hi, gripper_id, q_above, grasp_pt, yy, local_grasp
            )
            q_mid, e_mid, _, _ = solve_ik(
                model,
                kdata,
                qa,
                da,
                lo,
                hi,
                gripper_id,
                q_at,
                grasp_pt + np.array([0.0, 0.0, 0.05]),
                yy,
                local_grasp,
            )
            q_up, e_up, t_up, p_up = solve_ik(
                model,
                kdata,
                qa,
                da,
                lo,
                hi,
                gripper_id,
                q_mid,
                grasp_pt + np.array([0.0, 0.0, 0.108]),
                yy,
                local_grasp,
                w_up,
            )

            max_err = max(e_ab, e_at, e_mid, e_up)
            if max_err > MAX_IK_ERR_MM:
                fail_reasons.append(f"ik_error({max_err:.1f}mm)")
                continue
            if float(p_up[2] - p_at[2]) < MIN_LIFT_M:
                fail_reasons.append("unreachable_lift")
                continue

            q_above_o = q_above.copy()
            q_above_o[5] = OPEN_RAD
            q_at_o = q_at.copy()
            q_at_o[5] = OPEN_RAD
            q_mid_c = q_mid.copy()
            q_mid_c[5] = lo[5]
            q_up_c = q_up.copy()
            q_up_c[5] = lo[5]

            if any(
                _has_obstacle_contact(
                    model,
                    kdata,
                    qa,
                    q_chk,
                    arm_geoms,
                    container_geoms,
                    table_geom,
                    allow_shallow_table=(q_chk is q_at_o),
                )
                for q_chk in (q_above_o, q_at_o, q_mid_c, q_up_c)
            ):
                fail_reasons.append("arm_collision")
                continue

            cost = max_err + max(t_ab, t_at, t_up) + 0.5 * abs(float(q_at[4]))
            grasps.append((cost, yy, q_above_o, q_at_o, q_mid_c, q_up_c))

    if not grasps:
        reason = fail_reasons[0] if fail_reasons else "no_valid_grasp"
        return None, reason

    # Drop orientation: leaning into the holder for the pencil, neutral for the cube
    over_pt = np.array([c_pos[0], c_pos[1], c_top + 0.05])
    in_pt = np.array([c_pos[0], c_pos[1], c_top + 0.02])
    ahead = math.atan2(c_pos[1], c_pos[0] - scene_mod.PAN_X)
    q_drop_seed = np.zeros_like(q_start)
    q_drop_seed[0] = -ahead
    q_drop_seed[5] = lo[5]

    def plan_drop(yy: float, q_at: np.ndarray, q_up: np.ndarray):
        """Arm over and in the container after this grasp, or None."""
        held = None
        if scene == "pencil":
            # The gripper keeps its turn to the pencil, whose tip points forward and up: straight
            # ahead as in the recordings, or in line with the arm if that cannot be reached.
            over_pt[2], in_pt[2] = PENCIL_OVER_Z, PENCIL_DROP_Z
            drops = [
                (heading + yy - yaw, _rot_pitch(heading, PENCIL_DROP_PITCH), 0.005)
                for heading in (0.0, ahead)
            ]
            kdata.qpos[qa] = q_at
            mujoco.mj_kinematics(model, kdata)
            turn = kdata.xmat[gripper_id].reshape(3, 3)
            held = (turn.T @ (c - kdata.xpos[gripper_id]), turn.T @ R_target)
        else:
            drops = [(dy, None, 0.002) for dy in (ahead, 0.0, math.pi / 2.0)]

        for dy, tilt, w in drops:
            arm = (model, kdata, qa, da, lo, hi, gripper_id)
            q_over, e_ov, _, _ = solve_ik(*arm, q_drop_seed, over_pt, dy, local_grasp, w, tilt)
            q_in, e_in, _, _ = solve_ik(*arm, q_over, in_pt, dy, local_grasp, w, tilt)
            if e_ov > 50.0 or e_in > 40.0:
                continue
            q_over[5] = q_in[5] = lo[5]
            if any(
                _has_obstacle_contact(
                    model, kdata, qa, q_chk, arm_geoms, container_geoms, table_geom
                )
                for q_chk in (q_over, q_in)
            ):
                continue
            if held is None or _clears_container(
                model,
                kdata,
                qa,
                [q_up, q_over, q_in],
                held,
                target_name,
                arm_geoms | {i for i, b in enumerate(model.geom_bodyid) if int(b) == target_id},
                container_geoms,
            ):
                return q_over, q_in
        return None

    for _, yy, q_above, q_at, q_mid, q_up in sorted(grasps, key=lambda grasp: grasp[0]):  # noqa: B007
        if (drop := plan_drop(yy, q_at, q_up)) is not None:
            break
    else:
        return None, "drop_unreachable_or_collision"

    q_over, q_in = drop
    q_at_c = q_at.copy()
    q_at_c[5] = lo[5]
    q_in_o = q_in.copy()
    q_in_o[5] = OPEN_RAD
    q_over_o = q_over.copy()
    q_over_o[5] = OPEN_RAD

    waypoints: list[tuple[str, np.ndarray, float]] = [
        ("approach", q_above, 1.2),
        ("descend", q_at, 0.9),
        ("close", q_at_c, 0.7),
        ("close", q_at_c, 0.3),
        ("lift", q_mid, 0.7),
        ("lift", q_up, 0.7),
        ("carry", q_over, 1.2),
        ("lower", q_in, 0.7),
        ("release", q_in_o, 0.5),
        ("retract", q_over_o, 0.7),
    ]

    segments: list[_Segment] = []
    cur_u = _to_units_vec(_clamp_rad(q_start, lo, hi), limits)
    for phase, q_rad, min_sec in waypoints:
        end_u = _to_units_vec(_clamp_rad(q_rad, lo, hi), limits)
        max_dq = float(np.max(np.abs(end_u - cur_u)))
        speed_sec = (math.pi / 2.0) * max_dq / SAFE_SPEED_UNITS_PER_S
        seconds = max(min_sec, speed_sec) * max(1.0, (stretch or {}).get(phase, 1.0))
        n_ticks = max(1, int(math.ceil(seconds * CONTROL_HZ)))
        segments.append(_Segment(phase=phase, start_units=cur_u, end_units=end_u, n_ticks=n_ticks))
        cur_u = end_u

    return ExpertEpisode(segments), None

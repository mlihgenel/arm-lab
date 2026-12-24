"""Tests for the simulation cube scene, placement, and scene_id."""

from __future__ import annotations

import math

import pytest

from armlab.hw.mock import REST_POSE
from armlab.sim import scene, units


def test_same_seed_repeats_and_1000_seeds_are_valid():
    p1 = scene.sample_cube_pose(seed=42)
    p2 = scene.sample_cube_pose(seed=42)
    assert p1 == p2

    poses = [scene.sample_cube_pose(seed=s) for s in range(1000)]
    for x, y, yaw in poses:
        assert scene.REACH_X_MIN <= x <= scene.REACH_X_MAX
        assert scene.REACH_Y_MIN <= y <= scene.REACH_Y_MAX
        assert not (x >= scene.FAR_CORNER_X and y <= scene.FAR_CORNER_Y)
        assert -math.pi <= yaw <= math.pi
        assert not scene.overlaps_bin(x, y)
        assert not scene.overlaps_arm_base(x, y)


def test_scene_id_ignores_seed_and_changes_with_dimensions(monkeypatch):
    id_a = scene.compute_scene_id()
    id_b = scene.compute_scene_id()
    assert id_a == id_b
    monkeypatch.setattr(scene, "CUBE_HALF", scene.CUBE_HALF + 0.001)
    assert scene.compute_scene_id() != id_a
    monkeypatch.undo()
    monkeypatch.setattr(scene, "TABLE_RGBA", (0.5, 0.5, 0.5, 1.0))
    assert scene.compute_scene_id() != id_a


def test_mujoco_scene_loads_rest_pose_and_cube_stays_still():
    mujoco = pytest.importorskip("mujoco")

    xml = scene.build_scene_xml(seed=1000)
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)

    limits = scene.joint_limits(model)
    rest_rad = units.positions_to_radians(REST_POSE, limits)
    for name, rad in rest_rad.items():
        jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name)
        qadr = model.jnt_qposadr[jid]
        data.qpos[qadr] = rad
    scene.hold(model, data)

    mujoco.mj_forward(model, data)
    # Check no deep penetration at REST_POSE
    for i in range(data.ncon):
        assert data.contact[i].dist > -0.005

    cube_jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, scene.CUBE_JOINT)
    cube_adr = model.jnt_qposadr[cube_jid]
    start_xyz = data.qpos[cube_adr : cube_adr + 3].copy()

    steps = int(2.0 / model.opt.timestep)
    for _ in range(steps):
        mujoco.mj_step(model, data)

    end_xyz = data.qpos[cube_adr : cube_adr + 3].copy()
    assert float(((end_xyz - start_xyz) ** 2).sum() ** 0.5) < 0.005


def test_three_overview_angles_direction_and_framing():
    mujoco = pytest.importorskip("mujoco")
    import numpy as np

    assert scene.OVERVIEW_ANGLES == ("behind", "side", "top")
    assert scene.DEFAULT_OVERVIEW_ANGLE == "behind"

    xml = scene.build_scene_xml(seed=1000)
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)

    def project(cam_name: str, pt: tuple[float, float, float] | np.ndarray) -> tuple[float, float]:
        cid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_CAMERA, cam_name)
        pos = data.cam_xpos[cid]
        mat = data.cam_xmat[cid].reshape(3, 3)
        rel = mat.T @ (np.asarray(pt) - pos)
        assert rel[2] < 0
        fy = 240.0 / math.tan(math.radians(model.cam_fovy[cid]) / 2.0)
        return (320.0 + fy * (rel[0] / -rel[2]), 240.0 - fy * (rel[1] / -rel[2]))

    # 1. behind: +x (forward) -> UP (v decreases), +y (left) -> LEFT (u decreases)
    u0, v0 = project("behind", (0.20, 0.0, 0.0))
    ux, vx = project("behind", (0.25, 0.0, 0.0))
    uy, vy = project("behind", (0.20, 0.05, 0.0))
    assert vx < v0
    assert uy < u0

    # top: +x (forward) -> straight UP (u roughly constant, v decreases)
    tu0, tv0 = project("top", (0.20, 0.0, 0.0))
    tux, tvx = project("top", (0.25, 0.0, 0.0))
    assert abs(tux - tu0) < 2.0
    assert tvx < tv0

    # 2. All three angles frame cube reach area and bin corners
    bx, by, bz = scene.BIN_POS
    hx = scene.BIN_INNER[0] / 2 + scene.BIN_WALL_THICKNESS
    hy = scene.BIN_INNER[1] / 2 + scene.BIN_WALL_THICKNESS
    hz = scene.BIN_BOTTOM_THICKNESS + scene.BIN_WALL_HEIGHT
    workspace_pts = [
        (scene.REACH_X_MIN, scene.REACH_Y_MIN, 0.0),
        (scene.REACH_X_MIN, scene.REACH_Y_MAX, 0.0),
        (scene.REACH_X_MAX, scene.REACH_Y_MIN, 0.0),
        (scene.REACH_X_MAX, scene.REACH_Y_MAX, 0.0),
        (bx - hx, by - hy, 0.0),
        (bx + hx, by + hy, hz),
    ]
    for angle in scene.OVERVIEW_ANGLES:
        for pt in workspace_pts:
            u, v = project(angle, pt)
            assert 10.0 <= u <= 630.0
            assert 10.0 <= v <= 470.0

    # 3. nothing to look at is under the wrist picture in the top right corner
    for angle in scene.OVERVIEW_ANGLES:
        for pt in workspace_pts:
            u, v = project(angle, pt)
            assert not (u > 640 - scene.INSET_SPAN[0] and v < scene.INSET_SPAN[1]), (angle, pt)

    # 4. behind: a gripper 20 cm above any of these stays in the picture, and the 3 cm cube is large
    for x, y, _ in workspace_pts:
        u, v = project("behind", (x, y, 0.20))
        assert 10.0 <= u <= 630.0 and 10.0 <= v <= 470.0
    low, high = project("behind", (0.20, 0.0, 0.0)), project("behind", (0.20, 0.0, 0.03))
    assert low[1] - high[1] >= 18.0


def _resting_arm():
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed=7))
    data = mujoco.MjData(model)
    rest = units.positions_to_radians(REST_POSE, scene.joint_limits(model))
    for joint, rad in rest.items():
        data.joint(joint).qpos[0] = rad
    scene.hold(model, data)
    return mujoco, model, data


def test_a_goal_reaches_the_motors_late_as_on_the_real_arm():
    mujoco, model, data = _resting_arm()
    mujoco.mj_step(model, data, nstep=100)  # at rest, and not drawn to zero at the start
    start = data.joint("shoulder_pan").qpos[0]
    assert start == pytest.approx(math.radians(REST_POSE["shoulder_pan"]), abs=0.01)
    data.actuator("shoulder_pan").ctrl[0] = start + 0.3
    sent, waited = data.time, 0
    while abs(data.actuator("shoulder_pan").force[0]) < 1 and waited < 100:
        mujoco.mj_step(model, data)
        waited += 1
    late = data.time - sent - model.opt.timestep
    assert late == pytest.approx(scene.GOAL_DELAY_S, abs=1e-6)


def test_hold_is_at_once_and_drops_the_goals_on_their_way():
    mujoco, model, data = _resting_arm()
    mujoco.mj_step(model, data, nstep=100)
    start = data.joint("shoulder_pan").qpos[0]
    data.actuator("shoulder_pan").ctrl[0] = start + 1.0
    mujoco.mj_step(model, data, nstep=10)  # sent, not there yet
    scene.hold(model, data)
    mujoco.mj_step(model, data, nstep=100)
    assert data.joint("shoulder_pan").qpos[0] == pytest.approx(start, abs=0.005)


def test_scene_id_changes_with_the_response_of_the_arm(monkeypatch):
    before = scene.compute_scene_id()
    monkeypatch.setattr(scene, "GOAL_DELAY_S", 0.0)
    assert scene.compute_scene_id() != before

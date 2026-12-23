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
        aid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, name)
        data.ctrl[aid] = rad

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


def test_overview_camera_frames_upright_side_arm_and_bin():
    mujoco = pytest.importorskip("mujoco")
    import numpy as np

    xml = scene.build_scene_xml(seed=1000)
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    lims = scene.joint_limits(model)
    qidx = {
        j: int(model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, j)])
        for j in lims
    }
    gid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "gripperframe")
    cid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_CAMERA, scene.OVERVIEW_CAMERA)

    def project(pt: tuple[float, float, float] | np.ndarray) -> tuple[float, float]:
        pos = data.cam_xpos[cid]
        mat = data.cam_xmat[cid].reshape(3, 3)
        rel = mat.T @ (np.asarray(pt) - pos)
        assert rel[2] < 0
        fy = 240.0 / math.tan(math.radians(model.cam_fovy[cid]) / 2.0)
        return (320.0 + fy * (rel[0] / -rel[2]), 240.0 - fy * (rel[1] / -rel[2]))

    poses = [
        {},
        {"shoulder_lift": lims["shoulder_lift"][0]},
        {"shoulder_pan": lims["shoulder_pan"][0]},
        {"shoulder_pan": lims["shoulder_pan"][1]},
        {"shoulder_pan": lims["shoulder_pan"][0], "shoulder_lift": lims["shoulder_lift"][0]},
        {"shoulder_pan": lims["shoulder_pan"][1], "shoulder_lift": lims["shoulder_lift"][0]},
    ]
    for p in poses:
        data.qpos[:] = 0.0
        for j, v in p.items():
            data.qpos[qidx[j]] = v
        mujoco.mj_forward(model, data)
        u, v = project(data.site_xpos[gid])
        assert 10.0 <= u <= 630.0
        assert 10.0 <= v <= 470.0

    bx, by, bz = scene.BIN_POS
    hx = scene.BIN_INNER[0] / 2 + scene.BIN_WALL_THICKNESS
    hy = scene.BIN_INNER[1] / 2 + scene.BIN_WALL_THICKNESS
    hz = scene.BIN_BOTTOM_THICKNESS + scene.BIN_WALL_HEIGHT
    for dx in (-hx, hx):
        for dy in (-hy, hy):
            for dz in (0.0, hz):
                u, v = project((bx + dx, by + dy, bz + dz))
                assert 10.0 <= u <= 630.0
                assert 10.0 <= v <= 470.0


def test_three_overview_angles_direction_and_framing():
    mujoco = pytest.importorskip("mujoco")
    import numpy as np

    assert scene.OVERVIEW_ANGLES == ("behind", "side", "top")
    assert scene.DEFAULT_OVERVIEW_ANGLE == "behind"

    xml = scene.build_scene_xml(seed=1000)
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    lims = scene.joint_limits(model)
    qidx = {
        j: int(model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, j)])
        for j in lims
    }
    gid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "gripperframe")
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

    # 3. behind frames upright and side arm poses
    for p in (
        {},
        {"shoulder_lift": lims["shoulder_lift"][0]},
        {"shoulder_pan": lims["shoulder_pan"][0]},
        {"shoulder_pan": lims["shoulder_pan"][1]},
        {"shoulder_pan": lims["shoulder_pan"][0], "shoulder_lift": lims["shoulder_lift"][0]},
        {"shoulder_pan": lims["shoulder_pan"][1], "shoulder_lift": lims["shoulder_lift"][0]},
    ):
        data.qpos[:] = 0.0
        for j, v in p.items():
            data.qpos[qidx[j]] = v
        mujoco.mj_forward(model, data)
        u, v = project("behind", data.site_xpos[gid])
        assert 10.0 <= u <= 630.0
        assert 10.0 <= v <= 470.0

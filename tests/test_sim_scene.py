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

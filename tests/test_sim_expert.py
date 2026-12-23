"""Tests for the simulation expert trajectory planner."""

from __future__ import annotations

import pytest

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import expert, scene, units


def test_20261225_jaw_does_not_hit_holder():
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(20261225, scene="pencil"))
    data = mujoco.MjData(model)
    ep, reason = expert.plan_episode(model, data, scene="pencil")
    assert ep is not None, reason

    probe = mujoco.MjData(model)
    limits = scene.joint_limits(model)
    holder_body = int(model.body("holder").id)
    target_body = int(model.body("pencil").id)
    world_body = int(model.body("world").id)
    arm_geoms = {
        i
        for i, b in enumerate(model.geom_bodyid)
        if int(b) not in (world_body, holder_body, target_body)
    }
    holder_geoms = {i for i, b in enumerate(model.geom_bodyid) if int(b) == holder_body}

    qadr = {
        j: int(model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, j)])
        for j in JOINTS
    }
    while (target := ep.step()) is not None:
        if ep.phase not in ("approach", "descend", "close"):
            continue
        rad = units.positions_to_radians(target, limits)
        for j, val in rad.items():
            probe.qpos[qadr[j]] = val
        mujoco.mj_forward(model, probe)
        for g0, g1 in probe.contact.geom.tolist():
            assert not (
                (g0 in arm_geoms and g1 in holder_geoms) or (g1 in arm_geoms and g0 in holder_geoms)
            )


def test_unreachable_pose_returns_none_and_reason():
    mujoco = pytest.importorskip("mujoco")
    xml = scene.build_scene_xml(0, scene="pencil", cube_pose=(0.45, -0.35, 0.0))
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    ep, reason = expert.plan_episode(model, data, scene="pencil")
    assert ep is None
    assert isinstance(reason, str) and len(reason) > 0


def test_speed_limit_140_units_per_sec():
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(20261224, scene="pencil"))
    data = mujoco.MjData(model)
    ep, reason = expert.plan_episode(model, data, scene="pencil")
    assert ep is not None, reason

    prev = ep.step()
    assert prev is not None
    while (cur := ep.step()) is not None:
        for j in JOINTS:
            speed = abs(cur[j] - prev[j]) * expert.CONTROL_HZ
            assert speed <= expert.MAX_SPEED_UNITS_PER_S + 1e-6, (j, speed)
        prev = cur


def test_same_seed_produces_identical_targets():
    mujoco = pytest.importorskip("mujoco")
    targets_a = []
    targets_b = []
    for out in (targets_a, targets_b):
        model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(20261224, scene="pencil"))
        data = mujoco.MjData(model)
        ep, reason = expert.plan_episode(model, data, scene="pencil")
        assert ep is not None, reason
        while (t := ep.step()) is not None:
            out.append(t)
    assert targets_a == targets_b


@pytest.mark.parametrize("scene_name", ["cube", "pencil"])
def test_full_episode_puts_target_in_container(scene_name: str):
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(20261224, scene=scene_name))
    data = mujoco.MjData(model)
    limits = scene.joint_limits(model)
    qadr = {
        j: int(model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, j)])
        for j in JOINTS
    }
    act = {j: int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, j)) for j in JOINTS}
    for j, rad in units.positions_to_radians(REST_POSE, limits).items():
        data.qpos[qadr[j]] = rad
        data.ctrl[act[j]] = rad
    mujoco.mj_forward(model, data)

    ep, reason = expert.plan_episode(model, data, scene=scene_name)
    assert ep is not None, reason

    tick_steps = max(1, int(round((1.0 / expert.CONTROL_HZ) / float(model.opt.timestep))))
    in_bin = scene.InBin(model, scene=scene_name)
    while (target := ep.step()) is not None:
        for j, rad in units.positions_to_radians(target, limits).items():
            data.ctrl[act[j]] = rad
        mujoco.mj_step(model, data, nstep=tick_steps)
        in_bin.update(data)

    settled = False
    for _ in range(int(round(2.0 * expert.CONTROL_HZ))):
        mujoco.mj_step(model, data, nstep=tick_steps)
        if in_bin.update(data):
            settled = True
            break
    assert settled

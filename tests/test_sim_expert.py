"""Tests for the simulation expert trajectory planner."""

from __future__ import annotations

import math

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


REAL_START = dict(zip(JOINTS, (14.9, -97.0, 92.1, 64.3, 12.1, 13.5), strict=True))


def _pencil_bench(seed: int, turn: int = 270):
    """The pencil scene with the arm where the real recordings begin."""
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed, scene="pencil"))
    gripper = model.body("gripper").id
    model.body_quat[gripper] = scene.turned(model.body_quat[gripper].copy(), turn)
    data = mujoco.MjData(model)
    for joint, rad in units.positions_to_radians(REAL_START, scene.joint_limits(model)).items():
        data.joint(joint).qpos[0] = rad
    assert scene.reset_object(model, data, mujoco.MjData(model), seed, scene="pencil") is not None
    scene.hold(model, data)
    mujoco.mj_forward(model, data)
    return mujoco, model, data


@pytest.mark.parametrize("seed", range(1000, 1006))
def test_the_carried_pencil_clears_the_holder_and_is_let_go_leaning(seed: int):
    mujoco, model, data = _pencil_bench(seed)
    ep, reason = expert.plan_episode(model, data, scene="pencil")
    assert ep is not None, reason
    limits = scene.joint_limits(model)
    pencil, holder = (int(model.body(name).id) for name in ("pencil", "holder"))
    tick = 0
    released = None
    while (target := ep.step()) is not None:
        for joint, rad in units.positions_to_radians(target, limits).items():
            data.ctrl[model.actuator(joint).id] = rad
        tick += 1
        while data.time < tick / expert.CONTROL_HZ - 1e-9:
            mujoco.mj_step(model, data)
        if ep.phase == "carry":
            touching = {
                frozenset(int(model.geom_bodyid[g]) for g in pair)
                for pair in data.contact.geom.tolist()
            }
            assert frozenset((pencil, holder)) not in touching
        if ep.phase == "release" and released is None:
            released = data.body("pencil").xmat.reshape(3, 3).copy()
    assert released is not None
    # tip (+x) forward and up: 37 to 54 degrees in the recordings
    assert released[0, 0] > 0.4
    assert 25 < math.degrees(math.asin(released[2, 0])) < 65


def test_stretching_a_phase_only_makes_it_longer():
    _, model, data = _pencil_bench(1000)
    ticks: dict[float, dict[str, int]] = {}
    for stretch in (1.0, 2.0):
        ep, reason = expert.plan_episode(
            model, data, scene="pencil", stretch={"carry": stretch, "release": stretch}
        )
        assert ep is not None, reason
        ticks[stretch] = count = {}
        while ep.step() is not None:
            count[ep.phase] = count.get(ep.phase, 0) + 1
    assert ticks[2.0]["carry"] == pytest.approx(2 * ticks[1.0]["carry"], abs=2)
    assert ticks[2.0]["release"] == pytest.approx(2 * ticks[1.0]["release"], abs=2)
    assert ticks[2.0]["approach"] == ticks[1.0]["approach"]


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
    scene.hold(model, data)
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

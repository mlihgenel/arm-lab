"""Tests for the simulation pencil-and-holder scene, placement, and scene_id."""

from __future__ import annotations

import io
import math

import pytest

from armlab.hw.mock import REST_POSE
from armlab.sim import protocol, scene, server, units

CUBE_SCENE_ID = "c2e48b494c6ae0b7"


def test_cube_scene_id_unchanged():
    assert scene.compute_scene_id() == CUBE_SCENE_ID
    assert scene.compute_scene_id(scene="cube") == CUBE_SCENE_ID


def test_unknown_scene_raises():
    with pytest.raises(ValueError, match="unknown scene"):
        scene.build_scene_xml(0, scene="unknown")
    with pytest.raises(ValueError, match="unknown scene"):
        scene.compute_scene_id(scene="unknown")
    buf = io.BytesIO()
    code = server.run_server(
        ["--seed", "1", "--scene", "unknown"], out_stream=buf, in_stream=io.BytesIO()
    )
    assert code != 0
    buf.seek(0)
    msg, _ = protocol.receive(buf)
    assert msg["type"] == "error"


def test_pencil_scene_id_differs_from_cube_and_ignores_seed():
    id_cube = scene.compute_scene_id(scene="cube")
    id_p1 = scene.compute_scene_id(scene="pencil")
    id_p2 = scene.compute_scene_id(scene="pencil")
    assert id_p1 == id_p2
    assert id_p1 != id_cube


def test_same_seed_repeats_and_1000_seeds_are_valid():
    p1 = scene.sample_pose(seed=42, scene="pencil")
    p2 = scene.sample_pose(seed=42, scene="pencil")
    assert p1 == p2

    poses = [scene.sample_pose(seed=s, scene="pencil") for s in range(1000)]
    for x, y, yaw in poses:
        assert scene.PENCIL_REACH_X_MIN <= x <= scene.PENCIL_REACH_X_MAX
        assert scene.PENCIL_REACH_Y_MIN <= y <= scene.PENCIL_REACH_Y_MAX
        assert scene.PENCIL_YAW_MIN <= yaw <= scene.PENCIL_YAW_MAX
        assert not scene.overlaps_arm_base(x, y, yaw=yaw, scene="pencil")
        assert not scene.overlaps_bin(x, y, yaw=yaw, scene="pencil")


def test_the_pencil_lies_like_in_the_recordings():
    """Measured in the 30 real episodes: the holder stands in front of the arm, the pencil lies
    between the two and points at it."""
    assert scene.HOLDER_POS[:2] == pytest.approx((0.40, -0.045), abs=0.02)
    poses = [scene.sample_pose(seed=s, scene="pencil") for s in range(1000)]
    assert min(p[0] for p in poses) < 0.162 and max(p[0] for p in poses) > 0.235
    assert min(p[1] for p in poses) < -0.109 and max(p[1] for p in poses) > -0.079
    assert min(p[2] for p in poses) < math.radians(-20)
    assert math.radians(15) < max(p[2] for p in poses) < math.radians(20)


def test_pencil_loads_rest_pose_and_stays_still_for_2s():
    mujoco = pytest.importorskip("mujoco")

    xml = scene.build_scene_xml(seed=1000, scene="pencil")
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
    for i in range(data.ncon):
        assert data.contact[i].dist > -0.005

    jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, scene.PENCIL_JOINT)
    adr = model.jnt_qposadr[jid]
    start_xyz = data.qpos[adr : adr + 3].copy()

    steps = int(2.0 / model.opt.timestep)
    for _ in range(steps):
        mujoco.mj_step(model, data)

    end_xyz = data.qpos[adr : adr + 3].copy()
    assert float(((end_xyz - start_xyz) ** 2).sum() ** 0.5) < 0.005


class _PencilBench:
    def __init__(self, seed: int = 1) -> None:
        self.mj = pytest.importorskip("mujoco")
        self.model = self.mj.MjModel.from_xml_string(scene.build_scene_xml(seed, scene="pencil"))
        self.data = self.mj.MjData(self.model)
        self.limits = scene.joint_limits(self.model)
        self.qadr = {
            j: int(
                self.model.jnt_qposadr[
                    self.mj.mj_name2id(self.model, self.mj.mjtObj.mjOBJ_JOINT, j)
                ]
            )
            for j in units.DEFAULT_LIMITS_RAD
        }
        self.padr = int(self.model.joint(scene.PENCIL_JOINT).qposadr[0])
        self.pvel = int(self.model.joint(scene.PENCIL_JOINT).dofadr[0])
        self.watch = scene.InBin(self.model, scene="pencil")
        self.set_arm(REST_POSE)

    def set_arm(self, pose: dict[str, float]) -> None:
        for j, rad in units.positions_to_radians(pose, self.limits).items():
            self.data.qpos[self.qadr[j]] = rad
        scene.hold(self.model, self.data)

    def put_pencil(self, x: float, y: float, z: float, yaw: float = 0.0) -> None:
        self.data.qpos[self.padr : self.padr + 7] = [
            x,
            y,
            z,
            math.cos(yaw / 2),
            0.0,
            0.0,
            math.sin(yaw / 2),
        ]
        self.data.qvel[self.pvel : self.pvel + 6] = 0.0
        self.mj.mj_forward(self.model, self.data)

    def step(self, seconds: float) -> bool:
        out = False
        for _ in range(int(round(seconds / self.model.opt.timestep))):
            self.mj.mj_step(self.model, self.data)
            out = self.watch.update(self.data)
        return out


def test_pencil_success_inside_edge_held_and_dropped_outside():
    bench = _PencilBench()
    hx, hy, hz = scene.HOLDER_POS
    in_z = hz + scene.HOLDER_BOTTOM_THICKNESS + scene.PENCIL_MAX_RADIUS + 0.002

    # 1. Inside holder, untouched, still for 0.5 s -> success
    bench.watch.reset()
    bench.put_pencil(hx, hy, in_z, yaw=math.pi / 4)
    assert not bench.step(0.3)
    assert bench.step(0.3)

    # 2. On the edge / rim of holder -> not inside
    bench.watch.reset()
    rim_x = hx + scene.HOLDER_INNER[0] / 2 + scene.HOLDER_WALL_THICKNESS / 2
    bench.put_pencil(
        rim_x, hy, hz + scene.HOLDER_BOTTOM_THICKNESS + scene.HOLDER_WALL_HEIGHT + 0.01
    )
    assert not bench.step(0.6)

    # 3. Dropped outside on the table -> not inside
    bench.watch.reset()
    bench.put_pencil(0.20, -0.05, scene.PENCIL_START_Z)
    assert not bench.step(0.6)

    # 4. Held by the arm inside the holder bounds -> not success while arm touches it
    bench.watch.reset()
    gid = bench.mj.mj_name2id(bench.model, bench.mj.mjtObj.mjOBJ_SITE, "gripperframe")
    # Put arm at rest and place pencil right on top of gripper tip inside holder check:
    # move arm toward holder or check contact directly
    bench.set_arm(
        {"shoulder_pan": -40.0, "shoulder_lift": 15.0, "elbow_flex": 10.0, "wrist_flex": 50.0}
    )
    bench.mj.mj_forward(bench.model, bench.data)
    tip = bench.data.site_xpos[gid].copy()
    bench.put_pencil(float(tip[0]), float(tip[1]), float(tip[2]))
    assert not bench.watch.update(bench.data)

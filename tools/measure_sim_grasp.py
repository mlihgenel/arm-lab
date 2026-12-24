"""Measure grasp and drop success rates in MuJoCo using ``armlab.sim.expert``.

Usage:
    python tools/measure_sim_grasp.py --scene pencil
    python tools/measure_sim_grasp.py --scene cube
"""

from __future__ import annotations

import argparse
import json
import math
import platform
from pathlib import Path

import mujoco
import numpy as np

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import expert, scene, units

HOLD_S = 2.0  # how long the target must stay in the gripper after it was lifted


def measure(
    scene_name: str,
    seed: int = 20261224,
    count: int = 20,
    img_dir: Path | None = None,
    gripper_turn: int = 0,
) -> dict[str, object]:
    """Run grasp + drop trials across ``count`` sampled poses and return summary."""
    scene.validate_scene(scene_name)
    model = mujoco.MjModel.from_xml_string(scene.build_scene_xml(seed, scene=scene_name))
    gripper = model.body("gripper").id
    model.body_quat[gripper] = scene.turned(model.body_quat[gripper].copy(), gripper_turn)
    data = mujoco.MjData(model)
    limits = scene.joint_limits(model)
    rest_rad = units.positions_to_radians(REST_POSE, limits)
    home = np.array([rest_rad[j] for j in JOINTS], dtype=np.float64)
    home[5] = expert.OPEN_RAD

    qa = np.array([model.joint(j).qposadr[0] for j in JOINTS])

    target_name = "cube" if scene_name == "cube" else "pencil"
    joint_name = scene.CUBE_JOINT if scene_name == "cube" else scene.PENCIL_JOINT
    start_z = scene.CUBE_START_Z if scene_name == "cube" else scene.PENCIL_START_Z
    target_id = int(model.body(target_name).id)
    gripper_id = int(model.body("gripper").id)
    fa = int(model.joint(joint_name).qposadr[0])
    fv = int(model.joint(joint_name).dofadr[0])

    tick_steps = max(1, int(round((1.0 / expert.CONTROL_HZ) / float(model.opt.timestep))))
    in_bin = scene.InBin(model, scene=scene_name)
    results = []
    ren = None

    for idx in range(count):
        used_seed = seed + idx
        x, y, yaw = scene.sample_pose(used_seed, scene=scene_name)
        mujoco.mj_resetData(model, data)
        data.qpos[qa] = home
        data.qpos[fa : fa + 7] = [
            x,
            y,
            start_z,
            math.cos(yaw / 2.0),
            0.0,
            0.0,
            math.sin(yaw / 2.0),
        ]
        data.qvel[fv : fv + 6] = 0.0
        scene.hold(model, data)
        mujoco.mj_forward(model, data)
        mujoco.mj_step(model, data, nstep=60)

        c = data.xpos[target_id].copy()
        if img_dir is not None and idx == 0:
            img_dir.mkdir(parents=True, exist_ok=True)
            from PIL import Image

            ren = ren or mujoco.Renderer(model, 480, 640)
            ren.update_scene(data, camera="behind")
            Image.fromarray(ren.render().copy()).save(img_dir / "table.png")

        ep, reason = expert.plan_episode(model, data, scene=scene_name)
        if ep is None:
            row = {
                "n": idx + 1,
                "seed": used_seed,
                "x": round(x, 3),
                "y": round(y, 3),
                "yaw_deg": round(math.degrees(yaw), 1),
                "plan_fail": reason,
                "grasp_ok": False,
                "drop_ok": False,
            }
            results.append(row)
            print(json.dumps(row))
            continue

        lift_rec: list[np.ndarray] = []
        imaged = False
        in_bin.reset()
        drop_ok = False

        def note(rec: list[np.ndarray] = lift_rec) -> None:
            R = data.xmat[gripper_id].reshape(3, 3)
            rel = R.T @ (data.xpos[target_id] - data.xpos[gripper_id])
            axis_g = R.T @ data.xmat[target_id].reshape(3, 3)[:, 0]
            rec.append(np.r_[data.xpos[target_id], rel, axis_g])

        held = False
        while (target := ep.step()) is not None:
            if ep.phase == "carry" and not held:
                held = True  # lifted: the arm stays there for a while before it goes on
                for _ in range(int(HOLD_S * expert.CONTROL_HZ)):
                    mujoco.mj_step(model, data, nstep=tick_steps)
                    note()
            if ep.phase == "lift" and not imaged and img_dir is not None and idx == 0:
                imaged = True
                from PIL import Image

                ren = ren or mujoco.Renderer(model, 480, 640)
                for cam, fname in (("top", "top.png"), ("wrist_cam", "wrist.png")):
                    ren.update_scene(data, camera=cam)
                    Image.fromarray(ren.render().copy()).save(img_dir / fname)

            for j, rad in units.positions_to_radians(target, limits).items():
                data.ctrl[model.actuator(j).id] = rad
            mujoco.mj_step(model, data, nstep=tick_steps)
            if ep.phase == "lift":
                note()
            if in_bin.update(data):
                drop_ok = True

        if not drop_ok:
            for _ in range(int(round(3.0 * expert.CONTROL_HZ))):
                mujoco.mj_step(model, data, nstep=tick_steps)
                if in_bin.update(data):
                    drop_ok = True
                    break

        lift_arr = np.array(lift_rec)
        raised_mm = float((lift_arr[-1, 2] - c[2]) * 1e3) if len(lift_arr) else 0.0
        if len(lift_arr):
            delta_rel = lift_arr[-1, 3:6] - lift_arr[0, 3:6]
            lift_slip_mm = float(abs(np.dot(lift_arr[-1, 6:9], delta_rel)) * 1e3)
        else:
            lift_slip_mm = 0.0
        grasp_ok = bool(np.isfinite(data.qpos).all() and raised_mm >= 95.0 and lift_slip_mm <= 5.0)
        row = {
            "n": idx + 1,
            "seed": used_seed,
            "x": round(x, 3),
            "y": round(y, 3),
            "yaw_deg": round(math.degrees(yaw), 1),
            "raised_mm": round(raised_mm, 1),
            "lift_slip_mm": round(lift_slip_mm, 2),
            "grasp_ok": grasp_ok,
            "drop_ok": drop_ok,
        }
        results.append(row)
        print(json.dumps(row))

    if ren is not None:
        ren.close()

    grasp_count = sum(1 for r in results if r["grasp_ok"])
    drop_count = sum(1 for r in results if r["drop_ok"])
    summary = {
        "scene": scene_name,
        "mujoco": mujoco.__version__,
        "python": platform.python_version(),
        "timestep": float(model.opt.timestep),
        "grasp_ok": grasp_count,
        "drop_ok": drop_count,
        "total": count,
    }
    print(f"SUMMARY {json.dumps(summary)}")
    return {"summary": summary, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", default="pencil", choices=scene.SCENES)
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--gripper-turn", type=int, default=0, choices=scene.GRIPPER_TURNS)
    parser.add_argument("--img-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    measure(args.scene, args.seed, args.count, args.img_dir, args.gripper_turn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

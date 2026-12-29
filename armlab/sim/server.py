"""MuJoCo simulation subprocess (``python -m armlab.sim.server``).

Real-time physics runs in the main thread without ever waiting on the pipe or renderer.
A background reader thread receives ``goal``, ``hold``, ``torque``, ``reset``, ``ping`` and
``close``; a renderer thread copies ``qpos`` into its own ``MjData`` and renders recording cameras
first (dropping ``overview`` frames under load); a sender thread emits ~100 Hz ``state`` messages.
"""

from __future__ import annotations

import argparse
import logging
import os
import random
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.installation import how_to_add
from armlab.sim import protocol, scene, scenebuild, scenefile, units
from armlab.sim.scenestore import read_scene

log = logging.getLogger("armlab.sim.server")

STATE_HZ = 100.0
SILENCE_TIMEOUT_S = 0.2
MAX_CATCHUP_S = 0.05
LOOK_S = 0.002  # simulated time between two looks at the table: each one waits for other threads
OVERVIEW_FPS = 30.0
OVERVIEW_MIN_FPS = 10.0
OVERVIEW_IDLE_FPS = 4.0  # nobody looks: only so often that the picture is not old
OVERVIEW_MAX_AGE_S = 0.10
SLOW_RENDER_S = 0.015


def draw_rate(camera_fps: float) -> float:
    """How often a recorded camera is drawn. Its frames are read ``camera_fps`` times a second by
    another process's clock: at that same rate, reads near an arrival got one picture twice."""
    return 2.0 * camera_fps


def schedule_next_due(
    prev_due: float,
    copied_at: float,
    rendered_at: float,
    fps: float,
    is_recording: bool,
    *,
    slow_render_s: float = SLOW_RENDER_S,
    slow_overview_period_s: float = 1.0 / OVERVIEW_MIN_FPS,
) -> float:
    """Compute the next render deadline, throttling ``overview`` to 10 fps after slow renders."""
    period = 1.0 / fps
    nxt = max(rendered_at, prev_due + period)
    if not is_recording and rendered_at - copied_at > slow_render_s:
        nxt = max(nxt, rendered_at + slow_overview_period_s)
    return nxt


def pick_render_target(
    targets: list[tuple[str, str, int, int, float, bool]],
    next_due: dict[str, float],
    last_rendered: dict[str, float],
    now: float,
    *,
    overview_max_age_s: float = OVERVIEW_MAX_AGE_S,
) -> tuple[tuple[str, str, int, int, float, bool] | None, float]:
    """Choose the next due camera target, prioritizing recording without starving ``overview``."""
    due = [t for t in targets if now >= next_due[t[0]]]
    if not due:
        soonest = min(next_due.values())
        return None, min(0.01, max(0.001, soonest - now))
    overdue_overview = [
        t for t in due if not t[5] and now - last_rendered.get(t[0], now) >= overview_max_age_s
    ]
    if overdue_overview:
        return overdue_overview[0], 0.0
    due.sort(key=lambda t: (not t[5], next_due[t[0]]))
    return due[0], 0.0


def parse_camera_specs(specs: list[str]) -> list[tuple[str, str, int, int, int]]:
    """Parse ``name:source:WxH@fps`` camera specifications."""
    out: list[tuple[str, str, int, int, int]] = []
    seen: set[str] = set()
    for spec in specs:
        parts = spec.split(":")
        if len(parts) < 3:
            raise ValueError(f"invalid camera spec {spec!r}; expected name:source:WxH@fps")
        name = parts[0].strip()
        dim_part = parts[-1].strip()
        source = ":".join(parts[1:-1]).strip()
        if not name or name == scene.OVERVIEW_CAMERA:
            raise ValueError(f"camera name {name!r} is reserved")
        if name in seen:
            raise ValueError(f"duplicate camera name {name!r}")
        if source not in scene.RECORDED_CAMERAS:
            known = sorted(scene.RECORDED_CAMERAS)
            raise ValueError(f"unknown sim camera source {source!r}; expected one of {known}")
        if "@" in dim_part:
            wh_s, fps_s = dim_part.split("@", 1)
            fps = max(1, int(fps_s))
        else:
            wh_s, fps = dim_part, 30
        w_s, h_s = wh_s.lower().split("x", 1)
        w, h = int(w_s), int(h_s)
        if w <= 0 or h <= 0:
            raise ValueError(f"invalid camera size {w}x{h}")
        seen.add(name)
        out.append((name, source, w, h, fps))
    return out


def _add_depth_cue(mujoco: Any, scn: Any, tip: np.ndarray) -> None:
    """Add a translucent ring on the table and a vertical drop line under the gripper tip."""
    x, y, z = float(tip[0]), float(tip[1]), float(tip[2])
    floor_z = 0.001
    if scn.ngeom < scn.maxgeom:
        g = scn.geoms[scn.ngeom]
        mujoco.mjv_initGeom(
            g,
            mujoco.mjtGeom.mjGEOM_CYLINDER,
            np.array([0.022, 0.0008, 0.0], dtype=np.float64),
            np.array([x, y, floor_z], dtype=np.float64),
            np.eye(3, dtype=np.float64).ravel(),
            np.array([0.1, 0.65, 0.95, 0.45], dtype=np.float32),
        )
        scn.ngeom += 1
    if z > floor_z + 0.004 and scn.ngeom < scn.maxgeom:
        g = scn.geoms[scn.ngeom]
        mujoco.mjv_initGeom(
            g,
            mujoco.mjtGeom.mjGEOM_LINE,
            np.zeros(3, dtype=np.float64),
            np.zeros(3, dtype=np.float64),
            np.eye(3, dtype=np.float64).ravel(),
            np.array([0.1, 0.65, 0.95, 0.75], dtype=np.float32),
        )
        mujoco.mjv_connector(
            g,
            mujoco.mjtGeom.mjGEOM_LINE,
            2.0,
            np.array([x, y, floor_z], dtype=np.float64),
            np.array([x, y, z], dtype=np.float64),
        )
        scn.ngeom += 1


def _overlay_pip(overview: np.ndarray, rec_rgb: np.ndarray) -> np.ndarray:
    """Copy ``overview`` with a small wrist picture in its top right corner."""
    (pip_w, pip_h), m, b = scene.INSET_SIZE, scene.INSET_MARGIN, scene.INSET_BORDER
    out = overview.copy()
    height, width = out.shape[:2]
    if height < scene.INSET_SPAN[1] or width < scene.INSET_SPAN[0]:
        return out
    ys = np.linspace(0, rec_rgb.shape[0] - 1, pip_h, dtype=np.intp)
    xs = np.linspace(0, rec_rgb.shape[1] - 1, pip_w, dtype=np.intp)
    left = width - scene.INSET_SPAN[0]
    out[m : m + pip_h + 2 * b, left : left + pip_w + 2 * b] = 245
    out[m + b : m + b + pip_h, left + b : left + b + pip_w] = rec_rgb[np.ix_(ys, xs)]
    return out


def _exit_process(out: BinaryIO, code: int, *, flush_out: bool = True) -> int:
    if flush_out:
        try:
            if not getattr(out, "closed", False):
                out.flush()
        except (OSError, ValueError):
            pass
    try:
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    os._exit(code)
    return code  # unreachable


def run_server(
    argv: list[str] | None = None,
    *,
    out_stream: BinaryIO | None = None,
    in_stream: BinaryIO | None = None,
) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--scene", default=scene.DEFAULT_SCENE)
    # A scene of the user, and which version of it the agent has read.
    parser.add_argument("--scene-file", type=Path, default=None)
    parser.add_argument("--scene-revision", default="")
    parser.add_argument("--camera", action="append", default=[])
    parser.add_argument(
        "--angle", default=scene.DEFAULT_OVERVIEW_ANGLE, choices=scene.OVERVIEW_ANGLES
    )
    parser.add_argument("--gripper-turn", type=int, default=0, choices=scene.GRIPPER_TURNS)
    args = parser.parse_args(argv)

    out = out_stream if out_stream is not None else os.fdopen(os.dup(1), "wb")
    if out_stream is None:
        os.dup2(2, 1)
    inp = in_stream if in_stream is not None else sys.stdin.buffer

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s", stream=sys.stderr)

    try:
        user_scene = None
        if args.scene_file is not None:
            user_scene = read_scene(args.scene_file)
            if scenefile.revision(user_scene) != args.scene_revision:
                raise ValueError(f"the scene {args.scene!r} was changed just now; connect again")
        table = scenebuild.setup(args.scene, user_scene)
        cameras = parse_camera_specs(args.camera)
    except (ValueError, LookupError) as exc:
        protocol.send(out, {"type": protocol.MSG_ERROR, "message": str(exc)})
        return 1

    try:
        import mujoco
    except ImportError:
        protocol.send(
            out,
            {
                "type": protocol.MSG_ERROR,
                "message": f"Simulation needs MuJoCo: {how_to_add('sim')}",
            },
        )
        return 1

    if hasattr(mujoco, "set_mju_user_warning"):
        mujoco.set_mju_user_warning(lambda msg: log.warning("mujoco: %s", msg))

    render_targets: list[tuple[str, str, int, int, float, bool]] = [
        (name, table.cameras[src], w, h, draw_rate(fps), True) for name, src, w, h, fps in cameras
    ]
    render_targets.append(
        (scene.OVERVIEW_CAMERA, scene.OVERVIEW_CAMERA, 640, 480, OVERVIEW_FPS, False)
    )
    max_w = max(t[2] for t in render_targets)
    max_h = max(t[3] for t in render_targets)

    seed = args.seed if args.seed is not None else scene.any_seed(random.SystemRandom())
    log.info("sim server starting (seed=%d)", seed)

    try:
        xml = table.xml(seed, max_w, max_h)
        model = mujoco.MjModel.from_xml_string(xml)
        data = mujoco.MjData(model)
        limits = scene.joint_limits(model)
    except Exception as exc:  # noqa: BLE001
        protocol.send(out, {"type": protocol.MSG_ERROR, "message": f"scene load failed: {exc}"})
        return 1

    # Map joints and actuators
    qpos_idx = {
        j: int(model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, j)])
        for j in JOINTS
    }
    act_idx = {j: int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, j)) for j in JOINTS}
    orig_gain = model.actuator_gainprm[:, 0].copy()
    gripper_site_id = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "gripperframe"))
    orig_bias = model.actuator_biasprm[:, 1:3].copy()

    gripper_body = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "gripper"))
    gripper_quat = model.body_quat[gripper_body].copy()
    scene.turn_gripper(model, gripper_quat, args.gripper_turn)

    rest_rad = units.positions_to_radians(REST_POSE, limits)
    for j, rad in rest_rad.items():
        data.qpos[qpos_idx[j]] = rad
    scene.hold(model, data)
    reset_probe = mujoco.MjData(model)
    try:
        seed = table.begin(model, data, reset_probe, seed)
    except scenebuild.NoPlace as exc:
        protocol.send(out, {"type": protocol.MSG_ERROR, "message": f"the scene is full: {exc}"})
        return 1
    mujoco.mj_forward(model, data)

    render_ready = threading.Event()
    render_error: list[str] = []

    state_lock = threading.Lock()
    state_cond = threading.Condition(state_lock)
    cmd_lock = threading.Lock()
    stopped = threading.Event()
    fatal_error: str | None = None
    fatal_sent = threading.Event()

    # Command state shared with reader thread
    pending_goal: tuple[int, dict[str, float]] | None = None
    pending_ctrls: list[dict[str, Any]] = []
    overview_watched = True  # a client that does not say it may be looking
    last_msg_at = time.monotonic()

    # Physics snapshot shared with renderer & sender
    applied_seq = 0
    cube_seed, cube_resets, cube_seq = seed, 0, 0  # seq: the command that put the target there
    cube_in_bin = table.success(model)
    success = False
    active_angle = args.angle
    latest_qpos = {j: float(data.qpos[qpos_idx[j]]) for j in JOINTS}
    full_qpos = data.qpos.copy()
    # Bodies that move freely, and where qpos has their position and turn (w, x, y, z).
    free_bodies = {
        model.body(int(model.jnt_bodyid[j])).name: int(model.jnt_qposadr[j])
        for j in range(model.njnt)
        if model.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE
    }
    clock = (float(data.time), time.perf_counter())  # simulated time and the wall time it is for
    latest_frames: dict[
        str, tuple[np.ndarray, float, int, int]
    ] = {}  # name -> (rgb, copied_at, stamp, cube resets when drawn)
    sent_stamps: dict[str, int] = {}
    on_gripper = scene.RECORDED_CAMERAS["sim://gripper"]
    inset_name = next((t[0] for t in render_targets if t[5] and t[1] == on_gripper), None)

    def reader_loop() -> None:
        nonlocal pending_goal, last_msg_at, overview_watched
        try:
            while not stopped.is_set():
                msg, _ = protocol.receive(inp)
                now = time.monotonic()
                mtype = msg.get("type")
                with cmd_lock:
                    last_msg_at = now
                    overview_watched = bool(msg.get("watched", True))
                    if mtype == protocol.MSG_CLOSE:
                        stopped.set()
                        return
                    if mtype == protocol.MSG_PING:
                        continue
                    seq = int(msg.get("seq", 0))
                    if mtype == protocol.MSG_GOAL:
                        pos = msg.get("positions") or {}
                        pending_goal = (seq, {j: float(v) for j, v in pos.items() if j in JOINTS})
                    elif mtype in (
                        protocol.MSG_HOLD,
                        protocol.MSG_TORQUE,
                        protocol.MSG_ANGLE,
                        protocol.MSG_GRIPPER,
                        protocol.MSG_RESET,
                    ):
                        if mtype in (protocol.MSG_HOLD, protocol.MSG_TORQUE):
                            pending_goal = None
                        pending_ctrls.append(msg)
        except (EOFError, OSError, ValueError):
            stopped.set()

    def render_loop() -> None:
        renderers: dict[tuple[int, int], Any] = {}
        try:
            for _, _, w, h, _, _ in render_targets:
                if (h, w) not in renderers:
                    renderers[(h, w)] = mujoco.Renderer(model, height=h, width=w)
        except Exception as exc:  # noqa: BLE001
            for r in renderers.values():
                r.close()
            render_error.append(str(exc))
            render_ready.set()
            return
        render_ready.set()

        render_data = mujoco.MjData(model)
        stamps = {t[0]: 0 for t in render_targets}
        t_init = time.perf_counter()
        next_due = {t[0]: t_init for t in render_targets}
        last_rendered = {t[0]: t_init for t in render_targets}
        try:
            while not stopped.is_set():
                now = time.perf_counter()
                target, wait_s = pick_render_target(render_targets, next_due, last_rendered, now)
                if target is None:
                    time.sleep(wait_s)
                    continue
                name, cam_name, w, h, fps, is_rec = target

                with state_lock:
                    render_data.qpos[:] = full_qpos
                    drawn_resets = cube_resets
                    angle_now = active_angle
                    rec_thumb_src = (
                        latest_frames[inset_name][0]
                        if not is_rec and inset_name in latest_frames
                        else None
                    )
                    copied_at = time.perf_counter()
                mujoco.mj_forward(model, render_data)
                ren = renderers[(h, w)]
                ren.update_scene(render_data, camera=cam_name if is_rec else angle_now)
                if not is_rec and gripper_site_id >= 0:
                    _add_depth_cue(mujoco, ren.scene, render_data.site_xpos[gripper_site_id])
                rgb = np.ascontiguousarray(ren.render(), dtype=np.uint8)
                if not is_rec and rec_thumb_src is not None:
                    rgb = _overlay_pip(rgb, rec_thumb_src)
                rendered_at = time.perf_counter()
                stamps[name] += 1
                last_rendered[name] = rendered_at
                with state_lock:
                    latest_frames[name] = (rgb, copied_at, stamps[name], drawn_resets)
                if not is_rec and not overview_watched:
                    fps = OVERVIEW_IDLE_FPS
                next_due[name] = schedule_next_due(
                    next_due[name], copied_at, rendered_at, fps, is_rec
                )
        finally:
            for r in renderers.values():
                r.close()

    def sender_loop() -> None:
        period = 1.0 / STATE_HZ
        next_tick = time.perf_counter()
        while True:
            with state_lock:
                err = fatal_error
                if err is None and not stopped.is_set():
                    now = time.perf_counter()
                    wait_s = next_tick - now
                else:
                    wait_s = 0.0
            if err is not None:
                try:
                    protocol.send(out, {"type": protocol.MSG_ERROR, "message": err})
                except OSError:
                    pass
                fatal_sent.set()
                return
            if stopped.is_set():
                return
            if wait_s > 0:
                with state_cond:
                    state_cond.wait(timeout=wait_s)
                continue
            now = time.perf_counter()
            next_tick = max(now, next_tick + period)

            with state_lock:
                if fatal_error is not None or stopped.is_set():
                    continue
                seq_now = applied_seq
                qpos_now = dict(latest_qpos)
                scene_now = {"seed": cube_seed, "resets": cube_resets, "seq": cube_seq}
                scene_now["success"] = success
                clock_now = list(clock)
                objects_now = {
                    name: full_qpos[at : at + 7].tolist() for name, at in free_bodies.items()
                }
                frames_meta: dict[str, dict[str, Any]] = {}
                arrays: list[np.ndarray] = []
                for name, (rgb, copied_at, stamp, resets) in list(latest_frames.items()):
                    if sent_stamps.get(name) == stamp:
                        continue
                    sent_stamps[name] = stamp
                    frames_meta[name] = {
                        "shape": [int(rgb.shape[0]), int(rgb.shape[1]), 3],
                        "age_s": max(0.0, now - copied_at),
                        "stamp": stamp,
                        "scene": resets,
                    }
                    arrays.append(rgb)
            try:
                protocol.send(
                    out,
                    {
                        "type": protocol.MSG_STATE,
                        "seq": seq_now,
                        "qpos": qpos_now,
                        "scene": scene_now,
                        "clock": clock_now,
                        "objects": objects_now,
                        "frames": frames_meta,
                    },
                    *arrays,
                )
            except OSError:
                stopped.set()
                return

    render_thread = threading.Thread(target=render_loop, name="sim-render", daemon=True)
    render_thread.start()
    render_ready.wait()
    if render_error:
        protocol.send(
            out,
            {
                "type": protocol.MSG_ERROR,
                "message": f"sim renderer failed to open: {render_error[0]}",
            },
        )
        return 1

    scene_id = table.scene_id()
    protocol.send(
        out,
        {
            "type": protocol.MSG_READY,
            "scene_id": scene_id,
            "mujoco": mujoco.__version__,
            "limits": {j: [limits[j][0], limits[j][1]] for j in JOINTS},
            "cameras": {name: [h, w, 3] for name, _, w, h, _, _ in render_targets},
        },
    )

    threads = [
        threading.Thread(target=reader_loop, name="sim-reader", daemon=True),
        threading.Thread(target=sender_loop, name="sim-sender", daemon=True),
    ]
    for t in threads:
        t.start()

    # Main thread: real-time physics loop (never blocks on pipe or renderer)
    steps = max(1, round(LOOK_S / model.opt.timestep))
    dt = steps * float(model.opt.timestep)
    sim_wall = time.perf_counter()
    torque_on = True
    silenced = False
    bad_warnings = (
        mujoco.mjtWarning.mjWARN_BADQPOS,
        mujoco.mjtWarning.mjWARN_BADQVEL,
        mujoco.mjtWarning.mjWARN_BADQACC,
    )
    try:
        while not stopped.is_set():
            now_mono = time.monotonic()
            with cmd_lock:
                ctrls = list(pending_ctrls)
                pending_ctrls.clear()
                goal = pending_goal
                pending_goal = None
                silence = now_mono - last_msg_at

            if silence > SILENCE_TIMEOUT_S:
                if not silenced:
                    scene.hold(model, data)
                    silenced = True
            else:
                silenced = False
                for c in ctrls:
                    seq = int(c.get("seq", 0))
                    if c["type"] == protocol.MSG_HOLD:
                        scene.hold(model, data)
                        applied_seq = max(applied_seq, seq)
                    elif c["type"] == protocol.MSG_TORQUE:
                        on = bool(c.get("on", True))
                        if on and not torque_on:
                            scene.hold(model, data)
                            model.actuator_gainprm[:, 0] = orig_gain
                            model.actuator_biasprm[:, 1:3] = orig_bias
                        elif not on and torque_on:
                            model.actuator_gainprm[:, 0] = 0.0
                            model.actuator_biasprm[:, 1:3] = 0.0
                        torque_on = on
                        applied_seq = max(applied_seq, seq)
                    elif c["type"] == protocol.MSG_ANGLE:
                        angle = str(c.get("angle", ""))
                        if angle in scene.OVERVIEW_ANGLES:
                            with state_lock:
                                active_angle = angle
                        applied_seq = max(applied_seq, seq)
                    elif c["type"] == protocol.MSG_GRIPPER:
                        if (turn := c.get("turn")) in scene.GRIPPER_TURNS:
                            scene.turn_gripper(model, gripper_quat, turn)
                        applied_seq = max(applied_seq, seq)
                    elif c["type"] == protocol.MSG_RESET:
                        wanted = c.get("seed")
                        if type(wanted) is int and 0 <= wanted <= scene.MAX_SEED:
                            used = table.reset(model, data, reset_probe, wanted)
                            if used is not None:
                                cube_in_bin.reset()
                                with state_lock:  # the count and the picture change together
                                    full_qpos[:] = data.qpos
                                    cube_seed, cube_resets = used, cube_resets + 1
                                    cube_seq = seq
                                    success = False
                        applied_seq = max(applied_seq, seq)
                if goal is not None:
                    g_seq, g_pos = goal
                    if torque_on:
                        for j, rad in g_pos.items():
                            lo, hi = limits[j]
                            data.ctrl[act_idx[j]] = min(max(rad, lo), hi)
                    applied_seq = max(applied_seq, g_seq)

            now = time.perf_counter()
            if now - sim_wall > MAX_CATCHUP_S:
                sim_wall = now - MAX_CATCHUP_S
            in_bin = success
            while sim_wall + dt <= now and not stopped.is_set():
                mujoco.mj_step(model, data, nstep=steps)
                in_bin = cube_in_bin.update(data)
                sim_wall += dt
                unstable = not (
                    np.isfinite(data.qpos).all()
                    and np.isfinite(data.qvel).all()
                    and np.isfinite(data.qacc).all()
                ) or any(data.warning[w].number > 0 for w in bad_warnings)
                if unstable:
                    with state_cond:
                        fatal_error = "simulation became numerically unstable"
                        stopped.set()
                        state_cond.notify_all()
                    fatal_sent.wait(timeout=0.2)
                    return _exit_process(out, 1, flush_out=False)

            with state_lock:
                full_qpos[:] = data.qpos
                clock = (float(data.time), sim_wall)
                success = in_bin
                for j in JOINTS:
                    latest_qpos[j] = float(data.qpos[qpos_idx[j]])

            sleep_s = (sim_wall + dt) - time.perf_counter()
            if sleep_s > 0.0005:
                time.sleep(min(sleep_s, 0.005))
    finally:
        stopped.set()
        with state_cond:
            state_cond.notify_all()

    return _exit_process(out, 0, flush_out=False)


def main(argv: list[str] | None = None) -> int:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    return run_server(argv)


if __name__ == "__main__":
    raise SystemExit(main())

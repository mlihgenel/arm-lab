"""Fake simulation subprocess speaking ``armlab.sim.protocol`` for tests."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from typing import Any

import numpy as np

from armlab.hw.base import JOINTS
from armlab.sim import protocol, units


def _send_state(
    out: Any,
    lock: threading.Lock,
    seq: int,
    qpos: dict[str, float],
    cameras: dict[str, tuple[int, int]],
    stamp: int,
    age_s: float,
    scene: dict[str, int],
    drawn: int = 0,
    clock: list[float] | None = None,
    objects: Any = None,
) -> None:
    frames_meta: dict[str, dict[str, Any]] = {}
    arrays: list[np.ndarray] = []
    for name, (h, w) in cameras.items():
        arr = np.full((h, w, 3), (stamp % 250) + 1, dtype=np.uint8)
        arr[-1, -1] = drawn  # which scene the picture shows, for tests that look at it
        frames_meta[name] = {"shape": [h, w, 3], "age_s": age_s, "stamp": stamp, "scene": drawn}
        arrays.append(arr)
    with lock:
        protocol.send(
            out,
            {
                "type": "state",
                "seq": seq,
                "qpos": dict(qpos),
                "frames": frames_meta,
                "scene": scene,
                "clock": clock,
                "objects": objects,
            },
            *arrays,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fault", default="")
    parser.add_argument("--camera", action="append", default=[])  # name:WxH
    parser.add_argument("--pid-file", default="")
    parser.add_argument("--init-pan", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--seed-shift", type=int, default=0)  # places passed over at a reset
    parser.add_argument("--reset-delay", type=float, default=0.0)  # until the cube has moved
    parser.add_argument("--draw-delay", type=float, default=0.0)  # until pictures show it
    parser.add_argument("--blocked-file", default="")  # no free place while this file exists
    # The cube is in the bin while this file exists; without the option nothing is said about it.
    parser.add_argument("--success-file", default="")
    parser.add_argument("--objects", default="")  # JSON; "" for a process that does not tell
    # Written there: whether the client says that somebody looks at the overview.
    parser.add_argument("--watched-file", default="")
    parser.add_argument("--speed", type=float, default=1.0)  # of the physics clock
    args = parser.parse_args(argv)

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    inp = sys.stdin.buffer

    if args.pid_file:
        with open(args.pid_file, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))

    if args.fault == "exit_on_start":
        return 2
    if args.fault == "hang_on_start":
        while True:
            time.sleep(1.0)
    if args.fault == "error_on_start":
        protocol.send(out, {"type": "error", "message": "fake sim failed to start"})
        return 1

    cameras: dict[str, tuple[int, int]] = {}
    for spec in args.camera:
        name, dims = spec.split(":", 1)
        w_s, h_s = dims.split("x", 1)
        cameras[name] = (int(h_s), int(w_s))

    if args.fault == "bad_limits":
        bad_limits = {j: list(units.DEFAULT_LIMITS_RAD[j]) for j in JOINTS}
        bad_limits["shoulder_pan"] = [1.0, -1.0]
        protocol.send(
            out,
            {
                "type": "ready",
                "scene_id": "fake_scene_v1",
                "mujoco": "0.0.fake",
                "limits": bad_limits,
                "cameras": {k: [h, w, 3] for k, (h, w) in cameras.items()},
            },
        )
        time.sleep(0.2)
        return 0

    limits = {j: list(units.DEFAULT_LIMITS_RAD[j]) for j in JOINTS}
    protocol.send(
        out,
        {
            "type": "ready",
            "scene_id": "fake_scene_v1",
            "mujoco": "0.0.fake",
            "limits": limits,
            "cameras": {k: [h, w, 3] for k, (h, w) in cameras.items()},
        },
    )

    if args.fault == "ready_no_state":
        time.sleep(1.0)
        return 0

    if args.fault == "crash_with_stderr":
        sys.stderr.write("traceback line 1\nfatal mujoco error: missing asset\n")
        sys.stderr.flush()
        return 4

    if args.fault == "spam_stderr":
        sys.stderr.write(("x" * 1024 + "\n") * 200)
        sys.stderr.flush()

    lock = threading.Lock()
    state_lock = threading.Lock()
    qpos = {j: 0.0 for j in JOINTS}
    qpos["shoulder_pan"] = args.init_pan
    target = dict(qpos)
    last_seq = 0
    last_ctrl_seq = 0
    scene = {"seed": args.seed, "resets": 0, "seq": 0}
    resets_due: list[tuple[float, int, int]] = []  # (when, seed, command number)
    pictures_due: list[tuple[float, int]] = [(0.0, 0)]  # (when, scene they show from then on)
    started = time.perf_counter()
    torque_on = True
    holding = False
    last_cmd_at = time.monotonic()
    stopped = threading.Event()

    def read_commands() -> None:
        nonlocal last_seq, last_ctrl_seq, torque_on, holding, target, last_cmd_at
        if args.fault == "ignore_commands":
            while not stopped.is_set():
                time.sleep(0.05)
            return
        try:
            while not stopped.is_set():
                msg, _ = protocol.receive(inp)
                if args.watched_file:
                    with open(args.watched_file, "w", encoding="utf-8") as f:
                        f.write(str(msg.get("watched")))
                last_cmd_at = time.monotonic()
                mtype = msg.get("type")
                if mtype == "close":
                    if args.fault != "ignore_close":
                        stopped.set()
                        return
                    continue
                if mtype == "ping":
                    continue
                if args.fault == "die_after_ready":
                    os._exit(3)
                seq = int(msg.get("seq", 0))
                with state_lock:
                    if mtype == "goal":
                        if seq <= last_ctrl_seq or seq <= last_seq:
                            continue
                        last_seq = seq
                        if torque_on and not holding:
                            for j, v in msg.get("positions", {}).items():
                                if j in target:
                                    target[j] = float(v)
                        elif torque_on and holding:
                            holding = False
                            for j, v in msg.get("positions", {}).items():
                                if j in target:
                                    target[j] = float(v)
                    elif mtype == "hold":
                        last_ctrl_seq = seq
                        last_seq = seq
                        holding = True
                        target = dict(qpos)
                    elif mtype == "torque":
                        last_ctrl_seq = seq
                        last_seq = seq
                        torque_on = bool(msg.get("on", True))
                        if not torque_on:
                            target = dict(qpos)
                    elif mtype == "reset":
                        last_seq = seq
                        if not (args.blocked_file and os.path.exists(args.blocked_file)):
                            due = time.monotonic() + args.reset_delay
                            resets_due.append((due, int(msg["seed"]) + args.seed_shift, seq))
        except (EOFError, OSError, ValueError):
            if args.fault != "ignore_close":
                stopped.set()

    def _exit(code: int) -> None:
        try:
            if not out.closed:
                out.flush()
        except (OSError, ValueError):
            pass
        try:
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        os._exit(code)

    reader = threading.Thread(target=read_commands, daemon=True)
    reader.start()

    if args.fault in ("corrupt", "oversized", "truncated"):
        _send_state(out, lock, 0, qpos, cameras, 1, 0.002, dict(scene))
        time.sleep(0.03)
        if args.fault == "corrupt":
            out.write(b"\x05\x00\x00\x00{bad!")
            out.flush()
            stopped.wait(2.0)
            _exit(0)
        if args.fault == "oversized":
            out.write((10 << 20).to_bytes(4, "little"))
            out.flush()
            stopped.wait(2.0)
            _exit(0)
        out.write(b"\x10\x00")
        out.flush()
        out.close()
        _exit(0)

    stamp = 1
    sent_once = False
    paused_once = False
    while not stopped.is_set():
        now = time.monotonic()
        with state_lock:
            while resets_due and now >= resets_due[0][0]:
                _, seed, number = resets_due.pop(0)
                scene.update(seed=seed, resets=scene["resets"] + 1, seq=number)
                pictures_due.append((now + args.draw_delay, scene["resets"]))
            drawn = max(n for due, n in pictures_due if now >= due)
            if now - last_cmd_at > 0.2:
                # Heartbeat timeout: stop driving toward old target, hold present position.
                target = dict(qpos)
            elif torque_on and not holding:
                for j in JOINTS:
                    qpos[j] += (target[j] - qpos[j]) * 0.5
            seq_now = last_seq
            qpos_now = dict(qpos)
            scene_now = dict(scene)
        if args.success_file:
            scene_now["success"] = os.path.exists(args.success_file)
        if args.fault == "bad_success" and sent_once:
            scene_now["success"] = "yes"

        if args.fault == "pause_500ms" and sent_once and not paused_once and seq_now > 0:
            paused_once = True
            time.sleep(0.55)

        if args.fault == "silent" and sent_once:
            time.sleep(0.02)
            continue

        if args.fault == "stale_camera":
            age_s = 0.25
        else:
            age_s = 0.002

        if args.fault != "dup_camera":
            stamp += 1

        wall = time.perf_counter() - started
        clock = [wall * args.speed, wall]
        if args.fault == "nan_qpos" and sent_once:
            qpos_now["shoulder_pan"] = float("nan")
        if args.fault == "missing_joint" and sent_once:
            qpos_now.pop("elbow_flex", None)
        if args.fault == "bad_cam_shape" and sent_once:
            bad_cams = {k: (h + 2, w) for k, (h, w) in cameras.items()}
        elif args.fault == "bad_overview_shape" and sent_once:
            bad_cams = {**cameras, "overview": (240, 320)}
        elif args.fault == "no_camera_frame":
            bad_cams = {}
        elif args.fault == "delay_camera" and not sent_once:
            bad_cams = {}
        else:
            bad_cams = cameras

        try:
            _send_state(
                out,
                lock,
                seq_now,
                qpos_now,
                bad_cams,
                stamp,
                age_s,
                scene_now,
                drawn,
                clock,
                json.loads(args.objects) if args.objects else None,
            )
        except OSError:
            break
        sent_once = True
        time.sleep(0.08 if args.fault == "delay_camera" else 0.015)
    _exit(0)


if __name__ == "__main__":
    raise SystemExit(main())

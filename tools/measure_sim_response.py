"""How closely does the simulated arm answer the goals that a real SO-101 was given?

The recorded goals (``action``) of a real dataset go to the simulated arm, and where it is in each
frame is compared with where the real arm was (``observation.state``). No worker and no wall clock:
the result is the same on every computer. The dataset is only read.

- delay: the number of frames by which the arm follows its goals (the shift at which the goals fit
  the positions best, the median over the episodes);
- difference: the mean distance between the simulated and the real position.

The limits are fixed: change the settings of the arm, not these. Settings are chosen with some
episodes and then checked once with others.

Usage::

    python tools/measure_sim_response.py ~/copy-of/dataset --episodes 1-10
    python tools/measure_sim_response.py ~/copy-of/dataset --episodes 11-30 --kp 0.5
"""

from __future__ import annotations

import argparse
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from armlab.hw.base import JOINTS
from armlab.sim import scene, units

DELAY_LIMIT = 1  # frames more or less than the real arm
DIFFERENCE_LIMIT = np.array([4.0 if j == "gripper" else 3.0 for j in JOINTS])  # degrees, 0..100
CONTROL_HZ = 60  # goals between two frames are interpolated, as the control loop sends them
MAX_DELAY = 8

Episode = tuple[np.ndarray, np.ndarray]  # goals and positions, one row per frame


@dataclass(frozen=True)
class Settings:
    """Factors on the model's values, and how late a goal reaches the motors."""

    kp: float = 1.0
    kv: float = 1.0
    damping: float = 1.0
    armature: float = 1.0
    delay_ms: float = 1000 * scene.GOAL_DELAY_S


@dataclass(frozen=True)
class Response:
    delay: np.ndarray
    difference: np.ndarray
    clipped: np.ndarray  # share of the frames whose goal is out of the model's reach


class SimulatedArm:
    """The scene's arm above its table. The cube and the bin are let through: they were not on the
    real table."""

    def __init__(self, settings: Settings | None = None) -> None:
        import mujoco

        self._mujoco, self.settings = mujoco, settings or Settings()
        root = ET.fromstring(scene.build_scene_xml(0))
        for motor in root.iterfind("actuator/position"):
            motor.attrib.pop("delay", None)
            motor.attrib.pop("nsample", None)
        scene.delay_goals(root, self.settings.delay_ms / 1000)
        model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
        for body in ("cube", "bin"):
            geoms = model.geom_bodyid == model.body(body).id
            model.geom_contype[geoms] = model.geom_conaffinity[geoms] = 0
        joints = [model.joint(j) for j in JOINTS]
        self._qpos = [int(j.qposadr[0]) for j in joints]
        self._ctrl = [int(model.actuator(j).id) for j in JOINTS]
        dofs = [int(j.dofadr[0]) for j in joints]
        s = self.settings
        model.actuator_gainprm[self._ctrl, 0] *= s.kp
        model.actuator_biasprm[self._ctrl, 1] *= s.kp
        model.actuator_biasprm[self._ctrl, 2] *= s.kv
        model.dof_damping[dofs] *= s.damping
        model.dof_armature[dofs] *= s.armature
        self._model, self.limits = model, scene.joint_limits(model)

    def _radians(self, values: np.ndarray) -> list[float]:
        found = units.positions_to_radians(
            dict(zip(JOINTS, map(float, values), strict=True)), self.limits
        )
        return [min(max(found[j], self.limits[j][0]), self.limits[j][1]) for j in JOINTS]

    def clipped(self, goals: np.ndarray) -> np.ndarray:
        reach = units.limits_to_arm_units(self.limits, 0.0)
        low, high = np.array([reach[j] for j in JOINTS]).T
        return ((goals < low - 1e-6) | (goals > high + 1e-6)).mean(axis=0)

    def play(self, goals: np.ndarray, start: np.ndarray, *, fps: float) -> np.ndarray:
        """Where the arm is in each frame, when it begins at rest at ``start``."""
        model, data = self._model, self._mujoco.MjData(self._model)
        data.qpos[self._qpos] = self._radians(start)
        scene.hold(model, data)
        ticks = math.floor((len(goals) - 1) / fps * CONTROL_HZ) + 1
        at = np.arange(ticks) / CONTROL_HZ * fps
        frames = np.arange(len(goals))
        sent = np.stack([np.interp(at, frames, column) for column in goals.T], axis=1)
        ctrl = [self._radians(row) for row in sent]
        dt, steps, found = model.opt.timestep, 0, []
        for frame in frames:
            while (steps + 1) * dt <= frame / fps + 1e-9:
                tick = math.floor(steps * dt * CONTROL_HZ + 1e-6)
                data.ctrl[self._ctrl] = ctrl[min(tick, ticks - 1)]
                self._mujoco.mj_step(model, data)
                steps += 1
            rad = dict(zip(JOINTS, data.qpos[self._qpos].tolist(), strict=True))
            position = units.radians_to_positions(rad, self.limits)
            found.append([position[j] for j in JOINTS])
        return np.array(found)


def delays(episodes: list[Episode]) -> np.ndarray:
    """Frames by which the positions follow the goals, per joint."""
    best = [
        np.argmin(
            [np.abs(a[: len(a) - k] - s[k:]).mean(axis=0) for k in range(min(MAX_DELAY, len(a)))],
            axis=0,
        )
        for a, s in episodes
    ]
    return np.median(best, axis=0)


def measure(arm: SimulatedArm, episodes: list[Episode], fps: float) -> Response:
    moved = [arm.play(goals, positions[0], fps=fps) for goals, positions in episodes]
    pairs = [(goals, found) for (goals, _), found in zip(episodes, moved, strict=True)]
    off = [np.abs(m - s) for m, (_, s) in zip(moved, episodes, strict=True)]
    return Response(
        delay=delays(pairs),
        difference=np.concatenate(off).mean(axis=0),
        clipped=arm.clipped(np.concatenate([goals for goals, _ in episodes])),
    )


def problems(found: Response, real_delay: np.ndarray) -> list[str]:
    """What is outside the limits; empty: the simulated arm is close enough."""
    out = []
    for i, joint in enumerate(JOINTS):
        if abs(found.delay[i] - real_delay[i]) > DELAY_LIMIT:
            out.append(f"{joint}: delay {found.delay[i]:g} frames, real {real_delay[i]:g}")
        if found.difference[i] > DIFFERENCE_LIMIT[i]:
            out.append(f"{joint}: difference {found.difference[i]:.2f}")
    return out


def read(path: Path) -> tuple[list[Episode], float]:
    import pyarrow.parquet as pq

    info = json.loads((path / "meta/info.json").read_text(encoding="utf-8"))
    for key in ("action", "observation.state"):
        if info["features"][key]["names"] != [f"{j}.pos" for j in JOINTS]:
            raise ValueError(f"{key}: not the joints of an SO-101")
    columns = ["episode_index", "frame_index", "action", "observation.state"]
    rows = []
    for file in sorted(path.glob("data/*/*.parquet")):
        rows += pq.read_table(file, columns=columns).to_pylist()
    rows.sort(key=lambda r: (r["episode_index"], r["frame_index"]))
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["episode_index"], []).append(row)
    return [
        (np.array([r["action"] for r in e]), np.array([r["observation.state"] for r in e]))
        for e in grouped.values()
    ], float(info["fps"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--episodes", default="1-10", help="first-last, counted from 1")
    for name in ("kp", "kv", "damping", "armature"):
        parser.add_argument(
            f"--{name}", type=float, default=1.0, help="factor on the model's value"
        )
    parser.add_argument(
        "--delay-ms", type=float, default=Settings.delay_ms, help="how late a goal arrives"
    )
    args = parser.parse_args(argv)
    episodes, fps = read(args.dataset.expanduser())
    try:
        first, last = map(int, args.episodes.split("-"))
    except ValueError:
        parser.error("--episodes: first-last, such as 1-10")
    if not 1 <= first <= last <= len(episodes):
        parser.error(f"--episodes: the dataset has episodes 1-{len(episodes)}")
    chosen = episodes[first - 1 : last]
    settings = Settings(args.kp, args.kv, args.damping, args.armature, args.delay_ms)
    found, real = measure(SimulatedArm(settings), chosen, fps), delays(chosen)
    print(f"episodes {first}-{last}, {sum(len(a) for a, _ in chosen)} frames at {fps:g} per second")
    print(settings)
    print(
        f"{'joint':14}{'real delay':>11}{'sim delay':>11}"
        f"{'difference':>11}{'limit':>7}{'clipped':>9}"
    )
    for i, joint in enumerate(JOINTS):
        print(
            f"{joint:14}{real[i]:11g}{found.delay[i]:11g}{found.difference[i]:11.2f}"
            f"{DIFFERENCE_LIMIT[i]:7g}{100 * found.clipped[i]:8.2f}%"
        )
    wrong = problems(found, real)
    print("within the limits" if not wrong else "OUTSIDE: " + "; ".join(wrong))
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

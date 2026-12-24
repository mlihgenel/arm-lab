"""Whether a person can do the task of a scene in the simulation.

Runs in a process of its own: ``{"scene": ...}`` on stdin, one line of JSON on stdout. The arm is
moved without a controller: this says what is possible, not how well somebody does it."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import math
import os
import statistics
import sys
import time
from collections.abc import Iterator
from typing import Any

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import scene, scenebuild, scenefile, units
from armlab.sim.scenefile import Object, SceneFile

log = logging.getLogger("armlab.sim.scenecheck")

SEEDS = 60  # episodes for which places are looked for
NEVER = 5  # seeds without room at the beginning: more will not have any either
ROOM = 0.8  # of them must have room: a reset gives up after three seeds in a row without
REACHED = 0.9  # of them must be in reach; the rest is only a warning
SETTLE_SEEDS, SETTLE_S, MOVED_M, TURNED_DEG = 3, 3.0, 0.005, 5.0
# Measured on the SO-101: upright it reaches 0.32 m from its foot, leaning 45 degrees about 0.43 m.
LEANS_DEG = (0, 15, 30, 45)
# From the axis around which the arm turns, for a small block; the editor draws it.
ABOUT_REACH_M = (0.10, 0.39)
HIGH_LEANS_DEG = (*LEANS_DEG, 60)  # above the table the hand can tip more
IK_ERROR_M, DEPTH_M = 0.003, 0.003
# Of the gripper's own frame: the inner side of the still finger and how far down it holds.
FINGER_X, FINGER_Z, FREE_M = -0.0075, -0.092, 0.004
LOWEST_M, PALM_M = 0.013, 0.045  # the finger tips above the table, and what fits above them
LIFT_M = 0.08
GRIP_PLACES = 3
WIDEST_M = 0.085  # it lifts blocks of 0.08 m, not of 0.09 m; ``lift`` tries it for real
SIZE = (640, 480)
MIN_SHARE = 0.0005  # of the picture, as for generated episodes
FAST_ENOUGH = 1.25  # simulated per elapsed time: the server also sends, and draws an overview


def _problem(code: str, thing: str | None, message: str, blocking: bool) -> dict[str, Any]:
    return {"code": code, "object": thing, "message": message, "blocking": blocking}


class Room:
    """The compiled scene, and an arm in it that can be put anywhere."""

    def __init__(self, file: SceneFile) -> None:
        import mujoco
        import numpy as np

        self.mj, self.np, self.file = mujoco, np, file
        self.table = scenebuild.UserTable(file)
        self.model = m = mujoco.MjModel.from_xml_string(self.table.xml(0, *SIZE))
        self.data, self.probe, self.arm = (mujoco.MjData(m) for _ in range(3))
        self.qpos = np.array([m.joint(j).qposadr[0] for j in JOINTS])
        self.dofs = np.array([m.joint(j).dofadr[0] for j in JOINTS])[:5]
        motors = np.array([m.actuator(j).id for j in JOINTS])
        self.low, self.high = m.actuator_ctrlrange[motors].T
        self.motors, self.gripper = motors, m.body("gripper").id
        rest = units.positions_to_radians(REST_POSE, scene.joint_limits(m))
        self.rest = np.array([rest[j] for j in JOINTS])
        self.places = {part.id: int(self._joint(part).qposadr[0]) for part in file.objects}
        self.target = next(part for part in file.objects if part.id == file.task.put)
        self.into = next(part for part in file.containers if part.id == file.task.into)
        self.ground = m.geom("table").id
        self.is_arm = self.table.success(m)._arm

    def _joint(self, part: Object) -> Any:
        return self.model.joint(scenebuild.item(part.id))

    def _put(self, data: Any, part: Object, place: scenebuild.Place) -> None:
        start = self.places[part.id]
        data.qpos[start : start + 7] = scenebuild.pose(part, *place)

    def _away(self, data: Any, parts: list[Object]) -> None:
        for n, part in enumerate(parts):
            self._put(data, part, (5.0 + n, 5.0, 0.0))

    def lay(self, places: dict[str, scenebuild.Place]) -> None:
        """Everything at the beginning of an episode, with the arm at rest."""
        self.mj.mj_resetData(self.model, self.data)
        self.data.qpos[self.qpos] = self.rest
        for part in self.file.objects:
            self._put(self.data, part, places[part.id])
        scene.hold(self.model, self.data)
        self.mj.mj_forward(self.model, self.data)

    # -------------------------------------------------------- what stands where

    def begins(self) -> tuple[list[dict[str, scenebuild.Place]], list[dict[str, Any]]]:
        """The places of the first episodes, and what is in the way of what."""
        found, full, wrong, crowded = [], [], [], False
        for seed in range(SEEDS):
            try:
                found.append(scenebuild.places(self.file, seed))
            except scenebuild.NoPlace as exc:
                full.append(exc)
                crowded = len(full) > (1 - ROOM) * SEEDS or (not found and len(full) == NEVER)
                if crowded:
                    break
        if crowded:
            often = "often no" if found else "no"
            why = f"There is {often} free place for it in its start area. Make the area larger."
            wrong.append(_problem("overlap", full[-1].thing, why, True))
        areas: list[tuple[str, Any]] = [("the arm", scenebuild.arm_area())]
        for part in self.file.containers:
            area = scenebuild.container_area(part)
            for name, other in areas:
                if scenebuild.gap(area, other) < 0:
                    why = f"It stands in {name if name == 'the arm' else chr(34) + name + chr(34)}."
                    wrong.append(_problem("overlap", part.id, why, True))
                    break
            else:
                if not scenebuild.on_table(self.file, area):
                    wrong.append(
                        _problem("overlap", part.id, "It stands over the edge of the table.", True)
                    )
            areas.append((part.id, area))
        told = {problem["object"] for problem in wrong}
        for name in self._under_the_arm() - told:
            wrong.append(_problem("overlap", name, "It stands where the arm rests.", True))
        return found, wrong

    def _under_the_arm(self) -> set[str]:
        """Containers that the arm touches before anybody has moved it."""
        self.mj.mj_resetData(self.model, self.data)
        self.data.qpos[self.qpos] = self.rest
        self._away(self.data, self.file.objects)
        self.mj.mj_forward(self.model, self.data)
        owner = self.model.geom_bodyid
        names = {
            int(self.model.body(scenebuild.item(part.id)).id): part.id
            for part in self.file.containers
        }
        return {
            names[int(owner[other])]
            for pair in self.data.contact.geom.tolist()
            for one, other in (pair, pair[::-1])
            if self.is_arm[one] and int(owner[other]) in names
        }

    def settle(self, begins: list[dict[str, scenebuild.Place]]) -> Iterator[dict[str, Any]]:
        """Objects that do not stay where they begin."""
        told: set[str] = set()
        for places in begins:
            self.lay(places)
            before = self.data.qpos.copy()
            for _ in range(round(SETTLE_S / self.model.opt.timestep)):
                self.mj.mj_step(self.model, self.data)
            for part in self.file.objects:
                at = self.places[part.id]
                moved = math.dist(before[at : at + 2], self.data.qpos[at : at + 2])
                same = abs(float(before[at + 3 : at + 7] @ self.data.qpos[at + 3 : at + 7]))
                turned = math.degrees(2 * math.acos(min(1.0, same)))
                if part.id not in told and (moved > MOVED_M or turned > TURNED_DEG):
                    told.add(part.id)
                    yield _problem("settle", part.id, "It moves or falls over by itself.", True)

    # -------------------------------------------------------- the arm

    def _reach(self, point: Any, yaw: float, lean: float, grasp: Any, opened: float) -> Any:
        """The joints with which the gripper holds ``point``, or None. ``yaw`` turns the fingers,
        ``lean`` tips the hand outwards."""
        from armlab.sim import expert

        np, mj, m, d = self.np, self.mj, self.model, self.arm
        heading = math.atan2(point[1], point[0] - scene.PAN_X)
        q = np.zeros(6)
        q[0], q[5] = -heading, opened
        wanted = expert._rot_pitch(heading, math.radians(lean)) @ expert._rot_yaw(yaw)
        weight = 0.05 if lean == 0 else 0.02
        jp, jr = np.zeros((3, m.nv)), np.zeros((3, m.nv))
        for _ in range(80):
            d.qpos[self.qpos] = q
            mj.mj_kinematics(m, d)
            mj.mj_comPos(m, d)
            turn = d.xmat[self.gripper].reshape(3, 3)
            at = d.xpos[self.gripper] + turn @ grasp
            error = point - at
            tipped = 0.5 * sum(np.cross(turn[:, i], wanted[:, i]) for i in range(3))
            mj.mj_jac(m, d, jp, jr, at, self.gripper)
            jac = np.vstack([jp[:, self.dofs], weight * jr[:, self.dofs]])
            step = np.linalg.solve(
                jac.T @ jac + 1e-6 * np.eye(5), jac.T @ np.r_[error, weight * tipped]
            )
            new = np.clip(q[:5] + np.clip(step, -0.1, 0.1), self.low[:5], self.high[:5])
            still = np.abs(new - q[:5]).max() < 1e-4
            q[:5] = new
            if still:
                break
        if np.linalg.norm(error) > IK_ERROR_M:
            return None
        mj.mj_forward(m, d)
        for contact in d.contact:
            one, other = contact.geom.tolist()
            if self.is_arm[one] != self.is_arm[other] and contact.dist < -DEPTH_M:
                return None
        return q

    def _sides(self) -> list[tuple[float, float]]:
        """(turn, width) of the ways to take hold of the target."""
        length, width, _ = self.target.size
        if self.target.shape in ("cylinder", "sphere"):
            return [(0.0, width), (math.pi / 2, width), (math.pi / 4, width)]
        if self.target.shape == "pencil":
            return [(math.pi / 2, width)]
        sides = [(0.0, length), (math.pi / 2, width)]
        narrow = [side for side in sides if side[1] <= WIDEST_M]
        return narrow or [min(sides, key=lambda side: side[1])]

    def _hold(self, place: scenebuild.Place) -> Iterator[tuple[Any, tuple]]:
        """Each way in which the arm reaches the target at ``place``: the joints, and what they
        were worked out from."""
        np = self.np
        x, y, degrees = place
        height = self.target.size[2]
        z = max(LOWEST_M, height / 2, height - PALM_M)
        self._away(self.arm, self.file.objects)
        for side, width in self._sides():
            grasp = np.array([FINGER_X + width / 2 + FREE_M, 0.0, FINGER_Z])
            opened = 1.0 if width <= 0.05 else self.high[5]
            for half in (0.0, math.pi):
                yaw = math.radians(degrees) + side + half
                for lean in LEANS_DEG:
                    q = self._reach(np.array([x, y, z]), yaw, lean, grasp, opened)
                    if q is not None:
                        yield q, (np.array([x, y, z]), yaw, lean, grasp, opened)
                        break

    def reach(self, begins: list[dict[str, scenebuild.Place]]) -> list[dict[str, Any]]:
        """Where the target begins, and whether the arm gets there."""
        fixed = not any(isinstance(v, tuple) for _, v in self.target.start)
        points = [places[self.target.id] for places in begins[: 1 if fixed else None]]
        return [
            {"x": round(p[0], 4), "y": round(p[1], 4), "ok": next(self._hold(p), None) is not None}
            for p in points
        ]

    def over_container(self) -> bool:
        """Whether the gripper gets over the container with the target in it."""
        np = self.np
        z = scenebuild.BOTTOM + self.into.height + self.target.size[2] / 2 + 0.01
        grasp = np.array([FINGER_X + min(self.target.size[:2]) / 2, 0.0, FINGER_Z])
        self._away(self.arm, self.file.objects)
        return any(
            self._reach(np.array([*self.into.at, z]), n * math.pi / 4, lean, grasp, 0.5) is not None
            for lean in HIGH_LEANS_DEG
            for n in range(8)
        )

    def fits(self) -> bool:
        """Whether the target counts as put down after it was let go over the container: lying or
        on end, along one side or the other."""
        mj, m, d, np = self.mj, self.model, self.data, self.np
        done = self.table.success(m)
        at = self.places[self.target.id]
        x, y = self.into.at
        half = math.pi / 4
        ends = (((1, 0, 0, 0), 2), ((math.cos(half), 0, math.sin(half), 0), 0))
        ends += (((math.cos(half), math.sin(half), 0, 0), 1),)
        away = 1.5 if y > 0 else -1.5  # the arm looks to the other side
        for tipped, up in ends:
            for side in (0.0, math.pi / 2):
                turn = (math.radians(self.into.turn) + side) / 2
                quat = np.zeros(4)
                about = np.array([math.cos(turn), 0, 0, math.sin(turn)])
                mj.mju_mulQuat(quat, about, np.array(tipped, dtype=float))
                mj.mj_resetData(m, d)
                d.qpos[self.qpos] = self.rest
                d.qpos[self.qpos[0]] = away
                self._away(d, self.file.objects)
                z = scenebuild.BOTTOM + self.into.height + self.target.size[up] / 2 + 0.005
                d.qpos[at : at + 7] = [x, y, z, *quat]
                scene.hold(m, d)
                done.reset()
                for _ in range(round(SETTLE_S / m.opt.timestep)):
                    mj.mj_step(m, d)
                    if done.update(d):
                        return True
        return False

    def lift(self, place: scenebuild.Place) -> bool:
        """Whether the gripper lifts the target from ``place``, in one of the ways to hold it."""
        mj, m, d = self.mj, self.model, self.data
        at = self.places[self.target.id]
        others = [part for part in self.file.objects if part is not self.target]
        for low, (point, yaw, _, grasp, opened) in self._hold(place):
            above = point + [0, 0, LIFT_M]
            ways = (self._reach(above, yaw, lean, grasp, opened) for lean in HIGH_LEANS_DEG)
            high = next((q for q in ways if q is not None), None)
            if high is None:
                continue
            mj.mj_resetData(m, d)
            self._away(d, others)
            self._put(d, self.target, place)
            d.qpos[self.qpos] = low
            scene.hold(m, d)
            begin = float(d.qpos[at + 2])
            shut, up = low.copy(), high.copy()
            shut[5] = up[5] = self.low[5]
            for goal, seconds in ((low, 0.2), (shut, 0.8), (up, 1.0), (up, 0.5)):
                first, steps = d.ctrl[self.motors].copy(), round(seconds / m.opt.timestep)
                for n in range(steps):
                    d.ctrl[self.motors] = first + (goal - first) * min(1.0, 1.25 * n / steps)
                    mj.mj_step(m, d)
            if d.qpos[at + 2] - begin > 0.7 * LIFT_M:
                return True
        return False

    # -------------------------------------------------------- pictures

    def look(self, begins: list[dict[str, scenebuild.Place]]) -> tuple[list, str | None, float]:
        """What the scene camera does not show, a picture of the scene, and the speed."""
        np, mj, m = self.np, self.mj, self.model
        camera = self.table.cameras["sim://scene"]
        things = {self.target.id: [], self.into.id: []}
        renderer = mj.Renderer(m, height=SIZE[1], width=SIZE[0])
        try:
            for places in begins[:5]:
                self.lay(places)
                renderer.enable_segmentation_rendering()
                renderer.update_scene(self.data, camera=camera)
                seen = renderer.render()
                renderer.disable_segmentation_rendering()
                geoms = seen[..., 0][seen[..., 1] == int(mj.mjtObj.mjOBJ_GEOM)]
                for name, shares in things.items():
                    mine = m.geom_bodyid[geoms] == m.body(scenebuild.item(name)).id
                    shares.append(float(mine.sum()) / (SIZE[0] * SIZE[1]))
            self.lay(begins[0])
            renderer.update_scene(self.data, camera=camera)
            picture = _jpeg(np.ascontiguousarray(renderer.render()))
            speed = self._speed(renderer)
        finally:
            renderer.close()
        why = "The scene camera hardly sees it. This matters if you record with two cameras."
        hidden = [
            _problem("visible", name, why, False)
            for name, shares in things.items()
            if statistics.median(shares) < MIN_SHARE
        ]
        return hidden, picture, speed

    def _speed(self, renderer: Any) -> float:
        """Simulated per elapsed time with two cameras at 30 pictures a second."""
        steps = round(1 / 30 / self.model.opt.timestep)
        took = []
        for _ in range(30):
            began = time.perf_counter()
            for _ in range(steps):
                self.mj.mj_step(self.model, self.data)
            for camera in self.table.cameras.values():
                renderer.update_scene(self.data, camera=camera)
                renderer.render()
            took.append(time.perf_counter() - began)
        return round(steps * self.model.opt.timestep / statistics.median(took), 2)


def _jpeg(picture: Any) -> str:
    import cv2

    done, data = cv2.imencode(".jpg", picture[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not done:
        raise RuntimeError("the picture could not be made")
    return base64.b64encode(data.tobytes()).decode()


def check(file: SceneFile) -> dict[str, Any]:
    room = Room(file)
    begins, problems = room.begins()
    reach_map: list[dict[str, Any]] = []
    picture, speed = None, None
    target, into = room.target.id, room.into.id
    if begins:
        problems += room.settle(begins[:SETTLE_SEEDS])
        reach_map = room.reach(begins)
        good = [begins[n][target] for n, point in enumerate(reach_map) if point["ok"]]
        share = len(good) / len(reach_map)
        if share < 1:
            far = "The arm does not get to it" if not good else "The arm cannot take it"
            some = "." if not good else f" from {round(100 * (1 - share))} % of its start area."
            hint = "" if share >= REACHED else " Move the area closer or make it smaller."
            problems.append(_problem("reach", target, far + some + hint, share < REACHED))
        if good and not any(room.lift(place) for place in good[:GRIP_PLACES]):
            why = "The gripper cannot lift it. Make it narrower."
            problems.append(_problem("grip", target, why, True))
    if not room.over_container():
        problems.append(_problem("target", into, "The arm does not get over it.", True))
    if not room.fits():
        why = f'"{target}" does not fit in it, or does not stay in it.'
        problems.append(_problem("fit", into, why, True))
    if begins:
        try:
            hidden, picture, speed = room.look(begins)
        except Exception as exc:  # noqa: BLE001 - no screen, for example
            log.warning("no pictures: %s", exc)
            why = "What the cameras see and the speed could not be checked on this computer."
            problems.append(_problem("pictures", None, why, False))
        else:
            problems += hidden
            if speed < FAST_ENOUGH:
                why = "This computer may be too slow for this scene with two cameras."
                problems.append(_problem("speed", None, why, False))
    return {
        "ok": not any(problem["blocking"] for problem in problems),
        "problems": problems,
        "reach_map": reach_map,
        "speed": speed,
        "picture": picture,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s", stream=sys.stderr)
    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):  # not allowed everywhere
            os.nice(10)  # an arm or a recording may be running: they go first
    file = scenefile.validate(json.load(sys.stdin)["scene"])
    try:
        import mujoco  # noqa: F401
    except ImportError:
        answer: dict[str, Any] = {"missing": "mujoco"}
    else:
        answer = {"report": check(file)}
    print(json.dumps(answer, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()

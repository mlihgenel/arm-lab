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
from typing import Any, NamedTuple

from armlab.hw.base import JOINTS
from armlab.hw.mock import REST_POSE
from armlab.sim import gripperview, scene, scenebuild, scenefile, solids, units
from armlab.sim.scenefile import Object, SceneFile

log = logging.getLogger("armlab.sim.scenecheck")

SEEDS = 60  # episodes for which places are looked for
VIEW_SEEDS = 160  # and for the gripper camera: a look costs little, and an edge needs many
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
FINGER_X, FINGER_Z, FREE_M = -0.0075, -0.092, 0.005
LOWEST_M, PALM_M = 0.013, 0.045  # the finger tips above the table, and what fits above them
LIFT_M = 0.08
GRIP_PLACES = 3
WIDEST_M = 0.085  # it lifts blocks of 0.08 m, not of 0.09 m; ``lift`` tries it for real
MOST_GRIPS, OTHER_WAY_DEG = 10, 40  # ways to hold an object of parts
TOUCH_M = 0.0005  # parts that are not farther from each other hold together
SIZE = (640, 480)
MIN_SHARE = 0.0005  # of the picture, as for generated episodes
VIEW_SIZE, MARGIN_DEG = (320, 240), 3.0  # to the end of a joint, as the safety settings have it
# Of 255. In the studio the table and what is on it have about 150. A dark table is as it was asked
# for, while the things on it have more than THINGS_DARK in their strongest colour.
DARK, THINGS_DARK, WHITE, MOST_WHITE = 35, 28, 250, 0.3
NEAR, NEAR_SIZE = 4, (320, 240)  # so many objects of parts are shown from near
FAST_ENOUGH = 1.25  # simulated per elapsed time: the server also sends, and draws an overview


def _problem(code: str, thing: str | None, message: str, blocking: bool) -> dict[str, Any]:
    return {"code": code, "object": thing, "message": message, "blocking": blocking}


class Grip(NamedTuple):
    """Where the fingers close on the target, in its own frame, but ``z`` is above the table."""

    x: float
    y: float
    z: float
    turn: float  # the direction in which they close
    width: float  # between them


class Room:
    """The compiled scene, and an arm in it that can be put anywhere."""

    leans: tuple[int, ...] = LEANS_DEG  # of the hand as it takes the target, the first that fits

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
        self.free = [part for part in file.objects if not part.fixed]
        self.places = {part.id: int(self._joint(part).qposadr[0]) for part in self.free}
        self.target = next(part for part in file.objects if part.id == file.task.put)
        self.into = next(part for part in file.containers if part.id == file.task.into)
        self.ground = m.geom("table").id
        self.is_arm = self.table.success(m)._arm
        self.grips = self._grips()

    def _joint(self, part: Object) -> Any:
        return self.model.joint(scenebuild.item(part.id))

    def _put(self, data: Any, part: Object, place: scenebuild.Place) -> None:
        if part.fixed:
            return  # it is there already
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
            if full[-1].thing in {part.id for part in self.file.objects if part.fixed}:
                why = "It stands in the arm or over the edge of the table."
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
        """What the arm touches before anybody has moved it."""
        self.mj.mj_resetData(self.model, self.data)
        self.data.qpos[self.qpos] = self.rest
        self._away(self.data, self.file.objects)
        self.mj.mj_forward(self.model, self.data)
        owner = self.model.geom_bodyid
        names = {
            int(self.model.body(scenebuild.item(part.id)).id): part.id
            for part in (*self.file.containers, *self.file.objects)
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
            for part in self.free:
                at = self.places[part.id]
                moved = math.dist(before[at : at + 2], self.data.qpos[at : at + 2])
                same = abs(float(before[at + 3 : at + 7] @ self.data.qpos[at + 3 : at + 7]))
                turned = math.degrees(2 * math.acos(min(1.0, same)))
                if part.id not in told and (moved > MOVED_M or turned > TURNED_DEG):
                    told.add(part.id)
                    yield _problem("settle", part.id, "It moves or falls over by itself.", True)

    def apart(self) -> Iterator[dict[str, Any]]:
        """Objects with a part that touches none of the others."""
        mj, m, d, np = self.mj, self.model, self.data, self.np
        mj.mj_kinematics(m, d)
        for part in self.file.objects:
            if part.parts is None:
                continue
            body = m.body(scenebuild.item(part.id)).id
            left = [g for g in range(m.ngeom) if m.geom_bodyid[g] == body]
            reached = [left.pop()]
            while reached:
                one, between = reached.pop(), np.zeros(6)
                near = [
                    other
                    for other in left
                    if mj.mj_geomDistance(m, d, one, other, 0.01, between) <= TOUCH_M
                ]
                reached += near
                left = [other for other in left if other not in near]
            if left:
                why = "Some of its parts do not touch the others. Move them together."
                yield _problem("apart", part.id, why, False)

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

    def _grips(self) -> list[Grip]:
        """The ways to take hold of the target, the most promising first."""
        length, width, height = self.target.extent
        middle = max(LOWEST_M, height / 2, height - PALM_M)
        if self.target.shape in ("cylinder", "sphere", "cone"):
            turns = [(0.0, width), (math.pi / 2, width), (math.pi / 4, width)]
        elif self.target.shape == "pencil":
            turns = [(math.pi / 2, width)]
        else:
            turns = [(0.0, length), (math.pi / 2, width)]
        whole = [Grip(0.0, 0.0, middle, turn, wide) for turn, wide in turns]
        found = [*whole, *self._grips_of_parts()]
        narrow = [grip for grip in found if grip.width <= WIDEST_M]
        return narrow[:MOST_GRIPS] or [min(found, key=lambda grip: grip.width)]

    def _grips_of_parts(self) -> list[Grip]:
        """Across each part where it is narrow, those near the centre of mass first."""
        if self.target.shape not in ("wedge", "triangle", scenefile.CUSTOM):
            return []
        pieces = [solid for solid, _ in self.target.solids()]
        weights = [solids.volume(solid) for solid in pieces]
        heavy = [
            sum(w * solid.pos[axis] for w, solid in zip(weights, pieces, strict=True))
            / sum(weights)
            for axis in (0, 1)
        ]
        up = self.target.extent[2] / 2
        found = []
        for solid in pieces:
            outline = solids.footprint(solid)
            ways = []
            for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1], strict=True):
                turn = (math.atan2(by - ay, bx - ax) + math.pi / 2) % math.pi
                across = [x * math.cos(turn) + y * math.sin(turn) for x, y in outline]
                ways.append((max(across) - min(across), turn))
            ways.sort()
            best = ways[:1]
            for wide, turn in ways[1:]:  # and one from another side
                between = abs(math.remainder(turn - best[0][1], math.pi))
                if math.degrees(between) >= OTHER_WAY_DEG:
                    best.append((wide, turn))
                    break
            x, y, z = solid.pos
            found += [Grip(x, y, max(LOWEST_M, up + z), turn, wide) for wide, turn in best]
        return sorted(found, key=lambda grip: math.dist((grip.x, grip.y), heavy))

    def _hold(self, place: scenebuild.Place) -> Iterator[tuple[Any, tuple]]:
        """Each way in which the arm reaches the target at ``place``: the joints, and what they
        were worked out from."""
        np = self.np
        x, y, degrees = place
        turned = math.radians(degrees)
        c, s = math.cos(turned), math.sin(turned)
        self._away(self.arm, self.file.objects)
        for grip in self.grips:
            grasp = np.array([FINGER_X + grip.width / 2 + FREE_M, 0.0, FINGER_Z])
            opened = 1.0 if grip.width <= 0.05 else self.high[5]
            at = x + c * grip.x - s * grip.y, y + s * grip.x + c * grip.y, grip.z
            for half in (0.0, math.pi):
                yaw = turned + grip.turn + half
                for lean in self.leans:
                    q = self._reach(np.array(at), yaw, lean, grasp, opened)
                    if q is not None:
                        yield q, (np.array(at), yaw, lean, grasp, opened)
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
        z = scenebuild.BOTTOM + self.into.height + self.target.extent[2] / 2 + 0.01
        narrow = min(self.target.extent[:2])
        if self.target.parts is not None:
            narrow = min(narrow, *(grip.width for grip in self.grips))
        grasp = np.array([FINGER_X + narrow / 2, 0.0, FINGER_Z])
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
                z = scenebuild.BOTTOM + self.into.height + self.target.extent[up] / 2 + 0.005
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

    def look(self, begins: list[dict[str, scenebuild.Place]]) -> Looked:
        """What the scene camera does not show, pictures of the scene, and the speed."""
        mj, m = self.mj, self.model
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
            picture = renderer.render().copy()
            lit = self._lit(renderer, camera, picture)
            speed = self._speed(renderer)
            closer = self._closer(renderer, begins[0], picture)
        finally:
            renderer.close()
        why = "The scene camera hardly sees it. This matters if you record with two cameras."
        hidden = [
            _problem("visible", name, why, False)
            for name, shares in things.items()
            if statistics.median(shares) < MIN_SHARE
        ]
        return Looked([*hidden, *lit], _jpeg(picture), _jpeg(closer[0]) if closer else None, speed)

    def sees(self, begins: list[dict[str, scenebuild.Place]], turn: int) -> list[bool]:
        """Whether the target is in the picture of the gripper camera as an episode begins, with
        the gripper turned like this. The other cameras do not count: a generated episode has none.
        Its arm begins a little elsewhere each time, so near the edge of the picture it can differ.
        """
        from armlab.motion import clip
        from armlab.sim import generate

        mj, m, d, np = self.mj, self.model, self.data, self.np
        radians = scene.joint_limits(m)
        start, _ = clip(generate.START, units.limits_to_arm_units(radians, MARGIN_DEG))
        body, target = m.body("gripper"), m.body(scenebuild.item(self.target.id)).id
        straight, found = body.quat.copy(), []
        renderer = mj.Renderer(m, height=VIEW_SIZE[1], width=VIEW_SIZE[0])
        try:
            scene.turn_gripper(m, straight, turn)
            mj.mj_resetData(m, d)
            d.qpos[self.qpos] = [units.to_radians(j, start[j], radians[j]) for j in JOINTS]
            scene.rise_from_table(m, d, self.is_arm, generate.SETTLE_S)
            here = np.array(d.qpos[self.qpos])
            renderer.enable_segmentation_rendering()
            for places in begins:
                mj.mj_resetData(m, d)
                d.qpos[self.qpos] = here
                for part in self.file.objects:
                    self._put(d, part, places[part.id])
                mj.mj_forward(m, d)
                renderer.update_scene(d, camera=generate.CAMERA)
                seen = renderer.render()
                geoms = seen[..., 0][seen[..., 1] == int(mj.mjtObj.mjOBJ_GEOM)]
                share = (m.geom_bodyid[geoms] == target).sum() / (VIEW_SIZE[0] * VIEW_SIZE[1])
                found.append(bool(share >= MIN_SHARE))
        finally:
            renderer.close()
            scene.turn_gripper(m, straight, 0)
        return found

    def view(self) -> dict[str, Any] | None:
        """From where in its start area the target is seen, for each turn of the gripper."""
        begins = []
        for seed in range(VIEW_SEEDS):
            with contextlib.suppress(scenebuild.NoPlace):
                begins.append(scenebuild.places(self.file, seed))
        if not begins:
            return None
        rows = []
        for turn in scene.GRIPPER_TURNS:
            seen = self.sees(begins, turn)
            points = [
                (*places[self.target.id][:2], sees)
                for places, sees in zip(begins, seen, strict=True)
            ]
            part = gripperview.seen_part(points)
            x, y = (None, None) if part is None else (_inside(span) for span in part)
            rows.append({"turn": turn, "share": round(sum(seen) / len(seen), 3), "x": x, "y": y})
        return {"object": self.target.id, "turns": rows}

    def _lit(self, renderer: Any, camera: str, picture: Any) -> list[dict[str, Any]]:
        """Whether the light shows what is on the table."""
        renderer.enable_segmentation_rendering()
        renderer.update_scene(self.data, camera=camera)
        geoms, kinds = self.np.moveaxis(renderer.render().copy(), -1, 0)
        renderer.disable_segmentation_rendering()
        there = kinds == int(self.mj.mjtObj.mjOBJ_GEOM)
        if not there.any():
            return []
        file, seen = self.file, picture[there]
        parts = [
            self.model.body(scenebuild.item(part.id)).id
            for part in (*file.objects, *file.containers)
        ]
        things = seen[self.np.isin(self.model.geom_bodyid[geoms[there]], parts)]
        why = None
        if seen.mean() < DARK and not (things.size and things.max(axis=1).mean() > THINGS_DARK):
            why = "The pictures are too dark. Give the scene more light."
        elif (seen.min(axis=1) >= WHITE).mean() > MOST_WHITE:
            why = "The pictures are too bright: much of them is only white. Give it less light."
        return [] if why is None else [_problem("light", None, why, False)]

    def _closer(self, renderer: Any, places: dict[str, scenebuild.Place], picture: Any) -> list:
        """``picture``, and below it the objects of parts from near: whoever built them without
        seeing them can look. Nothing if there are none."""
        import cv2

        np, mj, near = self.np, self.mj, []
        built = [part for part in self.file.objects if part.parts is not None][:NEAR]
        if not built:
            return []
        self.lay(places)
        self.data.qpos[self.qpos[0]] = 1.5  # out of the way
        mj.mj_forward(self.model, self.data)
        for part in built:
            camera = mj.MjvCamera()
            camera.type = mj.mjtCamera.mjCAMERA_FREE
            camera.lookat[:] = self.data.body(scenebuild.item(part.id)).xpos
            camera.distance = 0.06 + 1.7 * max(part.extent)
            turn = places[part.id][2]
            camera.azimuth, camera.elevation = turn + 70, -40
            renderer.update_scene(self.data, camera=camera)
            near.append(cv2.resize(renderer.render(), NEAR_SIZE, interpolation=cv2.INTER_AREA))
        if len(near) % 2:
            near.append(np.full_like(near[0], 255))
        lines = [np.hstack(near[n : n + 2]) for n in range(0, len(near), 2)]
        return [np.vstack([picture, *lines])]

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


def _inside(span: tuple[float, float]) -> list[float]:
    """In whole millimetres, and not beyond it."""
    low, high = math.ceil(span[0] * 1000 - 1e-6), math.floor(span[1] * 1000 + 1e-6)
    return [low / 1000, high / 1000] if low <= high else [round(at, 4) for at in span]


class Looked(NamedTuple):
    problems: list[dict[str, Any]]
    picture: str
    closer: str | None
    speed: float


def _jpeg(picture: Any) -> str:
    import cv2
    import numpy as np

    turned = np.ascontiguousarray(picture[..., ::-1])
    done, data = cv2.imencode(".jpg", turned, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not done:
        raise RuntimeError("the picture could not be made")
    return base64.b64encode(data.tobytes()).decode()


def check(file: SceneFile) -> dict[str, Any]:
    room = Room(file)
    begins, problems = room.begins()
    reach_map: list[dict[str, Any]] = []
    picture, closer, speed, view = None, None, None, None
    target, into = room.target.id, room.into.id
    problems += room.apart()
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
            why = "The gripper cannot lift it. Make it narrower where it is held."
            problems.append(_problem("grip", target, why, True))
    if not room.over_container():
        problems.append(_problem("target", into, "The arm does not get over it.", True))
    if not room.fits():
        why = f'"{target}" does not fit in it, or does not stay in it.'
        problems.append(_problem("fit", into, why, True))
    if begins:
        try:
            seen, picture, closer, speed = room.look(begins)
        except Exception as exc:  # noqa: BLE001 - no screen, for example
            log.warning("no pictures: %s", exc)
            why = "What the cameras see and the speed could not be checked on this computer."
            problems.append(_problem("pictures", None, why, False))
        else:
            problems += seen
            if speed < FAST_ENOUGH:
                why = "This computer may be too slow for this scene with two cameras."
                problems.append(_problem("speed", None, why, False))
            try:
                view = room.view()
            except Exception as exc:  # noqa: BLE001 - what was found before stays
                log.warning("no look through the gripper camera: %s", exc)
                why = "What the gripper camera sees could not be checked on this computer."
                problems.append(_problem("pictures", None, why, False))
    return {
        "ok": not any(problem["blocking"] for problem in problems),
        "problems": problems,
        "reach_map": reach_map,
        "speed": speed,
        "picture": picture,
        "closer": closer,
        "view": view,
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

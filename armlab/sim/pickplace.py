"""How the simulated arm takes an object and puts it in a container, from how everything lies now.

Runs in a process of its own: one JSON object on stdin, one line of JSON on stdout. Each way is
tried in the physics of the scene first, with the limits that the agent will apply. Only one that
worked there is answered, as the joint goals of every tick."""

from __future__ import annotations

import contextlib
import itertools
import json
import logging
import math
import os
import random
import sys
import time
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

import numpy as np

from armlab.hw.base import JOINTS, Positions
from armlab.motion import clip, limit_step
from armlab.sim import expert, scene, scenebuild, scenefile, units
from armlab.sim.scenecheck import LEANS_DEG, Grip, Room
from armlab.sim.scenefile import Container, Object, SceneFile

log = logging.getLogger("armlab.sim.pickplace")

HZ = 60
LONGEST_S = 25.0  # of looking for a way
TIPPED_DEG = 12.0  # more than this and it does not stand or lie on one of its sides
LIFTED_M = 0.05
OTHERS_M = 0.015  # what else is on the table stays where it is
SAFE_SPEED = 0.85  # of what the agent allows: a plan must not lag behind its own clock
REST_S = 1.0  # after the arm let go
OVER_M, RAISE_M = 0.06, 0.10  # the hand before it takes something, and with it
OVER_RIM_M = (0.05, 0.025)  # what it holds, on its way over the container
SHUT, OPEN = 0.3, 1.0  # rad of the gripper, for where it fits
PUT_LEANS = (*LEANS_DEG, 60, -15, -30)
WAYS_DOWN = 4  # tried for each grip that held
SPOTS, BETWEEN_M = 6, 0.02  # places in a container that something lies in already
SPOT_M, APART_M = 0.01, 0.004  # between the places that are looked at, and from what lies there
# The arm is never exactly on time, nor does an object slip in the fingers the same way twice. A
# way that only just works, such as a pencil that falls off the open jaw to the right side, does
# not work every time. So the one is taken that works most often with small differences.
TRIES = 12
OFF_M, OFF_DEG, LATE = 0.002, 3.0, 3  # how far the object lies off, and ticks that come late
UNEVEN = 0.25  # of a tick, longer or shorter

IN_IT = '"{}" is in "{}" already.'
HELD = '"{}" is in the gripper. Put the objects in new places first.'
FALLEN = '"{}" leans on something or has fallen over. Put the objects back in their places first.'
AWAY = '"{}" is not on the table.'
NO_ROOM = 'There is no room left for "{}" in "{}".'
NO_REACH = 'The arm does not reach "{}" where it lies now.'
NO_LIFT = 'The gripper reaches "{}" but could not lift it when this was tried in the simulation.'
NO_DROP = 'The arm lifted "{}" but found no way to put it in "{}" when this was tried.'
PUSHES = "Every way that was tried pushes something else away."
ITSELF = "In every way that was tried the arm touches itself."


class NoWay(Exception):
    """Why it cannot be done, in one sentence."""


class Step(NamedTuple):
    joints: Any  # rad, in the order of JOINTS
    seconds: float


class Lying(NamedTuple):
    """An object on one of its sides, as if it had been made like that."""

    part: Object
    turn: float  # degrees
    above: float  # its lowest point above the table


def _lying(part: Object, place: list[float]) -> Lying:
    """ValueError when it is on none of its sides."""
    x, y, z, qw, qx, qy, qz = place
    turn = np.array(
        [
            [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qw * qz), 2 * (qx * qz + qw * qy)],
            [2 * (qx * qy + qw * qz), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qw * qx)],
            [2 * (qx * qz - qw * qy), 2 * (qy * qz + qw * qx), 1 - 2 * (qx * qx + qy * qy)],
        ]
    )
    size = part.extent
    if part.shape == "sphere":
        return Lying(part, 0.0, z - size[2] / 2)
    up = int(np.abs(turn[2]).argmax())
    if abs(turn[2, up]) < math.cos(math.radians(TIPPED_DEG)):
        raise ValueError
    if part.shape == "pencil":  # round: it may have rolled, but it has no other side to lie on
        if up == 0:
            raise ValueError
    elif up != 2 or turn[2, 2] < 0:
        if part.shape not in ("box", "cylinder"):
            raise ValueError
        along, across = (axis for axis in range(3) if axis != up)
        size = (size[along], size[across], size[up])
        part = part.model_copy(update={"shape": "box", "size": size})
        return Lying(part, _degrees(turn[:, along]), z - size[2] / 2)
    return Lying(part, _degrees(turn[:, 0]), z - size[2] / 2)


def _radius(part: Object) -> float:
    """Of the circle around it, seen from above, however it is turned."""
    length, width, _ = part.extent
    return (
        length if part.shape in ("sphere", "cylinder", "cone") else math.hypot(length, width)
    ) / 2


def _degrees(axis: Any) -> float:
    return math.degrees(math.atan2(axis[1], axis[0]))


class Hand(Room):
    """The scene as it is now. In ``self.data`` a way is tried out. ``between`` is called all the
    time: it may wait, which does not take from the time to look, or raise."""

    leans = (*LEANS_DEG, -15, -30)  # near its foot the arm has to reach back

    def __init__(
        self,
        file: SceneFile,
        *,
        joints: Positions,
        objects: dict[str, list[float]],
        gripper_turn: int = 0,
        max_speed: float = 150.0,
        max_relative_target: float | None = 10.0,
        joint_margin_deg: float = 3.0,
        friction: float = 1.0,
        mass: float = 1.0,
        between: Callable[[], None] = lambda: None,
    ) -> None:
        self._between, self._until = between, math.inf
        super().__init__(file)
        m = self.model
        scene.change_physics(m, m.body(scenebuild.item(self.target.id)).id, friction, mass)
        m.body_quat[self.gripper] = scene.turned(m.body_quat[self.gripper].copy(), gripper_turn)
        self.now = {part.id: objects[part.id] for part in self.free}
        self._radians = scene.joint_limits(m)
        self._limits = units.limits_to_arm_units(self._radians, joint_margin_deg)
        self._hard = units.limits_to_arm_units(self._radians, 0.0)
        self._most, self._speed = max_relative_target, max_speed
        self.name = self.target.id  # before it becomes what lies there
        x, y, _ = self.now[self.name][:3]
        if not self._on_table(x, y):
            raise NoWay(AWAY.format(self.name))
        self.at = (x, y)
        self.success = self.table.success(m)
        self._arm = np.array(self.is_arm)
        self.begin(joints)
        self._from_the_start = self._touching(self.data)  # it was stopped like that
        self._rubs = False
        self._already()
        try:
            self.lying = _lying(self.target, self.now[self.name])
        except ValueError:
            raise NoWay(FALLEN.format(self.name)) from None
        self.target = self.lying.part
        self.grips = [grip._replace(z=grip.z + self.lying.above) for grip in self._grips()]

    def _pause(self) -> None:
        began = time.monotonic()
        self._between()
        self._until += time.monotonic() - began

    def _late(self) -> bool:
        return time.monotonic() > self._until

    def _reach(self, *where: Any) -> Any:
        self._pause()
        return super()._reach(*where)

    def _on_table(self, x: float, y: float) -> bool:
        middle_x, middle_y, _ = scene.TABLE_POS
        long, wide = self.file.table.size
        return abs(x - middle_x) < long / 2 and abs(y - middle_y) < wide / 2

    def _away(self, data: Any, parts: list[Object]) -> None:
        """Only what is taken: everything else is in the way where it is."""
        for part in self.free:
            start = self.places[part.id]
            place = self.now[part.id] if part.id != self.name else [5.0, 5.0, 0.1, 1, 0, 0, 0]
            data.qpos[start : start + 7] = place

    def begin(self, joints: Positions) -> None:
        self.mj.mj_resetData(self.model, self.data)
        self.data.qpos[self.qpos] = [
            units.to_radians(j, joints[j], self._radians[j]) for j in JOINTS
        ]
        for part in self.free:
            start = self.places[part.id]
            self.data.qpos[start : start + 7] = self.now[part.id]
        scene.hold(self.model, self.data)
        self.mj.mj_forward(self.model, self.data)

    def _already(self) -> None:
        self.success.reset()
        state = self.copy(self.data)
        for _ in range(round(0.7 / self.model.opt.timestep)):
            self.mj.mj_step(self.model, state)
            if self.success.update(state):
                raise NoWay(IN_IT.format(self.name, self.into.id))
        if self.success._is_held(self.data) and self.now[self.name][2] > LIFTED_M:
            raise NoWay(HELD.format(self.name))

    def copy(self, data: Any) -> Any:
        """With everything that belongs to it, also the goals that are on their way."""
        found = self.mj.MjData(self.model)
        self.mj.mj_copyData(found, self.model, data)
        return found

    # -------------------------------------------------------- from joints to goals

    def units(self, q: Any) -> Any:
        return expert._to_units_vec(np.clip(q, self.low, self.high), self._radians)

    def goals(self, begin: Any, steps: list[Step]) -> list[Any]:
        """The goal of every tick on the way through ``steps``, slow at both ends of each."""
        found, here = [], begin
        for joints, seconds in steps:
            to = self.units(joints)
            most = SAFE_SPEED * self._speed
            fast = math.pi / 2 * float(np.abs(to - here).max()) / most
            ticks = max(1, math.ceil(max(seconds, fast) * HZ))
            for n in range(1, ticks + 1):
                found.append(here + (to - here) * (0.5 - 0.5 * math.cos(math.pi * n / ticks)))
            here = to
        return found

    def _touching(self, data: Any) -> set[frozenset[int]]:
        """The parts of the arm that touch each other."""
        pairs = data.contact.geom
        pairs = self.model.geom_bodyid[pairs[self._arm[pairs].all(axis=1)]]
        return {frozenset(pair) for pair in pairs.tolist()}

    def _again(self) -> None:
        """Before a way is tried."""
        self.success.reset()
        self._rubs = False

    def _joints(self, data: Any) -> Positions:
        here = dict(zip(JOINTS, data.qpos[self.qpos].tolist(), strict=True))
        return units.radians_to_positions(here, self._radians)

    def play(
        self, data: Any, goals: list[Any], sent: Positions, uneven: random.Random | None = None
    ) -> Positions:
        """What the control loop and the simulated arm would make of ``goals``."""
        tick, owed = 1 / HZ / self.model.opt.timestep, 0.0
        for goal in goals:
            self._pause()
            wanted = limit_step(sent, dict(zip(JOINTS, goal, strict=True)), self._speed / HZ)
            given = clip(clip(wanted, self._limits)[0], self._hard)[0]
            if self._most is not None:
                here = self._joints(data)
                given = {
                    j: min(max(v, here[j] - self._most), here[j] + self._most)
                    for j, v in given.items()
                }
            sent = given
            data.ctrl[self.motors] = [
                units.to_radians(j, given[j], self._radians[j]) for j in JOINTS
            ]
            owed += tick * (1 + uneven.uniform(-UNEVEN, UNEVEN) if uneven else 1)
            steps = round(owed)
            owed -= steps
            for _ in range(steps):
                self.mj.mj_step(self.model, data)
                self._rubs = self._rubs or not self._touching(data) <= self._from_the_start
                self.success.update(data)
        return sent

    # -------------------------------------------------------- ways

    def _undisturbed(self, data: Any) -> bool:
        for part in self.free:
            start = self.places[part.id]
            here, there = data.qpos[start : start + 3], self.now[part.id][:3]
            if part.id != self.name and math.dist(here, there) > OTHERS_M:
                return False
        return True

    def _down(self, held: tuple, grip: Grip) -> Iterator[tuple[Any, Any]]:
        """The joints over the container and lower, where it lets go; the best ways first."""
        _, yaw, _, grasp, _ = held
        relative = yaw - math.radians(self.lying.turn)
        length, width, _ = self.target.extent
        ways = []
        into = self.into
        rim = scenebuild.BOTTOM + into.height
        ahead = math.atan2(into.at[1], into.at[0] - scene.PAN_X)
        for lean in PUT_LEANS:
            for turn, flat in self._turns(into, length, width, ahead):
                if not flat and lean < 45:  # its end has to go in first
                    continue
                # How far the fingers hold it above its lowest point.
                up = grip.z - self.lying.above
                if not flat:
                    up = math.sin(math.radians(lean)) * max(length, width) / 2
                ends = [rim + 0.01] if flat else [rim - 0.02, rim + 0.01]
                if flat and into.height > 0.03:
                    ends.insert(0, scenebuild.BOTTOM + 0.02)
                ways += [(flat, lean, turn, end + up, rim + up) for end in ends]
        ways.sort(key=lambda way: (not way[0], abs(way[1]) if way[0] else abs(way[1] - 50)))
        for (_, lean, turn, z, clear), (x, y) in itertools.product(ways, self.spots):
            c, s = math.cos(turn), math.sin(turn)
            point = np.array([x + c * grip.x - s * grip.y, y + s * grip.x + c * grip.y, z])
            low = self._reach(point, turn + relative, lean, grasp, SHUT)
            if low is None:
                continue
            for over in OVER_RIM_M:
                there = np.array([point[0], point[1], clear + over])
                high = self._reach(there, turn + relative, lean, grasp, SHUT)
                if high is not None:
                    yield high, low
                    break

    def _spots(self) -> list[tuple[float, float]]:
        """Where in the container it can go: the middle, or beside what lies in there, the place
        with the most room first."""
        into = self.into
        c, s = math.cos(math.radians(into.turn)), math.sin(math.radians(into.turn))
        taken = []
        for part in self.free:
            dx, dy = (self.now[part.id][n] - into.at[n] for n in (0, 1))
            x, y = c * dx + s * dy, c * dy - s * dx
            if part.id != self.name and all(
                abs(v) < inner / 2 for v, inner in zip((x, y), into.inner, strict=True)
            ):
                taken.append((x, y, _radius(part)))
        if not taken or into.shape == "cup":
            return [into.at]
        mine = _radius(self.target)
        most = [max(0.0, inner / 2 - mine) for inner in into.inner]
        steps = [np.linspace(-m, m, 2 * round(m / SPOT_M) + 1) for m in most]
        found = []
        for x, y in itertools.product(*steps):
            room = min(math.hypot(x - a, y - b) - size - mine for a, b, size in taken)
            if room > APART_M:
                found.append((-room, into.at[0] + c * x - s * y, into.at[1] + s * x + c * y))
        spots: list[tuple[float, float]] = []
        for _, x, y in sorted(found):
            if all(math.dist((x, y), other) > BETWEEN_M for other in spots):
                spots.append((x, y))
        return spots[:SPOTS]

    def _turns(
        self, into: Container, length: float, width: float, ahead: float
    ) -> Iterator[tuple[float, bool]]:
        """How the object can be turned as it goes in, and whether it lies flat in there."""
        first = math.radians(into.turn)
        inner = into.inner
        if into.shape == "cup":
            if math.hypot(length, width) < inner[0]:
                yield from ((first + n * math.pi / 4, True) for n in range(8))
        else:
            for quarter in range(4):
                long, wide = (length, width) if quarter % 2 == 0 else (width, length)
                if long < inner[0] and wide < inner[1]:
                    yield first + quarter * math.pi / 2, True
            if math.hypot(length, width) < min(inner):
                yield from ((first + (n + 0.5) * math.pi / 2, True) for n in range(4))
        along = 0.0 if length >= width else math.pi / 2
        for heading in (ahead, 0.0):
            yield from ((heading + along + half, False) for half in (0.0, math.pi))

    def find(self, longest_s: float | None = None) -> list[Any]:
        """The goals of every tick, each with the joints in the order of ``JOINTS``."""
        self.spots = self._spots()
        if not self.spots:
            raise NoWay(NO_ROOM.format(self.name, self.into.id))
        self._until = time.monotonic() + (LONGEST_S if longest_s is None else longest_s)
        begin, start = self.units(self.data.qpos[self.qpos]), self._joints(self.data)
        reached = held_it = pushed = rubbed = False
        best: list[Any] | None = None
        fewest = TRIES // 2 + 1  # what fails more often than that is no way
        for low, held, grip in self._holds():
            point, yaw, _, grasp, opened = held
            above = self._over(point, yaw, grasp, opened, OVER_M)
            high = self._over(point, yaw, grasp, opened, RAISE_M)
            if above is None or high is None:
                continue
            reached = True
            shut, up = low.copy(), high.copy()
            shut[5] = up[5] = self.low[5]
            wide = above.copy()
            taking = [Step(wide, 1.2), Step(low, 0.9), Step(shut, 0.7), Step(shut, 0.3)]
            taking += [Step(up, 1.0)]
            for way in (taking, [Step(self._raised(), 1.0), *taking]):
                if self._late():
                    break
                state = self.copy(self.data)
                self._again()
                goals = self.goals(begin, way)
                sent = self.play(state, goals, start)
                z = float(state.qpos[self.places[self.name] + 2])
                if not self._undisturbed(state):
                    pushed = True
                    continue
                if self._rubs:
                    rubbed = True
                    continue
                if z - self.now[self.name][2] < LIFTED_M:
                    continue
                held_it = True
                for tried, (over, down) in enumerate(self._down(held, grip)):
                    if tried == WAYS_DOWN * min(2, len(self.spots)) or self._late():
                        break
                    if (rest := self._let_go(state, up, over, down, sent)) is None:
                        continue
                    whole = [begin, *goals, *rest]
                    if (failed := self._failures(whole, start, fewest)) == 0:
                        return whole
                    if failed < fewest:
                        best, fewest = whole, failed
                break  # the other way to the same grip holds it no better
            if self._late():
                break
        if best is not None:
            return best
        into = self.into.id
        if held_it:
            raise NoWay(NO_DROP.format(self.name, into))
        if pushed:
            raise NoWay(PUSHES)
        if rubbed:
            raise NoWay(ITSELF)
        raise NoWay((NO_LIFT if reached else NO_REACH).format(self.name))

    def _holds(self) -> Iterator[tuple[Any, tuple, Grip]]:
        grips = self.grips
        for grip in grips:
            self.grips = [grip]
            for low, held in self._hold((*self.at, self.lying.turn)):
                yield low, held, grip
        self.grips = grips

    def _over(self, point: Any, yaw: float, grasp: Any, opened: float, by: float) -> Any:
        ways = (self._reach(point + [0, 0, by], yaw, lean, grasp, opened) for lean in PUT_LEANS)
        return next((q for q in ways if q is not None), None)

    def _raised(self) -> Any:
        """Up from where the arm is now, before it turns."""
        q = self.rest.copy()
        q[0], q[5] = self.data.qpos[self.qpos[0]], OPEN
        return q

    def _failures(self, goals: list[Any], start: Positions, most: int) -> int:
        """How often it does not work with small differences; counted up to ``most``."""
        at, failed = self.places[self.name], 0
        for n in range(TRIES):
            rng, tried = random.Random(n), self.copy(self.data)
            tried.qpos[at] += rng.uniform(-OFF_M, OFF_M)
            tried.qpos[at + 1] += rng.uniform(-OFF_M, OFF_M)
            half = math.radians(rng.uniform(-OFF_DEG, OFF_DEG)) / 2
            about_z = np.array([math.cos(half), 0.0, 0.0, math.sin(half)])
            before = tried.qpos[at + 3 : at + 7].copy()
            self.mj.mju_mulQuat(tried.qpos[at + 3 : at + 7], about_z, before)
            self._again()
            late = [goals[0]] * rng.randint(0, LATE)
            self.play(tried, late + goals + [goals[-1]] * round(REST_S * HZ), start, rng)
            if self._rubs or not self.success.update(tried) or not self._undisturbed(tried):
                failed += 1
                if failed >= most:
                    break
        return failed

    def _let_go(self, state: Any, up: Any, over: Any, down: Any, sent: Positions) -> Any:
        shut = self.low[5]
        over, down = over.copy(), down.copy()
        over[5] = down[5] = shut
        first = over.copy()
        first[0] = up[0]  # as high as it goes, then to the side
        opened, away = down.copy(), over.copy()
        opened[5] = away[5] = OPEN
        steps = [Step(first, 0.8), Step(over, 1.2), Step(down, 0.7), Step(opened, 0.5)]
        goals = self.goals(self.units(up), [*steps, Step(away, 0.7)])
        tried = self.copy(state)
        self._again()
        sent = self.play(tried, goals, sent)
        self.play(tried, [goals[-1]] * round(REST_S * HZ), sent)
        if not self._rubs and self.success.update(tried) and self._undisturbed(tried):
            return goals
        return None


def plan(request: dict[str, Any]) -> dict[str, Any]:
    """``NoWay`` when there is none."""
    file = scenefile.validate(request["scene"])
    task = file.task.model_copy(update={"put": request["put"], "into": request["into"]})
    hand = Hand(file.model_copy(update={"task": task}), **request["now"])
    goals = hand.find()
    return {"fps": HZ, "goals": [[round(float(v), 3) for v in goal] for goal in goals]}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s", stream=sys.stderr)
    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):  # not allowed everywhere
            os.nice(10)  # the arm is running: it goes first
    request = json.load(sys.stdin)
    try:
        import mujoco  # noqa: F401
    except ImportError:
        answer: dict[str, Any] = {"missing": "mujoco"}
    else:
        try:
            answer = {"plan": plan(request)}
        except NoWay as exc:
            answer = {"error": str(exc)}
    print(json.dumps(answer, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()

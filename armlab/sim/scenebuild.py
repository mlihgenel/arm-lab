"""What the simulation puts on the table: a built-in scene, or one from a user's file.

Both have the same parts (``Setup``), so the process does not ask which one it runs. The built-in
scenes stay exactly as datasets were recorded in them (``scene.py``).

A user's file has already been checked (``scenefile``). The things in it are called ``item-<id>``
in the model, since the arm has parts with names like "gripper". Only finding places and writing the
model happens here: neither needs MuJoCo.
"""

from __future__ import annotations

import json
import logging
import math
import random
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from typing import Any, NamedTuple, Protocol

from armlab.sim import scene, scenefile, scenelook, solids
from armlab.sim.scenefile import Container, Object, SceneFile

log = logging.getLogger("armlab.sim.scenebuild")

Point = tuple[float, float]
Polygon = list[Point]
Place = tuple[float, float, float]  # x, y in metres and the turn in degrees

WALL, BOTTOM = 0.006, 0.006  # how thick a container is
CUP_SIDES = 12
SCENE_CAMERA = "scene-camera"
LIFT = 0.0005  # an object begins this far above the table
APART = 0.005  # between any two things when an episode begins
FINGERS = 0.025  # room for the gripper between the object to move and a container
TRIES, STARTS = 100, 5  # the arm is not simulated while a place is looked for
MANY_CONTACTS = "256M"  # MuJoCo ends the process when it runs out of memory for them
VARIATIONS = ("place", "look", "all")  # of generated episodes; each adds to the one before
FULL = 3  # seeds in a row without a place: there is hardly any room


class NoPlace(RuntimeError):
    """The start areas leave no room for an object: ``thing``, if it is one of them."""

    def __init__(self, why: str, thing: str | None = None) -> None:
        super().__init__(why)
        self.thing = thing


class Setup(Protocol):
    cameras: dict[str, str]  # source of a recorded camera -> camera of the model

    def xml(self, seed: int, offwidth: int, offheight: int) -> str: ...
    def scene_id(self) -> str: ...
    def success(self, model: Any) -> scene.InBin: ...
    def begin(self, model: Any, data: Any, probe: Any, seed: int) -> int:
        """Called once with the arm in its first pose; the seed whose places the objects have."""

    def reset(self, model: Any, data: Any, probe: Any, seed: int) -> int | None:
        """New places for ``seed`` or the next one that is free; None: nothing was moved."""


class BuiltInTable:
    def __init__(self, name: str) -> None:
        self.name = scene.validate_scene(name)
        self.cameras = scene.RECORDED_CAMERAS

    def xml(self, seed: int, offwidth: int, offheight: int) -> str:
        return scene.build_scene_xml(seed, scene=self.name, offwidth=offwidth, offheight=offheight)

    def scene_id(self) -> str:
        return scene.compute_scene_id(scene=self.name)

    def success(self, model: Any) -> scene.InBin:
        return scene.InBin(model, scene=self.name)

    def begin(self, model: Any, data: Any, probe: Any, seed: int) -> int:
        return seed  # its place is in the model

    def reset(self, model: Any, data: Any, probe: Any, seed: int) -> int | None:
        if self.name == scene.DEFAULT_SCENE:
            return scene.reset_cube(model, data, probe, seed)
        return scene.reset_object(model, data, probe, seed, scene=self.name)


# ---------------------------------------------------------------- places


class Area(NamedTuple):
    """A part of where the object of the task may begin, in metres on the table."""

    x: tuple[float, float]
    y: tuple[float, float]


MIN_AREA_SHARE = 0.02


def check_area(area: Area, file: SceneFile | None) -> None:
    if file is None:
        raise ValueError("only a scene of the user has an area to choose a part of")
    start = next(part for part in file.objects if part.id == file.task.put).start
    share = 1.0
    for axis, (low, high), whole in zip("xy", area, (start.x, start.y), strict=True):
        least, most = whole if isinstance(whole, tuple) else (whole, whole)
        if not least <= low <= high <= most:
            raise ValueError(
                f"the area must be inside the start area: {axis} from {least:g} to {most:g}"
            )
        span = most - least
        if span > 0:
            share *= (high - low) / span
    if share < MIN_AREA_SHARE - 1e-9:
        raise ValueError("the area is too small: it must cover at least 2% of the start area")


def item(name: str) -> str:
    return f"item-{name}"


def _turned(points: Polygon, x: float, y: float, degrees: float) -> Polygon:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(x + c * px - s * py, y + s * px + c * py) for px, py in points]


def _rectangle(half_x: float, half_y: float) -> Polygon:
    return [(half_x, half_y), (-half_x, half_y), (-half_x, -half_y), (half_x, -half_y)]


def _round(radius: float) -> Polygon:
    """A polygon around the circle."""
    outer, step = radius / math.cos(math.pi / 16), math.pi / 8
    return [(outer * math.cos(n * step), outer * math.sin(n * step)) for n in range(16)]


def _object_shape(part: Object) -> Polygon:
    length, width, _ = part.extent
    round_ = part.shape in ("cylinder", "sphere", "cone")
    return _round(length / 2) if round_ else _rectangle(length / 2, width / 2)


def container_area(part: Container) -> Polygon:
    half_x, half_y = (inner / 2 + WALL for inner in part.inner)
    if part.shape == "cup":  # its corners
        half_x /= math.cos(math.pi / CUP_SIDES)
    shape = _round(half_x) if part.shape == "cup" else _rectangle(half_x, half_y)
    return _turned(shape, *part.at, part.turn)


def arm_area() -> Polygon:
    return _round(scene.ARM_BASE_CLEARANCE)


def gap(first: Polygon, second: Polygon, enough: float = math.inf) -> float:
    """At least this far apart; negative when they overlap (both are convex). More than ``enough``
    is not worked out."""
    best = -math.inf
    for shape in (first, second):
        for (ax, ay), (bx, by) in zip(shape, shape[1:] + shape[:1], strict=True):
            length = math.hypot(bx - ax, by - ay)
            nx, ny = (by - ay) / length, (ax - bx) / length
            one = [nx * x + ny * y for x, y in first]
            other = [nx * x + ny * y for x, y in second]
            best = max(best, min(other) - max(one), min(one) - max(other))
            if best >= enough:
                return best
    return best


def on_table(file: SceneFile, area: Polygon) -> bool:
    half_x, half_y = (length / 2 for length in file.table.size)
    middle_x, middle_y, _ = scene.TABLE_POS
    return all(abs(x - middle_x) <= half_x and abs(y - middle_y) <= half_y for x, y in area)


def _draw(rng: random.Random, value: float | tuple[float, float]) -> float:
    return rng.uniform(*value) if isinstance(value, tuple) else value


def places(file: SceneFile, seed: int) -> dict[str, Place]:
    """Where each object begins with ``seed``: in its area, on the table and touching nothing.
    ``NoPlace`` names an object for which there is no room."""
    rng = random.Random(seed)
    fixed = [(arm_area(), 0.0, 0.0)]
    for container in file.containers:
        # A pencil is grasped in its middle, far from its ends: it can begin beside a container.
        fixed.append((container_area(container), APART, FINGERS))
    shapes = {part.id: _object_shape(part) for part in file.objects}
    standing: dict[str, Place] = {}
    for part in file.objects:
        if part.fixed:  # they may touch each other and the containers, as a fence does
            place = tuple(_draw(rng, v) for v in (part.start.x, part.start.y, part.start.turn))
            area = _turned(shapes[part.id], *place)
            if not on_table(file, area) or gap(area, arm_area()) < 0:
                raise NoPlace(f'"{part.id}" stands in the arm or over the edge', part.id)
            standing[part.id] = place
            fixed.append((area, APART, APART))
    # Who has only one place goes first, so that nobody else takes it.
    order = sorted(
        (part for part in file.objects if not part.fixed),
        key=lambda part: any(isinstance(v, tuple) for _, v in part.start),
    )
    crowded = ""
    for _ in range(STARTS):
        found = dict(standing)
        taken = list(fixed)
        for part in order:
            fingers = part.id == file.task.put and part.shape != "pencil"
            for _ in range(TRIES):
                place = tuple(_draw(rng, v) for v in (part.start.x, part.start.y, part.start.turn))
                area = _turned(shapes[part.id], *place)
                if on_table(file, area) and all(
                    gap(area, other, far) >= far
                    for other, far in (
                        (o, wide if fingers else narrow) for o, narrow, wide in taken
                    )
                ):
                    found[part.id] = place
                    taken.append((area, APART, APART))
                    break
            else:
                crowded = part.id
                break
        if len(found) == len(file.objects):
            return found
    raise NoPlace(f'there is no free place for "{crowded}" in its start area', crowded)


def pose(part: Object, x: float, y: float, degrees: float) -> list[float]:
    """Position and turn of the middle of an object that stands on the table."""
    half = math.radians(degrees) / 2
    return [x, y, part.extent[2] / 2 + LIFT, math.cos(half), 0.0, 0.0, math.sin(half)]


# ---------------------------------------------------------------- the model


def _rgba(color: str) -> tuple[float, ...]:
    return (*(round(int(color[n : n + 2], 16) / 255, 4) for n in (1, 3, 5)), 1.0)


def _text(values: Sequence[float]) -> str:
    return " ".join(f"{value:.6g}" for value in values)


def _solid_geom(solid: solids.Solid) -> dict[str, str]:
    """How MuJoCo calls a solid that it knows by itself: it wants half of each length."""
    length, width, height = (side / 2 for side in solid.size)
    size = {"box": (length, width, height), "cylinder": (length, height), "sphere": (length,)}
    return {"type": solid.kind, "size": _text(size[solid.kind])}


def _add_mesh(asset: ET.Element, name: str, solid: solids.Solid) -> dict[str, str]:
    points, faces = solids.HULLS[solid.kind]
    vertex = (v * side for point in points for v, side in zip(point, solid.size, strict=True))
    face = " ".join(str(corner) for one in faces for corner in one)
    ET.SubElement(asset, "mesh", name=name, vertex=_text(tuple(vertex)), face=face)
    return {"type": "mesh", "mesh": name}


def _add_object(asset: ET.Element, worldbody: ET.Element, part: Object) -> None:
    name = item(part.id)
    if part.fixed:
        assert not isinstance(part.start.x, tuple) and not isinstance(part.start.y, tuple)
        assert not isinstance(part.start.turn, tuple)
        place = pose(part, part.start.x, part.start.y, part.start.turn)
        at = {"pos": _text(place[:3]), "quat": _text(place[3:])}
        body = ET.SubElement(worldbody, "body", name=name, **at)
    else:
        at = {"pos": _text(pose(part, 0.2, 0.0, 0.0)[:3])}
        body = ET.SubElement(worldbody, "body", name=name, **at)
        ET.SubElement(body, "freejoint", name=name)
    if part.shape == "pencil":
        scene.add_pencil(body, name, part.mass, _rgba(part.color))
        return
    pieces = part.solids()
    whole = sum(solids.volume(solid) for solid, _ in pieces)
    for n, (solid, color) in enumerate(pieces):
        label = f"{name}_shape" if len(pieces) == 1 else f"{name}_{n}"
        hull = solid.kind in solids.HULLS
        kind = _add_mesh(asset, label, solid) if hull else _solid_geom(solid)
        there = {} if solid.pos == (0, 0, 0) else {"pos": _text(solid.pos)}
        if solid.quat != solids.UPRIGHT:
            there["quat"] = _text(solid.quat)
        share = part.mass * solids.volume(solid) / whole if len(pieces) > 1 else part.mass
        ET.SubElement(
            body,
            "geom",
            name=label,
            **kind,
            **there,
            mass=str(share),
            rgba=_text(_rgba(color)),
            condim="6",
            friction="1.0 0.005 0.0005",
        )


def _add_container(worldbody: ET.Element, part: Container) -> None:
    name, rgba = item(part.id), _text(_rgba(part.color))
    half = math.radians(part.turn) / 2
    turn = _text((math.cos(half), 0, 0, math.sin(half)))
    body = ET.SubElement(worldbody, "body", name=name, pos=_text((*part.at, 0)), quat=turn)

    def add(label: str, kind: str, pos: Sequence[float], size: Sequence[float], turn: float = 0.0):
        ET.SubElement(
            body,
            "geom",
            name=f"{name}_{label}",
            type=kind,
            pos=_text(pos),
            quat=_text((math.cos(turn / 2), 0, 0, math.sin(turn / 2))),
            size=_text(size),
            rgba=rgba,
        )

    middle, (half_x, half_y) = BOTTOM + part.height / 2, (inner / 2 for inner in part.inner)
    if part.shape == "cup":
        add("bottom", "cylinder", (0, 0, BOTTOM / 2), (half_x + WALL, BOTTOM / 2))
        reach, step = half_x + WALL / 2, 2 * math.pi / CUP_SIDES
        side = (WALL / 2, (half_x + WALL) * math.tan(step / 2), part.height / 2)
        for n in range(CUP_SIDES):
            where = (reach * math.cos(n * step), reach * math.sin(n * step), middle)
            add(f"wall{n}", "box", where, side, n * step)
        return
    add("bottom", "box", (0, 0, BOTTOM / 2), (half_x + WALL, half_y + WALL, BOTTOM / 2))
    for label, sign in (("p", 1), ("n", -1)):
        across = (sign * (half_x + WALL / 2), 0, middle)
        add(f"wall_{label}x", "box", across, (WALL / 2, half_y + WALL, part.height / 2))
        along = (0, sign * (half_y + WALL / 2), middle)
        add(f"wall_{label}y", "box", along, (half_x, WALL / 2, part.height / 2))


def _add_scene_camera(worldbody: ET.Element, file: SceneFile) -> None:
    camera = file.cameras.scene
    if camera.view is not None:
        scene.add_camera(worldbody, SCENE_CAMERA, *scene.OVERVIEW_CAMERAS[camera.view])
        return
    assert camera.pos is not None and camera.target is not None and camera.fov is not None
    dx, dy, dz = (b - a for a, b in zip(camera.pos, camera.target, strict=True))
    # Looking down there is no "up": away from the arm is at the top, as in the view "top".
    down = math.hypot(dx, dy) < 0.05 * abs(dz)
    up = (1.0, 0.0, 0.0) if down else (0.0, 0.0, 1.0)
    scene.add_camera(worldbody, SCENE_CAMERA, camera.pos, camera.target, camera.fov, up)


def build_user_scene_xml(
    file: SceneFile, *, offwidth: int = 640, offheight: int = 480, meshdir: str | None = None
) -> str:
    """The MJCF of ``file``. The objects are all at one place: ``UserTable.begin`` puts them."""
    root = ET.parse(scene.SO101_XML).getroot()
    if any(part.shape == "pencil" for part in file.objects):
        scene.grip_firmly(root)
    scene.set_meshdir(root, scene.SO101_XML, meshdir)
    scene.delay_goals(root, scene.GOAL_DELAY_S)
    asset, worldbody = root.find("asset"), root.find("worldbody")
    assert asset is not None and worldbody is not None
    if any(part.shape == "pencil" for part in file.objects):
        scene.add_pencil_mesh(asset)
    if any(part.parts for part in file.objects):  # each part touches by itself
        ET.SubElement(root, "size", memory=MANY_CONTACTS)
    scene.set_picture_size(root, offwidth, offheight)
    plain = file.look == "classic"  # only a built-in scene that is described as a file
    if plain:
        scene.add_sky(asset)
        scene.add_light(worldbody, "0.9 0.9 0.9")
    else:
        scenelook.paint_arm(root)
        scenelook.add_light_and_sky(root, file.look, file.light)
    scene.add_camera(
        worldbody,
        scene.OVERVIEW_CAMERA,
        *scene.OVERVIEW_CAMERAS[scene.DEFAULT_OVERVIEW_ANGLE],
    )
    for name, view in scene.OVERVIEW_CAMERAS.items():
        scene.add_camera(worldbody, name, *view)
    _add_scene_camera(worldbody, file)
    half = (file.table.size[0] / 2, file.table.size[1] / 2, scene.TABLE_HALF[2])
    color = file.table.color or scenelook.MATERIALS[file.table.material]
    scene.add_table(worldbody, half, _rgba(color))
    if not plain:
        folder = None if meshdir is None else "textures"
        own = file.table.color is not None
        scenelook.add_surface(root, file.table.material, folder, plain=own)
    for container in file.containers:
        _add_container(worldbody, container)
    for part in file.objects:
        _add_object(asset, worldbody, part)
    scene.firm_contact(root)
    return ET.tostring(root, encoding="unicode")


# ---------------------------------------------------------------- in the simulation


class InContainer(scene.InBin):
    """Whether the object of the task lies on the bottom of its container, let go and still."""

    def __init__(self, model: Any, file: SceneFile) -> None:
        target = next(part for part in file.objects if part.id == file.task.put)
        self._into = next(part for part in file.containers if part.id == file.task.into)
        body, joint = model.body(item(target.id)).id, model.joint(item(target.id))
        self._corner_radius = math.hypot(*target.extent) / 2
        self._pos, self._vel = int(joint.qposadr[0]), int(joint.dofadr[0])
        self._target_geoms = {i for i, b in enumerate(model.geom_bodyid) if int(b) == body}
        self._bottom = int(model.geom(f"{item(self._into.id)}_bottom").id)
        self._arm = [
            int(b) != 0 and not model.body(int(b)).name.startswith(item(""))
            for b in model.geom_bodyid
        ]
        self._since = None

    def _lies_there(self, data: Any) -> bool:
        x, y = data.qpos[self._pos : self._pos + 2].tolist()
        [(along, across)] = _turned(
            [(x - self._into.at[0], y - self._into.at[1])], 0, 0, -self._into.turn
        )
        half_x, half_y = (inner / 2 for inner in self._into.inner)
        if self._into.shape == "cup":
            if math.hypot(along, across) >= half_x:
                return False
        elif abs(along) >= half_x or abs(across) >= half_y:
            return False
        if not self._is_still(data) or self._is_held(data):
            return False
        return any(
            self._bottom in pair
            and (pair[0] in self._target_geoms or pair[1] in self._target_geoms)
            for pair in data.contact.geom.tolist()
        )


class UserTable:
    def __init__(self, file: SceneFile) -> None:
        self.file = file
        self.cameras = {**scene.RECORDED_CAMERAS, "sim://scene": SCENE_CAMERA}

    def xml(self, seed: int, offwidth: int, offheight: int) -> str:
        return build_user_scene_xml(self.file, offwidth=offwidth, offheight=offheight)

    def scene_id(self) -> str:
        """The same only if a seed gives the same places too. Titles do not count."""
        content = scenefile.content(self.file)
        begins = {part["id"]: part["start"] for part in content["objects"]}
        task = (self.file.task.put, self.file.task.into)
        surface = scenelook.fingerprint(self.file.table.material)
        rules = json.dumps([begins, task, WALL, APART, FINGERS, surface], sort_keys=True)
        return scene.identity(build_user_scene_xml(self.file, meshdir="assets") + rules)

    def success(self, model: Any) -> scene.InBin:
        return InContainer(model, self.file)

    def begin(self, model: Any, data: Any, probe: Any, seed: int) -> int:
        if (used := self.reset(model, data, probe, seed)) is not None:
            return used
        places(self.file, seed)  # NoPlace says which object has no room
        raise NoPlace("the arm is in the way of the objects")

    def reset(self, model: Any, data: Any, probe: Any, seed: int) -> int | None:
        import mujoco

        free = [part for part in self.file.objects if not part.fixed]
        bodies = {int(model.body(item(part.id)).id) for part in free}
        loose = {i for i, b in enumerate(model.geom_bodyid) if int(b) in bodies}
        table = int(model.geom("table").id)
        joints = {part.id: model.joint(item(part.id)) for part in free}
        probe.qpos[:] = data.qpos
        full = 0
        for step in range(scene.MAX_RESET_ATTEMPTS):
            used = (seed + step) % (scene.MAX_SEED + 1)
            try:
                found = places(self.file, used)
            except NoPlace:
                full += 1
                if full == FULL:
                    break
                continue
            for part in free:
                pos = int(joints[part.id].qposadr[0])
                probe.qpos[pos : pos + 7] = pose(part, *found[part.id])
            mujoco.mj_forward(model, probe)
            pairs = probe.contact.geom.tolist()
            if any((a in loose or b in loose) and table not in (a, b) for a, b in pairs):
                continue
            for joint in joints.values():
                pos, vel = int(joint.qposadr[0]), int(joint.dofadr[0])
                data.qpos[pos : pos + 7] = probe.qpos[pos : pos + 7]
                data.qvel[vel : vel + 6] = 0.0
            return used
        log.warning("no free places from seed %d", seed)
        return None


def setup(name: str, file: SceneFile | None = None) -> Setup:
    return BuiltInTable(name) if file is None else UserTable(file)

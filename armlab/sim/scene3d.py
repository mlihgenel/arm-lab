"""What a scene looks like, for the 3D view of the panel. Needs no MuJoCo.

The browser draws the table and the objects itself, from this description and the poses that
``/ws/live`` sends. It is read from the same XML that MuJoCo loads, so the two cannot differ.
Recorded pictures never come from the browser: they are drawn by MuJoCo. ``cameras`` lets the panel
show what they see as sharp as its own view.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from typing import Any

from armlab.sim import scene, scenebuild, scenelook
from armlab.sim.scenefile import SceneFile

PHYSICS_ONLY = "3"  # the geom group of shapes that are only there to be touched
UPRIGHT = [1.0, 0.0, 0.0, 0.0]
PLAIN = "studio"  # bright and even: the panel shows it in the light of its own


def _numbers(text: str | None, default: list[float]) -> list[float]:
    return default if text is None else [float(part) for part in text.split()]


def _color(rgba: str | None) -> str:
    red, green, blue, _ = _numbers(rgba, [0.5, 0.5, 0.5, 1.0])
    return "#" + "".join(f"{round(255 * part):02x}" for part in (red, green, blue))


def _geom(geom: ET.Element, meshes: dict[str, ET.Element]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "pos": _numbers(geom.get("pos"), [0.0, 0.0, 0.0]),
        "quat": _numbers(geom.get("quat"), UPRIGHT),
        "color": _color(geom.get("rgba")),
    }
    kind = geom.get("type")
    if kind == "box":
        half = _numbers(geom.get("size"), [])
        return {"shape": "box", "size": [round(2 * part, 6) for part in half], **out}
    if kind == "cylinder":
        radius, half_height = _numbers(geom.get("size"), [])
        width, height = round(2 * radius, 6), round(2 * half_height, 6)
        return {"shape": "cylinder", "width": width, "height": height, **out}
    if kind == "sphere":
        return {"shape": "sphere", "width": round(2 * float(geom.get("size", "0")), 6), **out}
    if kind == "mesh":
        mesh = meshes[geom.get("mesh", "")]
        faces = [int(part) for part in (mesh.get("face") or "").split()]
        return {
            "shape": "mesh",
            "vertices": _numbers(mesh.get("vertex"), []),
            "faces": faces,
            **out,
        }
    raise ValueError(f"the panel cannot draw a {kind!r}")


def _turned(euler: list[float]) -> list[list[float]]:
    """The rows of the matrix that turns about x, then the new y, then the new z."""
    (cx, cy, cz), (sx, sy, sz) = ([f(angle) for angle in euler] for f in (math.cos, math.sin))
    return [
        [cy * cz, -cy * sz, sy],
        [cx * sz + sx * sy * cz, cx * cz - sx * sy * sz, -sx * cy],
        [sx * sz - cx * sy * cz, sx * cz + cx * sy * sz, cx * cy],
    ]


def _camera(camera: ET.Element, on: str | None) -> dict[str, Any]:
    """``right`` and ``up`` of its picture, in the frame of ``on`` (None: the world). ``aspect`` is
    how wide it sees for its height; None: as the picture is."""
    if (axes := camera.get("xyaxes")) is not None:
        both = _numbers(axes, [])
        right, up = both[:3], both[3:]
    else:
        rows = _turned(_numbers(camera.get("euler"), [0.0, 0.0, 0.0]))
        right, up = [row[0] for row in rows], [row[1] for row in rows]
    aspect = None
    fovy = float(camera.get("fovy", "45"))
    if camera.get("sensorsize"):
        width, height = _numbers(camera.get("sensorsize"), [])
        focal = _numbers(camera.get("focal"), [])[1]
        fovy, aspect = math.degrees(2 * math.atan(height / 2 / focal)), width / height
    pos = _numbers(camera.get("pos"), [0.0, 0.0, 0.0])
    return {"on": on, "pos": pos, "right": right, "up": up, "fovy": fovy, "aspect": aspect}


def _cameras(world: ET.Element, names: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """What is recorded, by the ``path`` of the camera in the device file. The one on the gripper
    sits in a body without a place of its own, so it is in the frame of the gripper."""
    out = {}
    for source, name in names.items():
        fixed = world.find(f"camera[@name='{name}']")
        held = world.find(f".//body[@name='gripper']/body/camera[@name='{name}']")
        camera = held if fixed is None else fixed
        assert camera is not None
        out[source] = _camera(camera, "gripper" if fixed is None else None)
    return out


def describe(name: str, file: SceneFile | None = None) -> dict[str, Any]:
    """``statics`` stay where they are; ``bodies`` move, and their place comes with the arm's.
    Sizes are whole lengths in metres, turns are quaternions (w, x, y, z), z is up."""
    if file is None:
        return _built_in(name)
    things = [scenebuild.item(part.id) for part in (*file.containers, *file.objects)]
    table = scenebuild.UserTable(file)
    told = _describe(name, scenebuild.build_user_scene_xml(file), things, table.cameras)
    if file.look in scenelook.LOOKS and (file.look != PLAIN or file.light is not None):
        light = scenelook.shown(file.look, file.light)
        told["light"] = json.loads(json.dumps(dataclasses.asdict(light)))  # lists, as it is sent
    return told


@functools.lru_cache(maxsize=8)
def _built_in(name: str) -> dict[str, Any]:
    xml = scene.build_scene_xml(0, scene=scene.validate_scene(name))
    return _describe(name, xml, scene.objects(name), scene.RECORDED_CAMERAS)


def _describe(
    name: str, xml: str, things: Iterable[str], cameras: Mapping[str, str]
) -> dict[str, Any]:
    root = ET.fromstring(xml)
    meshes = {mesh.get("name", ""): mesh for mesh in root.iterfind("asset/mesh")}
    world = root.find("worldbody")
    assert world is not None
    statics, bodies = [], []
    for geom in world.findall("geom"):
        part = {"id": geom.get("name"), "pos": [0.0, 0.0, 0.0], "quat": UPRIGHT}
        drawn = _geom(geom, meshes)
        if geom.get("name") == "table" and (surface := scenelook.surface(root)) is not None:
            drawn |= {"color": scenelook.MATERIALS[surface], "surface": surface}
        statics.append({**part, "geoms": [drawn]})
    for thing in things:
        body = world.find(f"body[@name='{thing}']")
        assert body is not None
        drawn = [_geom(g, meshes) for g in body.findall("geom") if g.get("group") != PHYSICS_ONLY]
        if body.find("freejoint") is not None:
            bodies.append({"id": thing, "geoms": drawn})
        else:
            place = {
                "pos": _numbers(body.get("pos"), [0.0, 0.0, 0.0]),
                "quat": _numbers(body.get("quat"), UPRIGHT),
            }
            statics.append({"id": thing, **place, "geoms": drawn})
    seen = _cameras(world, cameras)
    return {"scene": name, "statics": statics, "bodies": bodies, "cameras": seen}

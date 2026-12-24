"""What a scene looks like, for the 3D view of the panel. Needs no MuJoCo.

The browser draws the table and the objects itself, from this description and the poses that
``/ws/live`` sends. It is read from the same XML that MuJoCo loads, so the two cannot differ.
Recorded pictures never come from the browser: they are drawn by MuJoCo.
"""

from __future__ import annotations

import functools
import xml.etree.ElementTree as ET
from typing import Any

from armlab.sim import scene

PHYSICS_ONLY = "3"  # the geom group of shapes that are only there to be touched
UPRIGHT = [1.0, 0.0, 0.0, 0.0]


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


@functools.lru_cache(maxsize=8)
def describe(name: str) -> dict[str, Any]:
    """``statics`` stay where they are; ``bodies`` move, and their place comes with the arm's.
    Sizes are whole lengths in metres, turns are quaternions (w, x, y, z), z is up."""
    root = ET.fromstring(scene.build_scene_xml(0, scene=scene.validate_scene(name)))
    meshes = {mesh.get("name", ""): mesh for mesh in root.iterfind("asset/mesh")}
    world = root.find("worldbody")
    assert world is not None
    statics, bodies = [], []
    for geom in world.findall("geom"):
        part = {"id": geom.get("name"), "pos": [0.0, 0.0, 0.0], "quat": UPRIGHT}
        statics.append({**part, "geoms": [_geom(geom, meshes)]})
    for thing in scene.objects(name):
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
    return {"scene": name, "statics": statics, "bodies": bodies}

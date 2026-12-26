"""Light and table surfaces of the scenes of the user. Needs no MuJoCo.

A look is a light that is ready to use. A scene can also have a light of its own: ``shown`` says
what comes out of both, for the model and for the 3D view of the panel.

The built-in scenes keep their plain look: datasets and trained models are tied to it. What is
here is part of the ``scene_id`` of a user scene, the pictures of the surfaces included.
"""

from __future__ import annotations

import hashlib
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path

import armlab.web
from armlab.sim.scenefile import LIT as _MIDDLE  # what the light has to reach
from armlab.sim.scenefile import Light

# One picture is a metre wide; tools/build_scene_textures.py makes them. The panel draws the
# same files on its table, and shows the colour until it has them.
TEXTURES = Path(armlab.web.__file__).parent / "static" / "assets" / "table"
MATERIALS = {"oak": "#c8a47a", "white": "#e6e6e4", "felt": "#4f6f64", "steel": "#aab0b8"}
_SHINE = {"oak": (0.12, 0.3), "white": (0.25, 0.5), "felt": (0, 0), "steel": (0.5, 0.6)}
_SHADOW_PIXELS, _SHADOW_HALF_M = 4096, 0.6
_EDGE_SAMPLES = 8  # for each pixel: smooth edges
_KEY_M = (
    1.8  # the light of a look has only a direction; the picture of its shadow is taken from here
)
SOURCE, AROUND = 0.7, 0.33  # what level 1 means, about as in the studio
_HEADLIGHT = 0.06  # moves with the camera
_SPECULAR = 0.25
_LAMP_QUADS = 20  # light is worked out at the corners of a surface: a circle needs many of them
_EDGE = 0.05  # of its brightness is left at the edge of the circle of a lamp
# The arm as the panel draws it (web/src/stage/three/look.ts). The file of the arm has a yellow one.
PRINT = {"rgba": "0.937 0.937 0.925 1", "specular": "0.25", "shininess": "0.35"}
MOTOR = {"rgba": "0.12 0.125 0.145 1", "specular": "0.4", "shininess": "0.6"}
_MOTORS = "sts3215"  # in the names of their materials


@dataclass(frozen=True)
class Look:
    key: tuple[float, float, float]  # where the light with the shadows comes from
    key_color: str
    fill: tuple[float, float, float]  # a weaker one without, from the other side
    fill_color: str
    ambient: str
    sky: tuple[str, str]  # above, below


LOOKS = {
    # Bright and even, with short shadows.
    "studio": Look(
        key=(0.95, 0.5, 1.5),
        key_color="0.60 0.59 0.57",
        fill=(-0.6, -0.9, 1.0),
        fill_color="0.20 0.21 0.23",
        ambient="0.33 0.33 0.34",
        sky=("0.95 0.96 0.97", "0.80 0.82 0.85"),
    ),
    # A lamp on one side, with clear shadows.
    "workshop": Look(
        key=(0.55, -0.95, 1.0),
        key_color="0.74 0.68 0.58",
        fill=(-0.6, 0.8, 0.9),
        fill_color="0.15 0.18 0.23",
        ambient="0.25 0.25 0.27",
        sky=("0.62 0.64 0.67", "0.40 0.42 0.46"),
    ),
    # Low warm light, with long shadows.
    "dusk": Look(
        key=(0.95, -0.55, 0.7),
        key_color="0.86 0.68 0.50",
        fill=(-0.6, 0.8, 0.8),
        fill_color="0.14 0.18 0.28",
        ambient="0.21 0.22 0.27",
        sky=("0.24 0.28 0.38", "0.62 0.50 0.44"),
    ),
}


@dataclass(frozen=True)
class Source:
    pos: tuple[float, float, float]
    to: tuple[float, float, float]
    color: tuple[float, float, float]
    shadow: bool
    width: float | None = None  # of a lamp, in degrees; None: that of a look, the same everywhere


@dataclass(frozen=True)
class Shown:
    sources: tuple[Source, ...]
    ambient: tuple[float, float, float]
    background: tuple[str, str]  # above, below


def _three(text: str) -> tuple[float, float, float]:
    red, green, blue = map(float, text.split())
    return red, green, blue


def _parts(color: str) -> tuple[float, float, float]:
    red, green, blue = (int(color[n : n + 2], 16) / 255 for n in (1, 3, 5))
    return red, green, blue


def _hex(color: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{int(255 * part + 0.5):02x}" for part in color)


def _by(color: tuple[float, float, float], level: float) -> tuple[float, float, float]:
    red, green, blue = (part * level for part in color)
    return red, green, blue


def shown(name: str, light: Light | None) -> Shown:
    """The light of a scene: that of its look, and in its place what ``light`` says."""
    look, light = LOOKS[name], light or Light()
    if light.sources is None:
        sources = [
            Source(look.key, _MIDDLE, _three(look.key_color), True),
            Source(look.fill, _MIDDLE, _three(look.fill_color), False),
        ]
    else:
        sources = [
            Source(one.start, one.to, color, one.shadow, one.width)
            for one in light.sources
            if one.enabled
            for color in [_by(_parts(one.color), SOURCE * one.level)]
        ]
    ambient = _three(look.ambient) if light.around is None else (AROUND * light.around,) * 3
    dim = min(1.0, light.level)  # nothing is brighter than white
    # From the written colour, as the panel does: both round the same number.
    above, below = light.background or (
        _hex(_by(_parts(_hex(_three(part))), dim)) for part in look.sky
    )
    lit = tuple(replace(one, color=_by(one.color, light.level)) for one in sources)
    return Shown(lit, _by(ambient, light.level), (above, below))


def _text(values: tuple[float, ...]) -> str:
    return " ".join(f"{value:g}" for value in values)


def _add_light(
    world: ET.Element, start: tuple[float, float, float], color: str, *, shadow: bool
) -> None:
    ET.SubElement(
        world,
        "light",
        pos=_text(start),
        dir=_text(tuple(round(b - a, 6) for a, b in zip(start, _MIDDLE, strict=True))),
        directional="true",
        diffuse=color,
        specular="0.25 0.25 0.25" if shadow else "0 0 0",
        castshadow="true" if shadow else "false",
    )


def _add_source(world: ET.Element, source: Source, level: float) -> None:
    way = [b - a for a, b in zip(source.pos, source.to, strict=True)]
    far = math.hypot(*way)
    pos, kind = source.pos, {"directional": "true"}
    if source.width is None:
        x, y, z = (b - _KEY_M * part / far for part, b in zip(way, source.to, strict=True))
        pos = (x, y, z)
    else:
        half = source.width / 2
        soft = math.log(_EDGE) / math.log(math.cos(math.radians(half)))
        kind = {"cutoff": f"{half:g}", "exponent": f"{min(128.0, soft):g}"}
    ET.SubElement(
        world,
        "light",
        pos=_text(pos),
        dir=_text(tuple(round(part / far, 6) for part in way)),
        **kind,
        diffuse=_text(source.color),
        # No more than the light itself: one that is off does not shine on anything.
        specular=_text((min(1.0, _SPECULAR * level, max(source.color)),) * 3)
        if source.shadow
        else "0 0 0",
        castshadow="true" if source.shadow else "false",
    )


def _add_own_light(world: ET.Element, name: str, light: Light) -> tuple[Shown, str]:
    found = shown(name, light)
    for source in found.sources:
        _add_source(world, source, light.level)
    return found, _text((_HEADLIGHT * light.level,) * 3)


def add_light_and_sky(root: ET.Element, name: str, light: Light | None = None) -> None:
    look = LOOKS[name]
    asset, world, visual = (root.find(tag) for tag in ("asset", "worldbody", "visual"))
    assert asset is not None and world is not None and visual is not None
    if light is None:  # word for word as it always was: datasets are tied to it
        (above, below), ambient, moving = look.sky, look.ambient, "0.06 0.06 0.06"
        _add_light(world, look.key, look.key_color, shadow=True)
        _add_light(world, look.fill, look.fill_color, shadow=False)
    else:
        found, moving = _add_own_light(world, name, light)
        above, below = (_text(_parts(part)) for part in found.background)
        ambient = _text(found.ambient)
    sky = {"type": "skybox", "builtin": "gradient", "rgb1": above, "rgb2": below}
    ET.SubElement(asset, "texture", **sky, width="256", height="256")
    ET.SubElement(visual, "headlight", ambient=ambient, diffuse=moving, specular="0 0 0")
    # The pixels of the shadow are for the table, not for everything around it.
    quality = {"shadowsize": str(_SHADOW_PIXELS), "offsamples": str(_EDGE_SAMPLES)}
    if any(source.width is not None for source in shown(name, light).sources):
        quality["numquads"] = str(_LAMP_QUADS)
    ET.SubElement(visual, "quality", **quality)
    ET.SubElement(visual, "map", shadowclip=str(_SHADOW_HALF_M))
    ET.SubElement(root, "statistic", extent="1", center="0.2 0 0.1")


def paint_arm(root: ET.Element) -> None:
    for material in root.iterfind("asset/material[@rgba]"):
        for name, value in (MOTOR if _MOTORS in material.get("name", "") else PRINT).items():
            material.set(name, value)


def add_surface(
    root: ET.Element, material: str, folder: str | None = None, *, plain: bool = False
) -> None:
    """Puts ``material`` on the table; ``folder`` instead for a text that is the same everywhere.
    ``plain``: it only shines like the material, and the table keeps its colour."""
    compiler, asset = root.find("compiler"), root.find("asset")
    table = root.find("worldbody/geom[@name='table']")
    assert compiler is not None and asset is not None and table is not None
    specular, shininess = _SHINE[material]
    if plain:
        shine = {"specular": str(specular), "shininess": str(shininess)}
        ET.SubElement(asset, "material", name="table", **shine)
        table.set("material", "table")
        return
    compiler.set("texturedir", folder or str(TEXTURES.resolve()))
    ET.SubElement(asset, "texture", name="table", type="2d", file=f"{material}.png")
    ET.SubElement(
        asset,
        "material",
        name="table",
        texture="table",
        texuniform="true",
        texrepeat="1 1",
        specular=str(specular),
        shininess=str(shininess),
    )
    table.attrib.pop("rgba")
    table.set("material", "table")


def surface(root: ET.Element) -> str | None:
    """The name of what is on the table of a scene; None: a plain colour."""
    texture = root.find("asset/texture[@name='table']")
    return None if texture is None else Path(texture.get("file", "")).stem


def fingerprint(material: str) -> str:
    return hashlib.sha256((TEXTURES / f"{material}.png").read_bytes()).hexdigest()

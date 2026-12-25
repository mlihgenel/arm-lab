"""Light and table surfaces of the scenes of the user. Needs no MuJoCo.

The built-in scenes keep their plain look: datasets and trained models are tied to it. What is
here is part of the ``scene_id`` of a user scene, the pictures of the surfaces included.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import armlab.web

# One picture is a metre wide; tools/build_scene_textures.py makes them. The panel draws the
# same files on its table, and shows the colour until it has them.
TEXTURES = Path(armlab.web.__file__).parent / "static" / "assets" / "table"
MATERIALS = {"oak": "#c8a47a", "white": "#e6e6e4", "felt": "#4f6f64", "steel": "#aab0b8"}
_SHINE = {"oak": (0.12, 0.3), "white": (0.25, 0.5), "felt": (0, 0), "steel": (0.5, 0.6)}
_MIDDLE = (0.22, 0.0, 0.0)  # of what the light has to reach
_SHADOW_PIXELS, _SHADOW_HALF_M = 4096, 0.6
_EDGE_SAMPLES = 8  # for each pixel: smooth edges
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


def add_light_and_sky(root: ET.Element, name: str) -> None:
    look = LOOKS[name]
    asset, world, visual = (root.find(tag) for tag in ("asset", "worldbody", "visual"))
    assert asset is not None and world is not None and visual is not None
    above, below = look.sky
    sky = {"type": "skybox", "builtin": "gradient", "rgb1": above, "rgb2": below}
    ET.SubElement(asset, "texture", **sky, width="256", height="256")
    _add_light(world, look.key, look.key_color, shadow=True)
    _add_light(world, look.fill, look.fill_color, shadow=False)
    dim = {"diffuse": "0.06 0.06 0.06", "specular": "0 0 0"}  # it moves with the camera
    ET.SubElement(visual, "headlight", ambient=look.ambient, **dim)
    # The pixels of the shadow are for the table, not for everything around it.
    ET.SubElement(visual, "quality", shadowsize=str(_SHADOW_PIXELS), offsamples=str(_EDGE_SAMPLES))
    ET.SubElement(visual, "map", shadowclip=str(_SHADOW_HALF_M))
    ET.SubElement(root, "statistic", extent="1", center="0.2 0 0.1")


def paint_arm(root: ET.Element) -> None:
    for material in root.iterfind("asset/material[@rgba]"):
        for name, value in (MOTOR if _MOTORS in material.get("name", "") else PRINT).items():
            material.set(name, value)


def add_surface(root: ET.Element, material: str, folder: str | None = None) -> None:
    """Puts ``material`` on the table; ``folder`` instead for a text that is the same everywhere."""
    compiler, asset = root.find("compiler"), root.find("asset")
    table = root.find("worldbody/geom[@name='table']")
    assert compiler is not None and asset is not None and table is not None
    compiler.set("texturedir", folder or str(TEXTURES.resolve()))
    specular, shininess = _SHINE[material]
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

"""Write web/schema.json: the shapes of the agent's messages (armlab/protocol.py) for the panel,
web/src/api/allowed.gen.json: the commands each state allows (armlab/state.py), and
web/src/api/scene.gen.json: the shapes of a simulated scene (armlab/sim/scenefile.py).
tests/fixtures/scene3d.json has scenes and what the agent says they look like: the editor draws a
scene before it is saved and must say the same.

    uv run python tools/export_schema.py
    cd web && npm run types          # then src/api/types.gen.ts

All files are committed; tests/test_web_schema.py and the CI job `web` check that they are current.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

from armlab import protocol
from armlab.sim import scene, scenebuild, scenecheck, scenefile, scenelook, solids
from armlab.sim.scene3d import describe
from armlab.state import ALLOWED

TARGET = Path(__file__).resolve().parents[1] / "web" / "schema.json"
COMMANDS = TARGET.parent / "src" / "api" / "allowed.gen.json"  # which command each state allows
SHAPES = COMMANDS.with_name("scene.gen.json")
SCENES = TARGET.parents[1] / "tests" / "fixtures" / "scenes"
EXAMPLES = SCENES.parent / "scene3d.json"
SENT_BY_THE_PANEL = (protocol.Command, protocol.LiveWant)
SENT_BY_THE_AGENT = (
    protocol.Ack,
    protocol.ErrorMsg,
    protocol.PendingCommand,
    protocol.StatusSnapshot,
    protocol.PanelStatus,
    protocol.RobotDescription,
)


def _untitled(node: Any) -> Any:
    """Without the title pydantic gives every field: each one would become a type of its own."""
    if isinstance(node, list):
        return [_untitled(item) for item in node]
    if not isinstance(node, dict):
        return node
    return {
        key: {name: _untitled(value) for name, value in inner.items()}
        if key in ("properties", "$defs")
        else _untitled(inner)
        for key, inner in node.items()
        if key != "title"
    }


def schema() -> dict[str, Any]:
    _, taken = models_json_schema([(model, "validation") for model in SENT_BY_THE_PANEL])
    _, given = models_json_schema([(model, "serialization") for model in SENT_BY_THE_AGENT])
    for shape in given["$defs"].values():
        if "properties" in shape:  # the agent writes every field, defaults included
            shape["required"] = list(shape["properties"])
    names = [model.__name__ for model in (*SENT_BY_THE_PANEL, *SENT_BY_THE_AGENT)]
    return {
        "title": "Protocol",
        "type": "object",
        "additionalProperties": False,
        "required": names,
        "properties": {name: {"$ref": f"#/$defs/{name}"} for name in names},
        "$defs": _untitled({**taken["$defs"], **given["$defs"]}),
    }


def allowed() -> dict[str, list[str]]:
    return {state.value: sorted(command.value for command in ok) for state, ok in ALLOWED.items()}


def _rounded(node: Any) -> Any:
    """The last digit of a sine depends on the computer."""
    if isinstance(node, dict):
        return {key: _rounded(value) for key, value in node.items()}
    if isinstance(node, list | tuple):
        return [_rounded(value) for value in node]
    return round(node, 12) if isinstance(node, float) else node


def shapes() -> dict[str, Any]:
    vertices, faces = scene.PENCIL_MESH_VERTEX.split(), scene.PENCIL_MESH_FACE.split()
    told = {
        "objects": {name: dataclasses.asdict(shape) for name, shape in scenefile.OBJECTS.items()},
        "containers": {
            name: dataclasses.asdict(shape) for name, shape in scenefile.CONTAINERS.items()
        },
        "materials": scenelook.MATERIALS,
        "looks": list(scenelook.LOOKS),
        "lights": {
            name: dataclasses.asdict(scenelook.shown(name, None)) for name in scenelook.LOOKS
        },
        "light": {
            "most": scenefile.MAX_LIGHTS,
            "to": scenefile.LIT,
            "width": scenefile.LAMP_WIDTH,
            "colors": scenefile.LIGHT_COLORS,
            "source": scenelook.SOURCE,
            "around": scenelook.AROUND,
        },
        "hulls": {
            name: {"vertices": points, "faces": faces}
            for name, (points, faces) in solids.HULLS.items()
        },
        "ring": solids.RING_SIDES,
        "custom": {"smallest": scenefile.CUSTOM_SMALLEST, "largest": scenefile.CUSTOM_LARGEST},
        "parts": scenefile.MAX_PARTS,
        "wall": scenebuild.WALL,
        "bottom": scenebuild.BOTTOM,
        "sides": scenebuild.CUP_SIDES,
        "table": {"middle": scene.TABLE_POS, "thick": 2 * scene.TABLE_HALF[2]},
        "arm": {"x": scene.PAN_X, "room": scene.ARM_BASE_CLEARANCE},
        "reach": scenecheck.ABOUT_REACH_M,
        "pencil": {"vertices": list(map(float, vertices)), "faces": list(map(int, faces))},
    }
    return _rounded(told)


def examples() -> list[dict[str, Any]]:
    files = [scenefile.parse(p.read_text(encoding="utf-8")) for p in sorted(SCENES.glob("*.yaml"))]
    return _rounded(
        [{"scene": scenefile.content(f), "described": describe("draft", f)} for f in files]
    )


if __name__ == "__main__":
    written = ((TARGET, schema(), 2), (COMMANDS, allowed(), 2), (SHAPES, shapes(), None))
    for path, content, indent in (*written, (EXAMPLES, examples(), None)):
        text = json.dumps(content, indent=indent, ensure_ascii=False) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path}")

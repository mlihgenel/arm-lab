"""Write web/schema.json: the shapes of the agent's messages (armlab/protocol.py) for the panel,
and web/src/api/allowed.gen.json: the commands each state allows (armlab/state.py).

    uv run python tools/export_schema.py
    cd web && npm run types          # then src/api/types.gen.ts

Both files are committed; tests/test_web_schema.py and the CI job `web` check that they are current.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

from armlab import protocol
from armlab.state import ALLOWED

TARGET = Path(__file__).resolve().parents[1] / "web" / "schema.json"
COMMANDS = TARGET.parent / "src" / "api" / "allowed.gen.json"  # which command each state allows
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


if __name__ == "__main__":
    for path, content in ((TARGET, schema()), (COMMANDS, allowed())):
        text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path}")

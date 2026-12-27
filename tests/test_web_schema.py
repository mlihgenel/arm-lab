"""The new panel's types come from armlab/protocol.py through web/schema.json."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tool():
    path = ROOT / "tools" / "export_schema.py"
    spec = importlib.util.spec_from_file_location("export_schema", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_schema_file_matches_the_protocol():
    written = json.loads((ROOT / "web" / "schema.json").read_text(encoding="utf-8"))
    assert written == _tool().schema(), "run: uv run python tools/export_schema.py"


def test_the_schema_has_the_messages_the_panel_reads():
    schema = _tool().schema()
    assert {"Command", "Ack", "ErrorMsg", "PendingCommand", "StatusSnapshot", "LiveWant"} <= set(
        schema["properties"]
    )
    status = schema["$defs"]["StatusSnapshot"]
    assert {"state", "cameras", "job", "generation"} <= set(status["required"])


def test_the_panel_knows_which_commands_each_state_allows():
    from armlab.state import ALLOWED

    written = json.loads((ROOT / "web" / "src" / "api" / "allowed.gen.json").read_text("utf-8"))
    assert written == {state.value: sorted(c.value for c in ok) for state, ok in ALLOWED.items()}


def test_the_editor_knows_the_shapes_and_describes_scenes_as_the_agent_does():
    shapes = json.loads((ROOT / "web" / "src" / "api" / "scene.gen.json").read_text("utf-8"))
    assert shapes == json.loads(json.dumps(_tool().shapes())), (
        "run: uv run python tools/export_schema.py"
    )
    examples = json.loads((ROOT / "tests" / "fixtures" / "scene3d.json").read_text("utf-8"))
    assert examples == _tool().examples(), "run: uv run python tools/export_schema.py"
    drawn = {part["shape"] for one in examples for part in _parts(one["scene"])}
    assert drawn == {*shapes["objects"], "custom", *shapes["containers"]}


def _parts(scene):
    return [*scene["objects"], *scene["containers"]]

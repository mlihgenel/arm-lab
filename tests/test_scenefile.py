"""The file of a simulated scene: what may stand in it and how a mistake is told."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from armlab.sim import scene, scenefile
from armlab.sim.scenefile import SceneError, parse, revision

FILES = sorted((Path(__file__).parent / "fixtures/scenes").glob("*.yaml"))
EXAMPLE = (Path(__file__).parent / "fixtures/scenes/tidy-desk.yaml").read_text(encoding="utf-8")


def changed(path: str, value) -> str:
    """The example with one value changed; ``...`` takes it out."""
    data = yaml.safe_load(EXAMPLE)
    *parents, last = [int(p) if p.isdigit() else p for p in path.split("/")]
    place = data
    for key in parents:
        place = place[key]
    if value is ...:
        del place[last]
    else:
        place[last] = json.loads(json.dumps(value))  # YAML would link what is there twice
    return yaml.safe_dump(data)


def problems(text: str) -> dict[str, str]:
    with pytest.raises(SceneError) as found:
        parse(text)
    assert all(where in str(found.value) for where, _ in found.value.problems[:3])
    return dict(found.value.problems)


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.stem)
def test_a_scene_is_the_same_after_it_was_written(file):
    read = parse(file.read_text(encoding="utf-8"))
    again = parse(scenefile.dump(read))
    assert again == read and revision(again) == revision(read)


def test_the_example_of_the_documentation_works():
    text = (Path(__file__).parents[1] / "docs/configuration.md").read_text(encoding="utf-8")
    part = text.split("### Scenes of your own")[1].split("```yaml\n")[1].split("```")[0]
    assert parse(part) == parse(EXAMPLE)


def test_the_parts_and_the_light_of_the_documentation_work():
    text = (Path(__file__).parents[1] / "docs/configuration.md").read_text(encoding="utf-8")
    after = text.split("### Scenes of your own")[1].split("```yaml\n")
    key, light = (yaml.safe_load(part.split("```")[0]) for part in after[2:4])
    read = yaml.safe_load(EXAMPLE)
    made = scenefile.validate({**read, "objects": [*read["objects"], *key], **light})
    assert len(made.objects[-1].parts) == 3 and len(made.light.sources) == 2


def test_what_is_left_out_gets_the_default_of_its_shape():
    small = parse((FILES[0].parent / "smallest.yaml").read_text(encoding="utf-8"))
    pencil, cup = small.objects[0], small.containers[0]
    assert pencil.size == scenefile.OBJECTS["pencil"].size and pencil.mass > 0
    assert cup.inner == scenefile.CONTAINERS["cup"].inner and cup.color.startswith("#")
    assert small.look == "studio" and small.cameras.scene.view == "behind"


@pytest.mark.parametrize(
    "path, value, where",
    [
        ("version", 2, "version"),
        ("version", ..., "version"),
        ("title", "", "title"),
        ("title", "a\x07b", "title"),
        ("title", "x" * 81, "title"),
        ("title", True, "title"),
        ("look", "classic", "look"),  # that of the built-in scenes
        ("look", "neon", "look"),
        ("table/size", [0.9], "table.size.1"),
        ("table/size/0", 9, "table.size.0"),
        ("table/material", "gold", "table.material"),
        ("objects", [], "objects"),
        ("containers", [], "containers"),
        ("objects/0/id", "Block", "objects.0.id"),
        ("objects/0/id", "a\n", "objects.0.id"),
        ("objects/0/id", "a" * 41, "objects.0.id"),
        ("objects/0/shape", "teapot", "objects.0.shape"),
        ("objects/0/size/2", 0.0001, "objects.0.size.2"),
        ("objects/0/size/2", "0.03", "objects.0.size.2"),
        ("objects/0/size/2", True, "objects.0.size.2"),
        ("objects/1/size", [0.07, 0.05, 0.09], "objects.1.size"),  # not round
        ("objects/0/mass", 0, "objects.0.mass"),
        ("objects/0/mass", True, "objects.0.mass"),
        ("look", "\ud800", "look"),
        ("objects/0/color", None, "objects.0.color"),  # color: #ff5f12 without quotes
        ("objects/0/color", "red", "objects.0.color"),
        ("objects/0/start/x", [0.3, 0.1], "objects.0.start.x"),
        ("objects/0/start/x", [0.1, 0.2, 0.3], "objects.0.start.x"),
        ("objects/0/start/y", 7, "objects.0.start.y"),
        ("objects/0/start/turn", [-180, 270], "objects.0.start.turn"),
        ("objects/0/friction", 1, "objects.0.friction"),  # physics is not for the file
        ("containers/0/inner/0", 0.001, "containers.0.inner.0"),
        ("containers/0/height", 5, "containers.0.height"),
        ("containers/0/at", 3, "containers.0.at"),
        ("task/put", "mouse", "task.put"),
        ("task/put", "tray", "task.put"),
        ("task/in", "block", "task.in"),
        ("task/text", " \n ", "task.text"),
        ("cameras/gripper", {"turn": 90}, "cameras.gripper"),  # belongs to the device
        ("cameras/scene/from", "below", "cameras.scene.from"),
        ("cameras/scene/fov", 45, "cameras.scene"),  # both a name and an own place
        ("cameras/scene", {"pos": [0.5, 0, 0.5]}, "cameras.scene"),
        (
            "cameras/scene",
            {"pos": [0.5, 0, 0.5], "target": [0.5, 0, 0.5], "fov": 45},
            "cameras.scene.target",
        ),
        ("lights", 3, "lights"),
    ],
)
def test_every_field_problem_names_the_field(path, value, where):
    found = problems(changed(path, value))
    assert list(found) == [where], found
    why = found[where]
    assert why and "Value error" not in why and "pattern" not in why
    assert "nput" not in why  # words of pydantic
    assert "classic" not in why


def test_all_problems_are_told_at_once():
    data = yaml.safe_load(EXAMPLE)
    data["look"], data["objects"][0]["mass"] = "neon", -1
    assert set(problems(yaml.safe_dump(data))) == {"look", "objects.0.mass"}


@pytest.mark.parametrize(
    "number", [".inf", "-.inf", ".nan", "1.0e+300", "9" * 400, "9" * 5000, "-" + "9" * 400]
)
@pytest.mark.parametrize("line", ["mass: 0.02", "fov: 50", "turn: 45"])
def test_huge_and_infinite_numbers_are_refused(number, line):
    text = EXAMPLE if line in EXAMPLE else FILES[0].with_name("own-camera.yaml").read_text("utf-8")
    assert line in text
    problems(text.replace(line, f"{line.split(':')[0]}: {number}"))


def test_duplicate_ids_are_refused():
    assert "block" in problems(changed("objects/1/id", "block"))["objects.1.id"]
    assert "block" in problems(changed("containers/0/id", "block"))["containers.0.id"]


def test_links_within_a_file_are_refused():
    text = EXAMPLE.replace("scene: {from: behind}", "scene: &g {from: behind}")
    parse(text)
    [why] = problems(text.replace("look: studio", "look: *g")).values()
    assert "links" in why and "line" in why


def test_a_key_that_stands_twice_is_refused():
    [why] = problems(EXAMPLE.replace("look: studio", "look: studio\nlook: dusk")).values()
    assert "look" in why and "twice" in why


@pytest.mark.parametrize(
    "text",
    [
        "",
        "just text",
        "- a\n- list",
        "title: [",
        "1: 2",
        "[" * 30_000,
        "title: 2026-99-99",
        "!!python/object/apply:os.system ['true']",
        "a: &a [1, 2]\nb: *a",
        "a: &a\n  b: *a",
        "title: a\x00b",
        "# " + "x" * scenefile.MAX_BYTES,
        "# " + "ğ" * (scenefile.MAX_BYTES // 2),
    ],
    ids=range(13),
)
def test_a_file_that_is_no_scene_gives_a_reason(text):
    with pytest.raises(SceneError) as found:
        parse(text)
    assert 0 < len(str(found.value)) < 600


def test_the_revision_ignores_comments_and_order():
    def turned(value):
        if isinstance(value, dict):
            return {key: turned(value[key]) for key in reversed(value)}
        return [turned(item) for item in value] if isinstance(value, list) else value

    data = yaml.safe_load(EXAMPLE)
    first = revision(parse(EXAMPLE))
    assert len(first) == 12 and int(first, 16) >= 0
    assert revision(parse(yaml.safe_dump(turned(data), sort_keys=False))) == first
    assert revision(parse(EXAMPLE.replace("#ff5f12", "#FF5F12"))) == first
    assert revision(parse(EXAMPLE.replace("turn: 0", "turn: -0.0"))) == first
    less = copy.deepcopy(data)
    del less["look"], less["cameras"]  # what the defaults say
    assert revision(parse(yaml.safe_dump(less))) == first


@pytest.mark.parametrize(
    "path, value",
    [("title", "Desk"), ("objects/0/mass", 0.021), ("objects/0/start/turn", [-180, 179])],
)
def test_the_revision_follows_every_value(path, value):
    assert revision(parse(changed(path, value))) != revision(parse(EXAMPLE))


def test_the_revision_of_a_known_file_stays_the_same():
    """Datasets and open editors hold it: a change here makes every saved scene look edited."""
    assert revision(parse(EXAMPLE)) == "e917bb4a2e39"


# ---------------------------------------------------------------- built from parts

HAMMER = {
    "id": "hammer",
    "shape": "custom",
    "parts": [
        {"shape": "box", "size": [0.10, 0.015, 0.015], "at": [0, 0, 0.01], "color": "#A5713F"},
        {
            "shape": "cylinder",
            "size": [0.02, 0.02, 0.05],
            "at": [0.055, 0, 0.01],
            "turn": [90, 0, 0],
        },
    ],
    "start": {"x": 0.2, "y": -0.1},
}


def with_hammer(**values) -> str:
    data = yaml.safe_load(EXAMPLE)
    hammer = {key: value for key, value in {**HAMMER, **values}.items() if value is not ...}
    data["objects"].append(json.loads(json.dumps(hammer)))
    return yaml.safe_dump(data)


def test_an_object_can_be_put_together_from_parts():
    file = parse(with_hammer())
    hammer = file.objects[-1]
    assert hammer.size is None and hammer.mass > 0
    assert hammer.extent == pytest.approx((0.115, 0.05, 0.02))
    pieces = hammer.solids()
    assert [color for _, color in pieces] == ["#a5713f", hammer.color]
    # Wherever the parts were measured from, the middle of the whole is the middle of the object.
    assert pieces[0][0].pos == pytest.approx((-0.0075, 0, 0))
    assert pieces[1][0].pos == pytest.approx((0.0475, 0, 0))
    written = scenefile.content(file)["objects"][-1]
    assert "size" not in written and parse(scenefile.dump(file)) == file


@pytest.mark.parametrize(
    "values, where, why",
    [
        ({"size": [0.1, 0.1, 0.1]}, "size", "its parts"),
        ({"parts": ...}, "parts", "is missing"),
        ({"parts": []}, "parts", "needs at least one"),
        ({"shape": "box"}, "parts", "custom"),
        ({"parts": [{"shape": "box"}]}, "parts.0.size", "is missing"),
        ({"parts": [{"shape": "star", "size": [0.1] * 3}]}, "parts.0.shape", "must be"),
        ({"parts": [{"shape": "box", "size": [0.1, 0.1, 0]}]}, "parts.0.size.2", "0.001 to 0.3"),
        ({"parts": [{"shape": "cone", "size": [0.1, 0.2, 0.1]}]}, "parts.0.size", "first two"),
        ({"parts": [{"shape": "box", "size": [0.1] * 3, "wall": 0.01}]}, "parts.0.wall", "ring"),
        (
            {"parts": [{"shape": "ring", "size": [0.02, 0.02, 0.01], "wall": 0.012}]},
            "parts.0.wall",
            "half",
        ),
        ({"parts": [{"shape": "ring", "size": [0.02, 0.02, 0.01]}] * 3}, "parts", "at most 32"),
        (
            {
                "parts": [
                    {"shape": "box", "size": [0.2, 0.01, 0.01], "at": [x, 0, 0]} for x in (0, 0.2)
                ]
            },
            "parts",
            "0.4",
        ),
        ({"parts": [{"shape": "box", "size": [0.1, 0.1, 0.001]}]}, "parts", "0.003"),
    ],
)
def test_wrong_parts_are_named(values, where, why):
    found = problems(with_hammer(**values))
    assert why in found[f"objects.2.{where}"], found


def test_a_scene_has_a_limit_of_parts():
    data = yaml.safe_load(with_hammer())
    box = {"shape": "box", "size": [0.02, 0.02, 0.02]}
    many = [{**HAMMER, "id": f"o{n}", "parts": [box] * 32} for n in range(5)]
    data["objects"] += json.loads(json.dumps(many))
    assert "160" in problems(yaml.safe_dump(data))["objects"]


@pytest.mark.parametrize("shape", ["cone", "wedge", "triangle"])
def test_a_shape_can_be_an_object_of_its_own(shape):
    thing = {"id": "thing", "shape": shape, "start": {"x": 0.3, "y": 0.1}}
    made = parse(changed("objects/1", thing)).objects[1]
    assert made.size == scenefile.OBJECTS[shape].size == made.extent
    assert (
        "first two"
        in problems(changed("objects/1", {**thing, "shape": "cone", "size": [0.03, 0.04, 0.04]}))[
            "objects.1.size"
        ]
    )


def test_an_object_can_stay_in_its_place():
    assert parse(changed("objects/1/fixed", True)).objects[1].fixed
    assert parse(changed("objects/1/fixed", False)) == parse(EXAMPLE)
    assert "true or false" in problems(changed("objects/1/fixed", "yes please"))["objects.1.fixed"]
    data = yaml.safe_load(changed("objects/1/fixed", True))
    data["objects"][1]["start"]["x"] = [0.2, 0.3]
    assert "one place" in problems(yaml.safe_dump(data))["objects.1.start"]
    assert (
        "cannot be moved"
        in problems(
            changed(
                "objects/0",
                {
                    **yaml.safe_load(EXAMPLE)["objects"][0],
                    "fixed": True,
                    "start": {"x": 0.2, "y": 0},
                },
            )
        )["task.put"]
    )


# ---------------------------------------------------------------- the table and the light


def test_the_table_can_have_a_colour():
    assert parse(changed("table/color", "#203040")).table.color == "#203040"
    assert "color" in problems(changed("table/color", "navy"))["table.color"]


def test_a_light_has_defaults_that_suit_its_kind():
    light = {
        "sources": [{"kind": "daylight", "from": [1, 1, 1]}, {"kind": "lamp", "from": [0, 1, 1]}]
    }
    sun, lamp = parse(changed("light", light)).light.sources
    assert sun.level == lamp.level == 1 and sun.shadow and sun.width is None
    assert lamp.width == 60 and lamp.color != sun.color and lamp.to == (0.22, 0, 0)
    file = parse(changed("light", light))
    assert parse(scenefile.dump(file)) == file


@pytest.mark.parametrize(
    "light, where, why",
    [
        ({"level": 3}, "level", "0.1 to 2"),
        ({"around": -1}, "around", "0 to 2"),
        ({"sky": ["#ffffff"]}, "sky.1", "is missing"),
        ({"sources": [{"kind": "lamp"}]}, "sources.0.from", "is missing"),
        ({"sources": [{"kind": "laser", "from": [1, 1, 1]}]}, "sources.0.kind", "must be"),
        ({"sources": [{"kind": "lamp", "from": [1, 1, -1]}]}, "sources.0.from.2", "0.05 to 3"),
        (
            {"sources": [{"kind": "daylight", "from": [1, 1, 1], "width": 30}]},
            "sources.0.width",
            "lamp",
        ),
        (
            {"sources": [{"kind": "lamp", "from": [0.2, 0, 0.05], "to": [0.2, 0, 0.04]}]},
            "sources.0.to",
            "0.05 away",
        ),
        ({"sources": [{"kind": "lamp", "from": [1, 1, 1]}] * 5}, "sources", "too many"),
    ],
)
def test_wrong_light_is_named(light, where, why):
    found = problems(changed("light", light))
    assert why in found[f"light.{where}"], found


@pytest.mark.parametrize("name", ["tidy-desk", "2", "a" * 40, "com", "con-1", "nul-desk"])
def test_usual_names_are_fine(name):
    assert scenefile.check_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["cube", "pencil", "con", "nul", "aux", "prn", "com1", "lpt9", "CON", "Desk", "", "-a", "a b"]
    + ["a.b", "../a", "a/b", "a\\b", "a\n", "ğ", "a" * 41, ".trash", None, 3],
)
def test_reserved_and_windows_names_are_refused(name):
    with pytest.raises(SceneError):
        scenefile.check_name(name)


def test_the_file_knows_the_views_of_the_simulation():
    for view in scene.OVERVIEW_ANGLES:
        parse(changed("cameras/scene/from", view))
    width = 2 * scene.PENCIL_MAX_RADIUS
    assert scenefile.OBJECTS["pencil"].size == (scene.PENCIL_LENGTH, width, width)
    assert scenefile.BUILT_IN == scene.SCENES

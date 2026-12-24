"""The file of a simulated scene that a user made (docs: a table, objects, a task and cameras).

The file is not trusted: a person edits it by hand and it may come from somebody else. ``parse``
either gives a scene whose every value is within its limits, or a ``SceneError`` that names the
fields. MuJoCo is not needed here.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError

MAX_BYTES = 64 * 1024
VERSION = 1
BUILT_IN = ("cube", "pencil")
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
WINDOWS_DEVICE = re.compile(r"con|prn|aux|nul|(com|lpt)[0-9]")  # no file can have these names
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class ObjectShape:
    """Lengths in metres along x, y and z: the default and the limits of each."""

    size: tuple[float, float, float]
    smallest: float
    largest: float
    mass: float
    color: str
    round: int = 0  # how many of the first lengths are the same: it is round there
    fixed: bool = False


@dataclass(frozen=True)
class ContainerShape:
    inner: tuple[float, float]
    height: float
    lowest: float
    highest: float
    color: str
    round: bool = False


OBJECTS = {
    "box": ObjectShape((0.03, 0.03, 0.03), 0.01, 0.30, 0.02, "#e64033"),
    "cylinder": ObjectShape((0.03, 0.03, 0.05), 0.01, 0.30, 0.03, "#3f9f8c", round=2),
    "sphere": ObjectShape((0.04, 0.04, 0.04), 0.01, 0.15, 0.02, "#f0b429", round=3),
    # Its form and the friction that lets the gripper hold it were tuned for this size.
    "pencil": ObjectShape((0.14, 0.016, 0.016), 0.01, 0.15, 0.015, "#141417", fixed=True),
}
CONTAINERS = {
    "bin": ContainerShape((0.10, 0.10), 0.045, 0.02, 0.20, "#3373cc"),
    "tray": ContainerShape((0.16, 0.12), 0.02, 0.01, 0.04, "#7889a3"),
    "cup": ContainerShape((0.08, 0.08), 0.10, 0.04, 0.20, "#d9d4c7", round=True),
}


class SceneError(ValueError):
    """What is wrong with a scene: ``problems`` holds (field, reason), the field is "" for all."""

    def __init__(self, problems: list[tuple[str, str]]) -> None:
        self.problems = [(where[:80], why[:200]) for where, why in problems]
        told = [f"{where}: {why}" if where else why for where, why in self.problems[:3]]
        more = len(self.problems) - len(told)
        super().__init__("; ".join(told) + (f"; and {more} more" if more else ""))


def _wrong(why: str, field: str = "") -> PydanticCustomError:
    """A problem of ``field`` below the place where it is raised."""
    return PydanticCustomError("scene", "{why}", {"why": why, "field": field})


# ---------------------------------------------------------------- values


def _within(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise _wrong(f"must be a number from {low:g} to {high:g}")
    return float(value) + 0.0  # -0.0 is 0.0


def _number(low: float, high: float) -> Any:
    return Annotated[float, BeforeValidator(lambda value: _within(value, low, high))]


def _span(low: float, high: float) -> Any:
    """One number, or [from, to]: a new place is drawn from there for every episode."""

    def check(value: Any) -> float | tuple[float, float]:
        if not isinstance(value, list | tuple):
            return _within(value, low, high)
        if len(value) != 2:
            raise _wrong("must be one number or [from, to]")
        first, last = (_within(item, low, high) for item in value)
        if first > last:
            raise _wrong("must be [from, to] with the smaller number first")
        return first, last

    return Annotated[float | tuple[float, float], BeforeValidator(check)]


def _text(longest: int) -> Any:
    def check(value: Any) -> str:
        text = " ".join(value.split()) if isinstance(value, str) else ""
        if not 1 <= len(text) <= longest:
            raise _wrong(f"must be text of 1 to {longest} characters")
        if any(unicodedata.category(char) in ("Cc", "Cs") for char in text):
            raise _wrong("has a character that cannot be shown")
        return text

    return Annotated[str, BeforeValidator(check)]


def _id(value: Any) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise _wrong("must be 1 to 40 of a-z, 0-9 and -, and not begin with -")
    return value


def _color(value: Any) -> str:
    if not isinstance(value, str) or not COLOR.fullmatch(value):
        raise _wrong('must be a color like "#ff5f12", in quotes')
    return value.lower()


Id = Annotated[str, BeforeValidator(_id)]
Color = Annotated[str, BeforeValidator(_color)]
Position = _number(-1, 1)
Length = _number(0.005, 0.5)


# ---------------------------------------------------------------- the parts of a scene


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def _with_defaults(data: Any, shapes: dict[str, Any], names: tuple[str, ...]) -> Any:
    if not isinstance(data, dict):
        return data
    shape = data.get("shape")
    known = shapes.get(shape) if isinstance(shape, str) else None
    known = known or next(iter(shapes.values()))
    return {**{name: getattr(known, name) for name in names}, **data}


class Table(_Part):
    size: tuple[_number(0.4, 2), _number(0.4, 2)] = (0.9, 0.9)
    material: Literal["oak", "white", "felt", "steel"] = "oak"


class Start(_Part):
    """Where the middle of an object lies when an episode begins; ``turn`` is in degrees."""

    x: _span(-1, 1)
    y: _span(-1, 1)
    turn: _span(-180, 180) = 0.0


class Object(_Part):
    id: Id
    shape: Literal["box", "cylinder", "sphere", "pencil"]
    size: tuple[Length, Length, Length]
    mass: _number(0.001, 1)
    color: Color
    start: Start

    @model_validator(mode="before")
    @classmethod
    def _defaults(cls, data: Any) -> Any:
        return _with_defaults(data, OBJECTS, ("size", "mass", "color"))

    @model_validator(mode="after")
    def _fits_its_shape(self) -> Object:
        shape = OBJECTS[self.shape]
        if shape.fixed and self.size != shape.size:
            raise _wrong(f"a {self.shape} always has the size {list(shape.size)}", "size")
        for axis, length in enumerate(self.size):
            if not shape.smallest <= length <= shape.largest:
                limits = f"{shape.smallest:g} to {shape.largest:g}"
                raise _wrong(f"must be a number from {limits} for a {self.shape}", f"size.{axis}")
        if shape.round and len(set(self.size[: shape.round])) > 1:
            count = {2: "first two", 3: "three"}[shape.round]
            raise _wrong(f"the {count} lengths of a {self.shape} must be the same", "size")
        return self


class Container(_Part):
    id: Id
    shape: Literal["bin", "tray", "cup"]
    inner: tuple[_number(0.02, 0.4), _number(0.02, 0.4)]
    height: _number(0.01, 0.2)
    at: tuple[Position, Position]
    turn: _number(-180, 180) = 0.0
    color: Color

    @model_validator(mode="before")
    @classmethod
    def _defaults(cls, data: Any) -> Any:
        return _with_defaults(data, CONTAINERS, ("inner", "height", "color"))

    @model_validator(mode="after")
    def _fits_its_shape(self) -> Container:
        shape = CONTAINERS[self.shape]
        if not shape.lowest <= self.height <= shape.highest:
            limits = f"{shape.lowest:g} to {shape.highest:g}"
            raise _wrong(f"must be a number from {limits} for a {self.shape}", "height")
        if shape.round and self.inner[0] != self.inner[1]:
            raise _wrong(f"both lengths of a {self.shape} must be the same", "inner")
        return self


class Task(_Part):
    put: Id
    into: Id = Field(alias="in")
    text: _text(200)


class GripperCamera(_Part):
    turn: Literal[0, 90, 180, 270] = 0


class SceneCamera(_Part):
    """What the second camera sees: a named view, or a place and what it looks at."""

    view: Literal["behind", "side", "top"] | None = Field(default=None, alias="from")
    pos: tuple[Position, Position, _number(0.02, 2)] | None = None
    target: tuple[Position, Position, _number(-0.1, 1)] | None = None
    fov: _number(10, 100) | None = None

    @model_validator(mode="after")
    def _one_of_both(self) -> SceneCamera:
        if self.pos is None and self.target is None and self.fov is None:
            self.view = self.view or "behind"
            return self
        if self.view or self.pos is None or self.target is None:
            raise _wrong("must have either from, or pos and target (and fov)")
        if sum((a - b) ** 2 for a, b in zip(self.pos, self.target, strict=True)) < 0.05**2:
            raise _wrong("must be at least 0.05 away from pos", "target")
        self.fov = self.fov or 45.0
        return self


class Cameras(_Part):
    gripper: GripperCamera = Field(default_factory=GripperCamera)
    scene: SceneCamera = Field(default_factory=lambda: SceneCamera.model_validate({}))


class SceneFile(_Part):
    version: Literal[1]
    title: _text(80)
    # "classic" is how the built-in scenes look; ``validate`` refuses it in a file.
    look: Literal["studio", "workshop", "dusk", "classic"] = "studio"
    table: Table = Field(default_factory=Table)
    objects: list[Object] = Field(min_length=1)
    containers: list[Container] = Field(min_length=1)
    task: Task
    cameras: Cameras = Field(default_factory=Cameras)

    @model_validator(mode="after")
    def _names_agree(self) -> SceneFile:
        seen: set[str] = set()
        for kind, parts in (("objects", self.objects), ("containers", self.containers)):
            for n, part in enumerate(parts):
                if part.id in seen:
                    raise _wrong(f'"{part.id}" is already the id of something', f"{kind}.{n}.id")
                seen.add(part.id)
        if self.task.put not in {part.id for part in self.objects}:
            raise _wrong(f'no object has the id "{self.task.put}"', "task.put")
        if self.task.into not in {part.id for part in self.containers}:
            raise _wrong(f'no container has the id "{self.task.into}"', "task.in")
        return self


# ---------------------------------------------------------------- reading and writing

LOOKS = "must be 'studio', 'workshop' or 'dusk'"
_REASONS = {
    "string_unicode": "has a character that cannot be shown",
    "int_parsing_size": "is too large",
    "missing": "is missing",
    "extra_forbidden": "is not known",
    "invalid_key": "is not known",
    "tuple_type": "must be a list",
    "list_type": "must be a list",
    "model_type": "must be a group of fields",
    "too_short": "needs at least one",
    "too_long": "has too many values",
}


def _problem(error: Any) -> tuple[str, str]:
    context = error.get("ctx") or {}
    where = ".".join([*map(str, error["loc"]), *filter(None, [context.get("field")])])
    if where == "look":
        return where, LOOKS
    if error["type"] == "literal_error":
        return where, f"must be {context['expected']}"
    return where, _REASONS.get(error["type"], error["msg"])


def validate(data: Any) -> SceneFile:
    """A scene of a user from ``data`` (a file or a request)."""
    version = data.get("version") if isinstance(data, dict) else None
    if isinstance(version, int) and version > VERSION:
        raise SceneError([("version", "this scene was made with a newer arm-lab")])
    try:
        scene = SceneFile.model_validate(data)
    except ValidationError as exc:
        raise SceneError([_problem(e) for e in exc.errors(include_url=False)]) from None
    if scene.look == "classic":
        raise SceneError([("look", LOOKS)])
    return scene


class _Loader(yaml.SafeLoader):
    """Without links, which can make a small file huge, and with a word about repeated keys."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            mark = self.peek_event().start_mark
            raise yaml.MarkedYAMLError(problem="links (*) are not supported", problem_mark=mark)
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> Any:
        seen: set[str] = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    why = f'"{key.value[:40]}" stands twice'
                    raise yaml.MarkedYAMLError(problem=why, problem_mark=key.start_mark)
                seen.add(key.value)
        return super().construct_mapping(node, deep)


def parse(text: str) -> SceneFile:
    """The scene in ``text`` (YAML); ``SceneError`` says which fields are wrong and why."""
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise SceneError([("", f"a scene file can have at most {MAX_BYTES // 1024} KB")])
    try:
        data = yaml.load(text, _Loader)  # noqa: S506 - a SafeLoader
    except yaml.MarkedYAMLError as exc:
        line = f"line {exc.problem_mark.line + 1}: " if exc.problem_mark else ""
        raise SceneError([("", f"{line}{exc.problem}")]) from None
    except (yaml.YAMLError, ValueError, RecursionError):  # a date like 2026-99-99, 9000 brackets
        raise SceneError([("", "this is not a readable YAML file")]) from None
    return validate(data)


def content(scene: SceneFile) -> dict[str, Any]:
    """Every value of ``scene``, with the names and in the order of the file."""
    return scene.model_dump(mode="json", by_alias=True, exclude_none=True)


def dump(scene: SceneFile) -> str:
    return yaml.safe_dump(
        content(scene), sort_keys=False, allow_unicode=True, default_flow_style=None
    )


def revision(scene: SceneFile) -> str:
    """Tells two versions of a scene apart. Comments and the order of the fields do not count."""
    text = json.dumps(content(scene), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def check_name(name: Any) -> str:
    """The name of a user's scene, which is also the name of its file on every system."""
    if not isinstance(name, str) or not ID.fullmatch(name):
        raise SceneError([("name", "must be 1 to 40 of a-z, 0-9 and -, and not begin with -")])
    if name in BUILT_IN:
        raise SceneError([("name", f'"{name}" is a built-in scene')])
    if WINDOWS_DEVICE.fullmatch(name):
        raise SceneError([("name", f'Windows cannot have a file called "{name}"')])
    return name

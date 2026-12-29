"""Tools that build a simulated scene: read what is possible, check a draft, save it.

A draft is only data (``scenefile``), so the worst that a wrong one can do is not to work. Nothing
is deleted, and a scene that is there is only replaced by whoever read its newest version."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from armlab import oscompat
from armlab.assistant.registry import (
    Answer,
    Card,
    Changed,
    NoArgs,
    Tool,
    ToolError,
    caller,
    is_agreed,
)
from armlab.jobs import _file_lock
from armlab.jobs.manager import Refused
from armlab.sim import gripperview, scene, scenefile, settings, solids
from armlab.sim.scenefile import SceneError, SceneFile
from armlab.sim.scenestore import SceneConflict, SceneNotFound, SceneRow, SceneStore

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime

log = logging.getLogger(__name__)

LINK = "/#/scenes"
MADE = ".made-by.json"
EXAMPLE = {
    "version": 1,
    "title": "Red cube to the tray",
    "look": "studio",
    "table": {"size": [0.9, 0.9], "material": "oak"},
    "objects": [
        {
            "id": "cube",
            "shape": "box",
            "size": [0.03, 0.03, 0.03],
            "mass": 0.03,
            "color": "#e64033",
            "start": {"x": [0.16, 0.26], "y": [-0.12, 0.02], "turn": [-180, 180]},
        }
    ],
    "containers": [
        {
            "id": "tray",
            "shape": "tray",
            "inner": [0.12, 0.10],
            "height": 0.02,
            "at": [0.20, 0.17],
            "turn": 0,
            "color": "#7889a3",
        }
    ],
    "task": {"put": "cube", "in": "tray", "text": "Put the red cube in the tray"},
    "cameras": {"scene": {"from": "behind"}},
}


# Objects that no ready-made shape has. The gripper holds both.
CUSTOM_EXAMPLES = [
    {
        "id": "hammer",
        "shape": "custom",
        "parts": [
            {"shape": "box", "size": [0.10, 0.016, 0.018], "at": [0, 0, 0], "color": "#a5713f"},
            {
                "shape": "cylinder",
                "size": [0.022, 0.022, 0.07],
                "at": [0.055, 0, 0],
                "turn": [90, 0, 0],
                "color": "#6b7480",
            },
        ],
        "mass": 0.05,
        "start": {"x": 0.22, "y": -0.08, "turn": 20},
    },
    {
        "id": "key",
        "shape": "custom",
        "parts": [
            {"shape": "ring", "size": [0.03, 0.03, 0.012], "wall": 0.006},
            {"shape": "box", "size": [0.045, 0.008, 0.012], "at": [0.036, 0, 0]},
            {"shape": "box", "size": [0.006, 0.012, 0.012], "at": [0.052, 0.008, 0]},
        ],
        "mass": 0.02,
        "color": "#c9a227",
        "start": {"x": 0.30, "y": -0.02, "turn": 0},
    },
]
LIGHT_EXAMPLE = {
    "level": 1,
    "around": 0.6,
    "background": ["#dfe3e8", "#8f949c"],
    "sources": [
        {"from": [0.5, 0.6, 0.9], "width": 90, "level": 0.8, "color": "#ffe2bd"},
        {"from": [0.3, -0.4, 0.6], "to": [0.2, 0, 0], "width": 50, "level": 0.6},
    ],
}


class Checker(Protocol):
    def run(self, params: dict) -> dict: ...


def _revision(name: str) -> str | None:
    try:
        return scenefile.revision(SceneStore().get(name))
    except (SceneNotFound, SceneError):
        return None


class MadeBy:
    """Which AI app saved which version of a scene. After a person has changed it, it is theirs."""

    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder

    def _file(self) -> Path:
        return (self._folder or SceneStore().folder) / MADE

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            found = json.loads(self._file().read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        rows = found.items() if isinstance(found, dict) else ()
        return {
            name: row
            for name, row in rows
            if isinstance(row, dict)
            and isinstance(row.get("by"), str)
            and isinstance(row.get("revision"), str)
        }

    def note(self, name: str, revision: str, by: str) -> None:
        with _file_lock(self._file().with_suffix(".lock")):
            if _revision(name) != revision:
                return  # someone saved a newer version meanwhile
            there = {path.stem for path in self._file().parent.glob("*.yaml")}
            rows = {other: row for other, row in self._read().items() if other in there}
            rows[name] = {"revision": revision, "by": by}
            oscompat.atomic_write_text(self._file(), json.dumps(rows))

    def all(self, rows: list[SceneRow]) -> dict[str, str]:
        """The makers of ``rows`` by the names of the scenes."""
        kept = self._read()
        return {
            row.name: kept[row.name]["by"]
            for row in rows
            if not row.builtin and row.name in kept and kept[row.name]["revision"] == row.revision
        }

    def of(self, name: str, revision: str) -> str | None:
        return self.all([SceneRow(name, revision=revision)]).get(name)


class Named(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="The name of the scene, from scene_list.")


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene: dict[str, Any] = Field(description="The whole scene, like the example of scene_shapes.")


class Save(Draft):
    keep: bool = Field(
        False, description="Keep the temporary scene using a person’s approval card."
    )
    name: str = Field(description="1 to 40 of a-z, 0-9 and -, for example red-cube-tray.")
    expected: str | None = Field(
        None,
        description="Leave it out for a new scene. To replace a scene, the revision that "
        "scene_read gave; ask the person first.",
    )


STEPS = [
    "Write the whole scene and call scene_check. An object need not be a ready-made shape: build a "
    "key, a tool, a letter or a toy from parts, as simple as they can be to still look like it.",
    "Look at the picture of the check: below the scene it shows each object of parts from near. Is "
    "it what the person asked for, and is every part in its place? A wrong turn is easy to see.",
    "Correct what blocks and check again, at most 5 times. If the same problem is still there "
    "after two corrections, stop and ask the person, and tell them where the arm does reach.",
    "Tell the person when you changed something that they asked for, such as a size, and why.",
    "Save it with scene_save under a new name; a key that may only look cannot. Ask before you "
    "replace a scene that is there.",
    "Say where it is: the person chooses it on the Operate page and records with the leader arm, "
    "or the simulated arm makes episodes by itself: Make episodes on the Scenes page.",
]
CHECK_SAYS = {
    "overlap": "Things stand in each other, over the edge, or where the arm rests. Move the "
    "container 3 to 5 cm away, or make the start area larger.",
    "settle": "It moves or falls over by itself. Make it lower or wider.",
    "reach": "The arm does not get to all of the start area. Move the area into reachable_x_m and "
    "reachable_y_m, then make it smaller.",
    "grip": "It cannot be lifted. Give it a part that is less than 0.05 wide, near "
    "its middle, with room beside it for the fingers.",
    "apart": "Some parts of an object do not touch the others. It does not block. Move them "
    "together, unless it is meant.",
    "target": "The arm does not get over the container. Move it closer or make it lower.",
    "fit": "The object does not fit in the container. Make the container larger, then the object "
    "smaller.",
    "visible": "The scene camera hardly sees it. It does not block. Offer the view from the side "
    "or the top.",
    "unseen": "The gripper camera does not see it from everywhere when an episode begins. It does "
    "not block, but a model never learns those places and its tests ask for them. Make the start "
    "area as small as always_seen_x_m and always_seen_y_m say. Another camera_from does not help.",
    "light": "The pictures are too dark or too bright. It does not block. Change level or around.",
    "pictures": "This computer could not make pictures. Tell the person and leave the scene as it "
    "is.",
    "speed": "This computer may be too slow for it. Tell the person and leave the scene as it is.",
}


def _shapes() -> dict[str, Any]:
    middle_x, middle_y, _ = scene.TABLE_POS
    return {
        "steps": STEPS,
        "what_a_check_says": CHECK_SAYS,
        "units": "Metres, kilograms and degrees. x goes away from the arm, y to its left, and the "
        "arm stands at x 0. A size is [x, y, z].",
        "objects": {
            name: {
                "size": shape.size,
                "shortest_side": shape.smallest,
                "longest_side": shape.largest,
                "mass": shape.mass,
                "equal_sides": {2: "x and y", 3: "x, y and z"}.get(shape.round),
                "size_is_fixed": shape.fixed,
            }
            for name, shape in scenefile.OBJECTS.items()
        },
        "fixed": "An object with fixed: true stays where it is, as something in the way. It has "
        "one place, and it may touch containers and other fixed objects.",
        "parts_of_a_custom_object": {
            "how": "shape: custom with a list of parts makes any object: they are joined into one. "
            "Leave size out. at is the middle of a part, measured from any point, the same one for "
            "all parts; z goes up and the whole stands on its lowest point. turn is in degrees "
            "about x, then y, then z. color is that of the object if it is left out.",
            "shapes": {
                "box": "size along x, y and z",
                "cylinder": "stands along z",
                "sphere": "three equal sizes",
                "cone": "stands along z, with its tip up",
                "wedge": "a ramp: as high as z at -x, down to nothing at +x",
                "triangle": "a flat plate of the height z: one side at -x, the tip at +x",
                "ring": "a tube along z, open in the middle; wall is how thick it is",
            },
            "limits": f"A side is 0.001 to 0.3, the whole {scenefile.CUSTOM_SMALLEST:g} to "
            f"{scenefile.CUSTOM_LARGEST:g}. At most {scenefile.MAX_SOLIDS} parts in an object and "
            f"{scenefile.MAX_SOLIDS_IN_ALL} in all; a ring counts as {solids.RING_SIDES}.",
        },
        "custom_examples": CUSTOM_EXAMPLES,
        "containers": {
            name: {
                "inner": shape.inner,
                "height": shape.height,
                "lowest": shape.lowest,
                "highest": shape.highest,
                "round": shape.round,
            }
            for name, shape in scenefile.CONTAINERS.items()
        },
        "table": {
            "middle": [middle_x, middle_y],
            "size": "0.4 to 2 along x and y",
            "materials": ["oak", "white", "felt", "steel"],
            "color": "any, in place of the picture of the material",
        },
        "looks": ["studio", "workshop", "dusk"],
        "light": {
            "how": "Beside look, for a light of its own. What is left out is as in the look. "
            "Every level is 1 as in the studio, 0 is none and 2 is a lot.",
            "level": "0.1 to 2, everything together",
            "around": "0 to 2, light from all sides: little of it makes dark shadows",
            "background": "the colours behind the table: [above, below]",
            "sources": f"Lamps, at most {scenefile.MAX_LIGHTS}. A lamp hangs at from and shines at "
            "to, both [x, y, z], and lights a circle: width is its angle, 5 to 120 degrees, or 60. "
            "Also level, color, shadow and enabled: false switches it off and keeps it. There is "
            "only artificial light: the arm works in a room.",
            "example": LIGHT_EXAMPLE,
        },
        "camera_from": ["behind", "side", "top"],
        "cameras": "The arm has a camera on its gripper and there is a scene camera beside the "
        "table. Episodes that the simulated arm makes by itself have only the picture of the "
        "gripper camera, and so have the models of them. camera_from is only the scene camera: "
        "people see it, and it is recorded when a person records with two cameras. To change it "
        "does nothing for a model of made episodes.",
        "start": "x, y and turn are one number, or [from, to]: then every episode draws a new "
        "place from there.",
        "most_objects": scenefile.MAX_PARTS,
        "most_containers": scenefile.MAX_PARTS,
        "gripper": "It lifts things that are at most 0.08 wide on one side; under 0.05 is easy.",
        "example": EXAMPLE,
    }


def _valid(data: Any) -> SceneFile:
    try:
        return scenefile.validate(data)
    except SceneError as exc:
        raise ToolError(f"{exc}. See scene_shapes for what a scene can have.") from None


def _span(values: list[float]) -> list[float] | None:
    return [min(values), max(values)] if values else None


def _told(report: dict[str, Any], turn: int) -> dict[str, Any]:
    """The report without its hundreds of points: only where the reachable ones lie. ``turn``: how
    the gripper is turned now."""
    points = report["reach_map"]
    good = [point for point in points if point["ok"]]
    speed = report["speed"]
    return {
        "ok": report["ok"],
        "problems": gripperview.shown(report, turn)["problems"],
        "gripper_camera": gripperview.told(report, turn),
        "reach": round(len(good) / len(points), 2) if points else None,
        "reachable_x_m": _span([point["x"] for point in good]),
        "reachable_y_m": _span([point["y"] for point in good]),
        "speed": None if speed is None else round(speed, 1),
    }


def _ready(row: SceneRow) -> bool | None:
    if row.builtin:
        return True
    if row.problem is not None:
        return False
    return None if row.check is None else row.check["ok"]


def tools(checker: Checker, made: MadeBy, runtime: AgentRuntime | None = None) -> list[Tool]:
    """``checker`` is one of its own: a new check ends the one before, also that of a person."""
    checking = threading.Lock()

    def shapes(args: NoArgs) -> Answer:
        return Answer(_shapes())

    def listed(args: NoArgs) -> Answer:
        rows = SceneStore().list()
        makers = made.all(rows)
        return Answer(
            {
                "scenes": [
                    {
                        "name": row.name,
                        "title": row.title,
                        "task": row.task,
                        "builtin": row.builtin,
                        "ready": _ready(row),
                        "problem": row.problem,
                        "made_by": makers.get(row.name),
                    }
                    for row in rows
                ]
            },
            link=LINK,
        )

    def read(args: Named) -> Answer:
        builtin = args.name in scene.SCENES
        try:
            found = SceneStore().get(args.name)
        except (SceneNotFound, SceneError) as exc:
            raise ToolError(f"{exc} Ask scene_list for the names.") from None
        content = scenefile.content(found)
        if builtin:
            content["look"] = "studio"  # theirs is made in code, and no file may have it
        revision = None if builtin else scenefile.revision(found)
        found_here = {
            "name": args.name,
            "builtin": builtin,
            "revision": revision,
            "scene": content,
        }
        return Answer(found_here, link=LINK)

    def check(args: Draft) -> Answer:
        draft = _valid(args.scene)
        if not checking.acquire(blocking=False):
            raise ToolError("A scene is already being checked. Wait for that answer first.")
        try:
            report = checker.run({"scene": scenefile.content(draft)})
        except ImportError:
            raise ToolError(
                "This arm-lab cannot check scenes: MuJoCo is not installed. "
                "A person can add it, see docs/install.md."
            ) from None
        except Refused as exc:
            raise ToolError(str(exc)) from None
        finally:
            checking.release()
        revision = scenefile.revision(draft)
        try:
            SceneStore().keep_check(revision, report)
        except OSError as exc:
            log.warning("the check of a scene could not be kept: %s", exc)
        turn = settings.gripper_turn(None if runtime is None else runtime.entry)
        found = {**_told(report, turn), "revision": revision}
        picture = report.get("closer") or report["picture"]
        blocking = sum(problem["blocking"] for problem in report["problems"])
        note = "no problems" if report["ok"] else f"{blocking} to solve"
        return Answer(found, LINK, picture and ("image/jpeg", picture), f"{draft.title}: {note}")

    def card(args: Save) -> Card | None:
        draft = _valid(args.scene)
        store = SceneStore()
        try:
            path = store.file(args.name)
        except SceneError as exc:
            raise ToolError(f"{exc}. Choose another name.") from None
        if args.expected is None and (path.is_file() or path.is_symlink()):
            raise ToolError(
                f'There is already a scene "{args.name}". To change it, read it with scene_read, '
                "ask the person, and give its revision as expected. Otherwise choose another name."
            )
        snap = runtime.snapshot() if runtime is not None else None
        live = bool(
            snap and snap.sim_scene_trying and snap.sim_scene_revision == scenefile.revision(draft)
        )
        if args.keep and not live:
            raise Changed("The temporary scene was changed meanwhile.")
        if args.expected is None and not live:
            return None
        if args.expected is not None:
            now = _revision(args.name)
            if now != args.expected:
                raise Changed(
                    f'The scene "{args.name}" was changed since you read it. Read it again.'
                )
        body = {"name": args.name, "scene": scenefile.content(draft), "replaces": args.expected}
        title = f'Change the scene "{args.name}"'
        if live:
            body["keep"] = snap.sim_scene_undo
            title = (
                f'Keep it as "{args.name}"' if args.expected is None else f'Replace "{args.name}"'
            )
        return Card("scene_change", title, body)

    def save(args: Save) -> Answer:
        draft, store = _valid(args.scene), SceneStore()
        approval = card(args)
        is_agreed(approval, required=bool(approval and approval.body.get("keep")))
        try:
            revision = store.save(args.name, draft, args.expected)
        except SceneError as exc:
            raise ToolError(f"{exc}. Choose another name.") from None
        except SceneConflict as exc:
            how = (
                "To change it, read it with scene_read, ask the person, and give its revision as "
                "expected. Otherwise choose another name."
                if args.expected is None
                else "Read it again, and ask the person before you change it."
            )
            error = ToolError if args.expected is None else Changed
            raise error(f"{exc}. {how}") from None
        except OSError as exc:
            why = exc.strerror or "disk error"
            raise ToolError(f"The scene could not be saved: {why}.") from None
        try:
            if revision != args.expected:  # the same again is still whose it was
                made.note(args.name, revision, caller.get())
        except OSError as exc:
            log.warning("the maker of a scene could not be noted: %s", exc)
        if approval is not None and approval.body.get("keep") and runtime is not None:
            from armlab.protocol import Ack, Command, CommandType

            try:
                with store.selecting(args.name, revision):
                    future = runtime.submit(
                        Command(
                            type=CommandType.SIM_SCENE,
                            args={"scene": args.name, "keep": draft, "undo": approval.body["keep"]},
                        )
                    )
                    try:
                        reply = future.result(5)
                    except TimeoutError:
                        future.cancel()
                        reply = None
            except (SceneConflict, SceneNotFound, SceneError, OSError):
                reply = None
            if not isinstance(reply, Ack):
                return Answer(
                    {
                        "name": args.name,
                        "revision": revision,
                        "next": "The scene was saved; select it on Operate.",
                    },
                    LINK,
                )
        kept = store.kept_check(revision)
        ready = None if kept is None else kept["ok"]
        return Answer(
            {"name": args.name, "revision": revision, "ready": ready},
            LINK,
            note=f"saved {args.name}",
        )

    return [
        Tool(
            "scene_shapes",
            "How to build a simulated scene: the steps, what the problems of a check mean, shapes, "
            "sizes, limits, places, and a whole example. Read it once before you build one.",
            NoArgs,
            "look",
            shapes,
        ),
        Tool(
            "scene_list",
            "The simulated scenes of this lab. ready: true can be used, false has a problem, null "
            "was not checked since it was changed.",
            NoArgs,
            "look",
            listed,
        ),
        Tool(
            "scene_read",
            "One scene with everything in it, and its revision, which scene_save wants to replace "
            "it. A built-in scene cannot be changed, only saved under a new name.",
            Named,
            "look",
            read,
        ),
        Tool(
            "scene_check",
            "Try a scene in the simulation without saving it: does everything stand, does the arm "
            "reach and lift the object, does it fit in the container, and does the gripper camera "
            "see it. Gives the problems, where the arm reaches, and a picture. Takes up to two "
            "minutes.",
            Draft,
            "look",
            check,
        ),
        Tool(
            "scene_save",
            "Save a scene in this lab, so that a person can choose it on the Operate page. Check "
            "it first. ready says what the check of exactly this version said.",
            Save,
            "act",
            save,
            read_only=False,
            destructive=True,
            card=card,
        ),
    ]

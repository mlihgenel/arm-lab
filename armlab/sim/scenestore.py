"""The user's scenes: ``<data>/scenes/<name>.yaml``, beside the built-in ones.

A scene is never overwritten unseen: who saves says which version was edited. Nothing is deleted:
``trash`` moves the file to ``scenes/.trash``. What the last check of a version said is kept in
``scenes/.checks``.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from armlab import oscompat, paths
from armlab.jobs import _file_lock
from armlab.sim import scene as built_in
from armlab.sim import scenefile
from armlab.sim.scenefile import SceneError, SceneFile

TRASH, CHECKS = ".trash", ".checks"
CHECK_VERSION = 2  # another number when ``scenecheck`` judges differently: old answers end


class SceneNotFound(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(f'There is no scene "{name}".')


class SceneConflict(Exception):
    """The stored scene is not the one that was edited."""


@dataclass(frozen=True)
class SceneRow:
    name: str
    builtin: bool = False
    title: str = ""
    task: str = ""
    revision: str | None = None  # None: the file cannot be used
    problem: str | None = None
    modified: float | None = None  # seconds since 1970; None: built in
    check: dict[str, Any] | None = None  # ``ok``, ``problems`` and ``view``; None: not checked


def _hex(rgba: tuple[float, ...]) -> str:
    return "#" + "".join(f"{round(part * 255):02x}" for part in rgba[:3])


def _built_in(name: str) -> SceneFile:
    """A built-in scene as a file, to show it and to begin a new one with. The simulation keeps
    building the original from code: a copy looks and draws its places a little differently."""
    spec = built_in._scene_spec(name)
    title, shape, size, mass, color, box = {
        "cube": (
            "Cube in the bin",
            "box",
            [2 * built_in.CUBE_HALF] * 3,
            built_in.CUBE_MASS,
            built_in.CUBE_RGBA,
            built_in.BIN_RGBA,
        ),
        "pencil": (
            "Pencil in the holder",
            "pencil",
            scenefile.OBJECTS["pencil"].size,
            built_in.PENCIL_MASS,
            built_in.PENCIL_RGBA,
            built_in.HOLDER_RGBA,
        ),
    }[name]
    return SceneFile.model_validate(
        {
            "version": scenefile.VERSION,
            "title": title,
            "look": "classic",
            "table": {"size": [2 * half for half in built_in.TABLE_HALF[:2]], "material": "white"},
            "objects": [
                {
                    "id": spec.body_name,
                    "shape": shape,
                    "size": size,
                    "mass": mass,
                    "color": _hex(color),
                    "start": {
                        "x": [round(edge, 4) for edge in spec.reach_x],
                        "y": [round(edge, 4) for edge in spec.reach_y],
                        "turn": [round(math.degrees(edge), 1) for edge in spec.yaw],
                    },
                }
            ],
            "containers": [
                {
                    "id": spec.container_name,
                    "shape": "bin",
                    "inner": spec.container_inner,
                    "height": spec.wall_height,
                    "at": spec.container_pos[:2],
                    "color": _hex(box),
                }
            ],
            "task": {
                "put": spec.body_name,
                "in": spec.container_name,
                "text": f"Put the {spec.body_name} in the {spec.container_name}",
            },
        }
    )


def _there(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def read_scene(path: Path) -> SceneFile:
    """The scene in a file; ``SceneNotFound`` or a ``SceneError`` that says what is wrong."""
    if not _there(path):
        raise SceneNotFound(path.stem)
    try:
        if not path.is_file():  # reading a pipe would wait for ever
            raise SceneError([("", "this is not a file")])
        with path.open("rb") as stream:
            content = stream.read(scenefile.MAX_BYTES + 1)
    except FileNotFoundError:
        raise SceneNotFound(path.stem) from None
    except OSError as exc:
        raise SceneError([("", f"cannot be opened: {exc.strerror}")]) from None
    try:
        # Too long files may end within a letter: ``parse`` tells how long one can be.
        errors = "replace" if len(content) > scenefile.MAX_BYTES else "strict"
        text = content.decode("utf-8", errors)
    except UnicodeDecodeError:
        raise SceneError([("", "this is not a text file in UTF-8")]) from None
    return scenefile.parse(text)


class SceneStore:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or paths.scenes_dir()

    def list(self) -> list[SceneRow]:
        """The built-in scenes, then the user's. A file that cannot be used is there too."""
        rows = [self._row(name, _built_in(name), builtin=True) for name in built_in.SCENES]
        for path in sorted(self.folder.glob("*.yaml"), key=lambda path: path.name.casefold()):
            if path.name.startswith("."):
                continue
            try:
                rows.append(self._own_row(path))
            except SceneNotFound:  # moved away since the folder was read
                continue
            except SceneError as exc:
                rows.append(SceneRow(path.stem, problem=str(exc)))
        return rows

    def file(self, name: str) -> Path:
        return self._path(name)

    def get(self, name: str) -> SceneFile:
        return _built_in(name) if name in built_in.SCENES else read_scene(self._path(name))

    @contextmanager
    def selecting(self, name: str, expected: str) -> Iterator[None]:
        """Keep a checked scene available while the simulated arm changes to it."""
        if name in built_in.SCENES:
            yield
            return
        with _file_lock(self.folder / ".lock", blocking=False) as locked:
            if not locked or scenefile.revision(self.get(name)) != expected:
                raise SceneConflict(f'The scene "{name}" changed meanwhile. Look again.')
            yield

    def save(self, name: str, scene: SceneFile, expected: str | None) -> str:
        """Store ``scene`` and return its revision. ``expected`` is the revision that was edited,
        or None for a new scene; ``SceneConflict`` if something else is stored now."""
        path = self._path(name)
        text = scenefile.dump(scene)
        saved = scenefile.revision(scenefile.parse(text))  # never a file that cannot be read back
        with self._lock():
            try:
                current = scenefile.revision(read_scene(path))
            except SceneNotFound:
                if expected is not None:
                    raise SceneConflict(f'The scene "{name}" is no longer there') from None
            except SceneError:
                raise SceneConflict(f'"{name}" has a file that cannot be read') from None
            else:
                if expected is None:
                    raise SceneConflict(f'There is already a scene "{name}"')
                if current != expected:
                    raise SceneConflict(f'The scene "{name}" was changed since you opened it')
                if current == saved:
                    return saved  # a person's comments stay
            oscompat.atomic_write_text(path, text)
        return saved

    def free_name(self, wanted: str) -> str:
        """``wanted``, or the first of ``wanted-2``, ``wanted-3``... that no file has."""
        name, number = wanted[:40].rstrip("-"), 1
        while name in built_in.SCENES or _there(self._path(name)):
            number += 1
            end = f"-{number}"
            name = wanted[: 40 - len(end)].rstrip("-") + end
        return name

    def keep_check(self, revision: str, report: dict[str, Any]) -> None:
        kept = {"version": CHECK_VERSION, "ok": report["ok"], "problems": report["problems"]}
        if "view" in report:
            kept["view"] = report["view"]
        path = self._check_path(revision)
        path.parent.mkdir(parents=True, exist_ok=True)
        oscompat.atomic_write_text(path, json.dumps(kept))

    def kept_check(self, revision: str) -> dict[str, Any] | None:
        """What the check said about this version of a scene; None: it was not checked. For a
        reader, ``gripperview.shown`` adds what its ``view`` means. Without ``view`` the check is
        from before it looked through the gripper camera."""
        try:
            kept = json.loads(self._check_path(revision).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(kept, dict) or kept.get("version") != CHECK_VERSION:
            return None
        ok, problems = kept.get("ok"), kept.get("problems")
        if not isinstance(ok, bool) or not isinstance(problems, list):
            return None
        found = {"ok": ok, "problems": [p for p in problems if isinstance(p, dict)]}
        if "view" in kept:
            found["view"] = kept["view"] if isinstance(kept["view"], dict) else None
        return found

    def _check_path(self, revision: str) -> Path:
        return self.folder / CHECKS / f"{revision}.json"

    def copy(self, name: str, new: str) -> str:
        scene = self.get(name)
        look = "studio" if scene.look == "classic" else scene.look
        title = f"{scene.title[:75].rstrip()} copy"
        return self.save(new, scene.model_copy(update={"look": look, "title": title}), None)

    def copy_free(self, name: str) -> tuple[str, str]:
        """Copy under the first free name; the name and the revision of the copy."""
        while True:
            new = self.free_name(f"{name[:35]}-copy")
            try:
                return new, self.copy(name, new)
            except SceneConflict:  # someone took the name just now: the next one
                continue

    def trash(self, name: str) -> None:
        path = self._path(name)
        if not _there(path):
            raise SceneNotFound(name)
        with self._lock():
            if not _there(path):
                raise SceneNotFound(name)
            folder = self.folder / TRASH
            folder.mkdir(exist_ok=True)
            stamp = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            oscompat.replace(path, folder / f"{name}-{stamp}.yaml")

    # ------------------------------------------------------------ files

    @staticmethod
    def _row(name: str, scene: SceneFile, *, builtin: bool = False) -> SceneRow:
        if not builtin:
            scenefile.check_name(name)  # a file that a person put there
        return SceneRow(name, builtin, scene.title, scene.task.text, scenefile.revision(scene))

    def _own_row(self, path: Path) -> SceneRow:
        row = self._row(path.stem, read_scene(path))
        assert row.revision is not None
        try:
            modified = path.stat().st_mtime
        except OSError:  # moved away since it was read
            raise SceneNotFound(path.stem) from None
        return replace(row, modified=modified, check=self.kept_check(row.revision))

    def _path(self, name: str) -> Path:
        return self.folder / f"{scenefile.check_name(name)}.yaml"

    @contextmanager
    def _lock(self) -> Iterator[None]:
        with _file_lock(self.folder / ".lock"):
            yield

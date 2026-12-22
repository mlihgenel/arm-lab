"""The panel page, put together from the files in ``templates``."""

from __future__ import annotations

import re
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"
_INCLUDE = re.compile(r"\s*<!-- include: (\S+) -->\s*")
_MEANT = re.compile(r"<!--\s*include:")


def render(folder: Path = TEMPLATES) -> str:
    """``index.html`` with every line ``<!-- include: pages/control.html -->`` replaced by that
    file. ValueError when a part is missing, outside the folder or includes itself: the agent then
    does not start, instead of serving a broken page."""
    return "".join(_lines(folder.resolve(), "index.html", ()))


def _lines(folder: Path, name: str, above: tuple[str, ...]) -> list[str]:
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError(f"panel page: no part {name} in {folder.name}")
    if name in above:
        raise ValueError(f"panel page: {name} includes itself")
    lines: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        if include := _INCLUDE.fullmatch(line):
            lines += _lines(folder, include[1], (*above, name))
        elif _MEANT.search(line):
            raise ValueError(f"panel page: an include must be a line of its own: {line.strip()}")
        else:
            lines.append(line)
    return lines

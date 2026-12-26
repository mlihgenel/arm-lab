"""How the user adds what is missing: it depends on how arm-lab was installed.

In a clone, ``make start`` and ``make arms`` (scripts/setup.sh) keep everything in its ``.venv``.
``uv tool install`` makes an environment without pip: a ``pip install`` typed there would be another
program's pip and change the wrong environment. Everybody else has an environment with pip.
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

# arm-lab is not on PyPI: a name alone would find nothing, or somebody else's package.
REPOSITORY = "git+https://github.com/mlihgenel/arm-lab.git"
ARCHIVE_URL = "https://github.com/mlihgenel/arm-lab/archive/refs/heads/main.zip"


def clone() -> Path | None:
    """The folder that arm-lab was cloned into, when it runs from the ``.venv`` there."""
    environment = Path(sys.prefix)
    folder = environment.parent
    found = environment.name == ".venv" and (folder / "scripts" / "setup.sh").is_file()
    return folder if found else None


def by_uv_tool() -> bool:
    return (Path(sys.prefix) / "uv-receipt.toml").is_file()


def _go_to(folder: Path) -> str:
    try:
        return f"cd ~/{shlex.quote(str(folder.relative_to(Path.home())))}"
    except (ValueError, RuntimeError):  # not in the home folder, or there is none
        return f"cd {shlex.quote(str(folder))}"


def command(pip: str, extra: str) -> str:
    """The command to show: ``pip``, or the one that brings ``extra`` where pip would be wrong."""
    if (folder := clone()) is not None:
        if sys.platform == "win32":
            arms = " arms" if extra == "lerobot" else ""
            return rf".\start.cmd{arms} in the arm-lab folder"
        return f"{_go_to(folder)} && make {'arms' if extra == 'lerobot' else 'start'}"
    if by_uv_tool():
        return (
            "uv tool install --force --managed-python --python 3.12 "
            f'"arm-lab[lerobot,sim] @ {ARCHIVE_URL}"'
        )
    return pip


def how_to_add(extra: str) -> str:
    # Double quotes: cmd.exe on Windows knows no others.
    return command(f'pip install "arm-lab[{extra}] @ {REPOSITORY}"', extra)

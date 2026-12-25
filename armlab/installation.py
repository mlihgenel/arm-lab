"""How the user adds what is missing: it depends on how arm-lab was installed.

``install.sh`` lets uv make an environment without pip. A ``pip install`` typed there would be
another program's pip and change the wrong environment; running the script again is right.
"""

from __future__ import annotations

import sys
from pathlib import Path

# arm-lab is not on PyPI: a name alone would find nothing, or somebody else's package.
REPOSITORY = "git+https://github.com/mlihgenel/arm-lab.git"
ARCHIVE_URL = "https://github.com/mlihgenel/arm-lab/archive/refs/heads/main.zip"
SCRIPT_URL = "https://raw.githubusercontent.com/mlihgenel/arm-lab/main/install.sh"


def by_installer() -> bool:
    return (Path(sys.prefix) / "uv-receipt.toml").is_file()


def command(pip: str) -> str:
    """The command to show: ``pip``, or the installer again, which brings everything."""
    if not by_installer():
        return pip
    if sys.platform == "win32":  # docs/install.md: there uv is called by hand
        return (
            "uv tool install --force --managed-python --python 3.12 "
            f'"arm-lab[lerobot,sim] @ {ARCHIVE_URL}"'
        )
    return f"curl -LsSf {SCRIPT_URL} | sh"


def how_to_add(extra: str) -> str:
    # Double quotes: cmd.exe on Windows knows no others.
    return command(f'pip install "arm-lab[{extra}] @ {REPOSITORY}"')

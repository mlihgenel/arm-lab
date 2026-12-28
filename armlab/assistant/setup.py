"""Whether the assistant of the panel is there: its own environment, and the key of the provider.

The key comes from the environment or from a file that ``armlab assistant setup`` writes. It never
comes over HTTP, and no route tells it."""

from __future__ import annotations

import hashlib
import os
import sys
from ipaddress import ip_address
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from armlab import oscompat, paths

VARIABLE = "ANTHROPIC_API_KEY"
Setup = Literal["ready", "not_installed", "no_key"]


def environment() -> Path:
    return paths.state_dir() / "assistant" / "env"


def key_file() -> Path:
    return paths.config_dir() / "anthropic_key"


def python() -> Path:
    inside = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    return environment().joinpath(*inside)


def source() -> Path | None:
    """Its folder in the clone that this arm-lab runs from; None: there is none."""
    folder = Path(__file__).resolve().parents[2] / "assistant"
    return folder if (folder / "uv.lock").is_file() else None


def _stamp() -> Path:
    return environment() / "arm-lab-packages"


def _packages(folder: Path) -> str:
    """What was installed: the packages of ``folder``, and its own code, which is used from there.
    Another clone needs an installation of its own."""
    return f"{hashlib.sha256((folder / 'uv.lock').read_bytes()).hexdigest()} {folder.resolve()}"


def mark_installed(folder: Path) -> None:
    oscompat.atomic_write_text(_stamp(), _packages(folder))


def command() -> list[str] | None:
    """How to start it; None: it is not installed, or for another version or clone."""
    try:
        there = source()
        fits = there is not None and _stamp().read_text(encoding="utf-8") == _packages(there)
    except (OSError, UnicodeDecodeError):
        return None
    return [str(python()), "-m", "arm_lab_assistant"] if fits and python().exists() else None


def save_key(key: str) -> None:
    oscompat.atomic_write_text(key_file(), key + "\n")  # only this user can read such a file


def api_key() -> str | None:
    if key := os.environ.get(VARIABLE, "").strip():
        return key
    try:
        return key_file().read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def provider_url() -> str | None:
    """For tests: something on this computer that stands in for the provider."""
    url = os.environ.get("ARMLAB_ASSISTANT_URL", "")
    try:
        parts = urlsplit(url)
        here = parts.scheme == "http" and ip_address(parts.hostname or "").is_loopback
    except ValueError:
        return None
    return url if here and parts.username is None else None


def state() -> Setup:
    if command() is None:
        return "not_installed"
    return "ready" if api_key() else "no_key"

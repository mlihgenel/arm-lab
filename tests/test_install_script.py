"""install.sh installed arm-lab up to 0.2. That version still names it, so the address must answer:
it says how to install now, and removes what it once installed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="a shell script for macOS and Linux"
)

SCRIPT = Path(__file__).resolve().parents[1] / "install.sh"


@pytest.fixture
def run(tmp_path):
    """Runs the script like `curl ... | sh -s -- <options>`, with a fake uv."""
    (tmp_path / "bin").mkdir()
    tools, calls = tmp_path / "tools", tmp_path / "calls.txt"
    tools.mkdir()

    def program(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run(*options: str, running: bool = False, uv: str = "bin/uv") -> tuple[int, str, str]:
        program(tools / "armlab", f"exit {0 if running else 3}")
        (tmp_path / uv).parent.mkdir(parents=True, exist_ok=True)
        program(
            tmp_path / uv,
            f'[ "$*" = "tool dir --bin" ] && echo "{tools}" && exit\necho "uv $*" >> "{calls}"',
        )
        done = subprocess.run(
            ["/bin/sh", "-s", "--", *options],
            input=SCRIPT.read_text(),
            env={"PATH": f"{tmp_path}/bin:/usr/bin:/bin", "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        did = calls.read_text() if calls.exists() else ""
        return done.returncode, done.stdout + done.stderr, did

    return run


@pytest.mark.parametrize("options", [(), ("--sim",), ("--here",), ("--separate",)])
def test_the_old_command_says_how_to_install_now(run, options):
    code, out, calls = run(*options)
    assert code == 1 and calls == ""  # nothing was installed, so it is no success
    for line in ("git clone https://github.com/mlihgenel/arm-lab.git", "cd arm-lab", "make start"):
        assert f"  {line}\n" in out


def test_it_still_removes_what_it_installed(run):
    code, out, calls = run("--uninstall")
    assert code == 0, out
    assert calls == "uv tool uninstall arm-lab\n" and "still there" in out


def test_it_finds_the_uv_that_it_brought(run, tmp_path):
    own = ".local/share/arm-lab-installer/uv"
    code, out, calls = run("--uninstall", uv=own)
    assert code == 0, out
    assert "uninstall arm-lab" in calls and not (tmp_path / own).exists()


def test_it_does_not_remove_an_agent_that_runs(run):
    code, out, calls = run("--uninstall", running=True)
    assert code == 1 and "armlab stop" in out and calls == ""

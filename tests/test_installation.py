"""How to add what is missing depends on how arm-lab was installed."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

from armlab import installation
from armlab.cli import remote


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """arm-lab in the .venv of a cloned folder, on macOS or Linux."""
    folder = tmp_path / "arm-lab"
    (folder / "scripts").mkdir(parents=True)
    (folder / "scripts/setup.sh").touch()
    monkeypatch.setattr(sys, "prefix", str(folder / ".venv"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return folder


def test_an_environment_with_pip_gets_the_pip_command(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert installation.how_to_add("sim") == (
        'pip install "arm-lab[sim] @ git+https://github.com/mlihgenel/arm-lab.git"'
    )
    assert installation.command("pip install x", "sim") == "pip install x"


def test_a_clone_gets_its_make_command(clone):
    assert installation.how_to_add("sim") == "cd ~/arm-lab && make start"
    assert installation.how_to_add("lerobot") == "cd ~/arm-lab && make arms"
    assert installation.command("pip install x", "sim") == "cd ~/arm-lab && make start"


def test_a_clone_outside_the_home_folder_or_with_spaces_is_still_a_command(clone, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: clone / "nobody")
    assert installation.how_to_add("sim") == f"cd {shlex.quote(str(clone))} && make start"
    spaces = clone.rename(clone.with_name("my arm lab"))
    monkeypatch.setattr(sys, "prefix", str(spaces / ".venv"))
    monkeypatch.setattr(Path, "home", lambda: spaces.parent)
    assert installation.how_to_add("sim") == "cd ~/'my arm lab' && make start"


def test_a_clone_on_windows_gets_start_cmd(clone, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert installation.how_to_add("sim") == r".\start.cmd in the arm-lab folder"
    assert installation.how_to_add("lerobot") == r".\start.cmd arms in the arm-lab folder"


def test_another_environment_with_the_code_of_a_clone_gets_pip(clone, monkeypatch):
    """`make here`, or `pip install -e .` in an environment of the user's own."""
    monkeypatch.setattr(sys, "prefix", str(clone / "conda"))
    assert installation.how_to_add("lerobot").startswith("pip install ")


@pytest.mark.parametrize("system", ["linux", "darwin", "win32"])
def test_the_environment_of_uv_tool_has_no_pip(tmp_path, monkeypatch, system):
    """`pip` there is another program's, and would install into the wrong place."""
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "platform", system)
    for extra in ("sim", "lerobot"):
        command = installation.how_to_add(extra)
        assert command.startswith("uv tool install --force ")
        assert "arm-lab[lerobot,sim]" in command and "curl" not in command


def test_ssh_finds_an_armlab_without_a_profile():
    """A command over SSH reads no profile: neither ~/.local/bin nor an activated .venv is there."""
    command = remote.remote_command(None, "status")
    assert command == ('env PATH="$PATH:$HOME/.local/bin:$HOME/arm-lab/.venv/bin" armlab status')
    assert (
        remote.remote_command("conda activate x", "status") == "conda activate x && armlab status"
    )

"""How to add what is missing depends on how arm-lab was installed."""

from __future__ import annotations

import sys

from armlab import installation
from armlab.cli import remote


def test_an_environment_with_pip_gets_the_pip_command(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert installation.how_to_add("sim") == (
        'pip install "arm-lab[sim] @ git+https://github.com/mlihgenel/arm-lab.git"'
    )


def test_the_environment_of_the_installer_has_no_pip(tmp_path, monkeypatch):
    """`pip` there is another program's, and would install into the wrong place."""
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")  # Windows gets another command, see below
    for extra in ("sim", "lerobot"):
        command = installation.how_to_add(extra)
        assert command == f"curl -LsSf {installation.SCRIPT_URL} | sh"
    assert "raw.githubusercontent.com/mlihgenel/arm-lab/main/install.sh" in installation.SCRIPT_URL


def test_ssh_finds_an_armlab_that_the_installer_put_there():
    """A command over SSH reads no profile, so ~/.local/bin is often missing from its PATH."""
    command = remote.remote_command(None, "status")
    assert command == 'env PATH="$PATH:$HOME/.local/bin" armlab status'
    assert (
        remote.remote_command("conda activate x", "status") == "conda activate x && armlab status"
    )


def test_windows_gets_a_command_that_runs_there(tmp_path, monkeypatch):
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    command = installation.how_to_add("lerobot")
    assert command.startswith("uv tool install --force ")
    assert "arm-lab[lerobot,sim]" in command and "curl" not in command

"""scripts/setup.ps1 (behind start.cmd) decides what goes where, with a fake uv, py and git.

The fakes are shell scripts, so this runs where PowerShell is installed on Linux or macOS (the Linux
computers of CI have it). CI also does a real setup on Windows (.github/workflows/ci.yml)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")
needs_pwsh = pytest.mark.skipif(
    sys.platform == "win32" or PWSH is None, reason="needs PowerShell on Linux or macOS"
)


class Computer:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.bin, self.calls = tmp, tmp / "fake", tmp / "calls.txt"
        self.clone = tmp / "my arm lab"
        self.venv = self.clone / ".venv"
        for folder in (self.bin, self.clone / "scripts", self.clone / ".git"):
            folder.mkdir(parents=True)
        for name in ("pyproject.toml", "scripts/setup.ps1"):
            shutil.copy(ROOT / name, self.clone / name)
        self.make_venv = (
            f"""mkdir -p "$folder/Scripts"; cp "{tmp}/python" "$folder/Scripts/python.exe" """
        )
        self.armlab = f"""case "$1" in
  status) exit 3 ;;
  --version) echo "armlab 1.2.3" ;;
  *) echo "armlab $*" >> "{self.calls}" ;;
esac"""
        self.program("armlab", self.armlab, tmp)
        self.program(
            "python",
            f"""case "$*" in
  "-m pip install"*) echo "pip $*" >> "{self.calls}"
     cp "{tmp}/armlab" "$(dirname "$0")/armlab.exe" ;;
esac""",
            tmp,
        )
        self.uv = f"""[ "$1" = --version ] && exit
echo "uv $*" >> "{self.calls}"
case "$1 $2" in
  "venv "*) for folder in "$@"; do :; done; {self.make_venv} ;;
  "pip install") cp "{tmp}/armlab" "$(dirname "$4")/armlab.exe" ;;
esac"""
        self.program("uv", self.uv)
        self.program("git", f'echo "git $*" >> "{self.calls}"')

    def program(self, name: str, body: str, folder: Path | None = None) -> None:
        path = (folder or self.bin) / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run(self, *words: str) -> tuple[int, str, str]:
        self.calls.unlink(missing_ok=True)
        done = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(self.clone / "scripts/setup.ps1"), *words],
            env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp)},
            cwd=self.tmp,
            capture_output=True,
            text=True,
            timeout=60,
        )
        calls = self.calls.read_text() if self.calls.exists() else ""
        return done.returncode, done.stdout + done.stderr, calls


@pytest.fixture
def computer(tmp_path):
    return Computer(tmp_path)


@needs_pwsh
def test_start_sets_up_the_folder_once_and_opens_the_panel(computer):
    code, out, calls = computer.run()
    assert code == 0, out
    assert f"--python 3.12 {computer.venv}" in calls
    assert f"uv pip install --python {computer.venv}/Scripts/python.exe -e .[sim]" in calls
    assert calls.endswith("armlab open\n") and r".venv\Scripts\activate" in out
    code, out, calls = computer.run("start", "--port", "8123")
    assert code == 0, out
    assert calls == "armlab open --port 8123\n"


@needs_pwsh
def test_arms_are_added_to_the_same_environment_and_stay(computer):
    computer.run()
    code, out, calls = computer.run("arms")
    assert code == 0, out
    assert "-e .[lerobot,sim]" in calls and "uv venv" not in calls and "open" not in calls
    assert computer.run("arms")[2] == ""
    with (computer.clone / "pyproject.toml").open("a") as f:
        f.write("# newer\n")
    assert ".[lerobot,sim]" in computer.run()[2]


@needs_pwsh
def test_without_uv_the_python_launcher_is_used(computer):
    (computer.bin / "uv").unlink()
    computer.program(
        "py",
        f"""[ "$1" = -3.11 ] || exit 103
case "$*" in *"-m venv"*) echo "py $*" >> "{computer.calls}"
  for folder in "$@"; do :; done; {computer.make_venv} ;; esac""",
    )
    code, out, calls = computer.run()
    assert code == 0, out
    assert calls.startswith("py -3.11 -m venv --clear ") and "pip -m pip install -e .[sim]" in calls


@needs_pwsh
def test_without_uv_and_python_it_says_what_to_install(computer):
    (computer.bin / "uv").unlink()
    computer.program("python", "exit 9")  # the one of the Windows Store, which only opens it
    code, out, calls = computer.run()
    assert code == 1 and "winget install --id astral-sh.uv" in out
    assert calls == "" and not computer.venv.exists()


@needs_pwsh
def test_a_failed_setup_is_not_called_a_success_and_starts_again(computer):
    computer.program("uv", f'case "$1 $2" in "pip install") exit 2 ;; esac\n{computer.uv}')
    code, out, calls = computer.run("arms")
    assert code == 1 and "did not finish" in out
    computer.program("uv", computer.uv)
    code, out, calls = computer.run()
    assert code == 0, out
    assert ".[lerobot,sim]" in calls and "armlab open" in calls


@needs_pwsh
def test_a_folder_that_was_moved_is_set_up_again(computer):
    computer.run()
    moved = computer.tmp / "elsewhere"
    computer.clone.rename(moved)
    computer.clone = moved
    code, out, calls = computer.run()
    assert code == 0, out
    assert "uv venv --clear" in calls and f"{moved}/.venv/Scripts/python.exe -e .[sim]" in calls


@needs_pwsh
@pytest.mark.parametrize("task", ["arms", "update", "clean"])
def test_nothing_changes_under_a_running_agent(computer, task):
    computer.run()
    computer.program("armlab.exe", "exit 0", computer.venv / "Scripts")
    code, out, calls = computer.run(task)
    assert code == 1 and "armlab stop" in out
    assert calls == "" and computer.venv.is_dir()


@needs_pwsh
def test_update_goes_on_with_the_new_script(computer):
    computer.run()
    code, out, calls = computer.run("update")
    assert code == 0, out
    assert calls.rstrip().endswith("pull --ff-only") and "Up to date: armlab 1.2.3" in out
    computer.program("git", "echo 'Write-Host \"the new script: $args\"' > scripts/setup.ps1")
    assert "the new script: refresh" in computer.run("update")[1]


@needs_pwsh
def test_an_update_that_git_refuses_changes_nothing(computer):
    computer.run()
    computer.program("git", 'echo "fatal: Not possible to fast-forward" >&2; exit 128')
    code, out, calls = computer.run("update")
    assert code == 1 and "fast-forward" in out and "Nothing was changed" in out and calls == ""


@needs_pwsh
def test_clean_removes_only_the_environment(computer):
    computer.run()
    code, out, _calls = computer.run("clean")
    assert code == 0, out
    assert not computer.venv.exists() and (computer.clone / "pyproject.toml").exists()


@needs_pwsh
def test_an_unknown_task_does_nothing(computer):
    code, out, calls = computer.run("strat")
    assert code == 1 and "start.cmd arms" in out and calls == ""


def test_start_cmd_can_be_read_by_windows():
    data = (ROOT / "start.cmd").read_bytes()
    assert b"scripts\\setup.ps1" in data and data.isascii()
    assert data.count(b"\n") == data.count(b"\r\n")
    assert (
        (ROOT / "scripts/setup.ps1").read_bytes().isascii()
    )  # PowerShell 5.1 guesses the encoding

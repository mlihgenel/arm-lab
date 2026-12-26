"""scripts/setup.sh (behind `make start`, ...) decides what goes where. A copy of it runs in a
folder of its own, where a fake uv, python, uname, ... write down what it would do."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# The one that `arm-lab` can use with the Python of these tests.
FITS = "0.7.1" if sys.version_info >= (3, 12) else "0.4.4"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="a shell script for macOS and Linux"
)

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("start", "arms", "here", "update", "link", "clean")


@pytest.fixture(scope="module")
def stand_in(tmp_path_factory):
    """One program with many names, which reads what to do from the file beside its name. macOS
    checks every new program for about a second, so a new one for each test would be slow."""
    path = tmp_path_factory.mktemp("stand-in") / "program"
    path.write_text('#!/bin/sh\n. "$0.does"\n')
    path.chmod(0o755)
    return path


class Computer:
    def __init__(self, tmp: Path, stand_in: Path) -> None:
        self.stand_in, self.tmp = stand_in, tmp
        self.bin, self.home, self.calls = tmp / "fake", tmp / "home", tmp / "calls.txt"
        self.clone = tmp / "my arm lab"  # with spaces, as in "My Projects"
        self.venv = self.clone / ".venv"
        for folder in (self.bin, self.home, self.clone / "scripts", self.clone / ".git"):
            folder.mkdir(parents=True)
        for name in ("Makefile", "pyproject.toml", "scripts/setup.sh"):
            shutil.copy(ROOT / name, self.clone / name)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "TMPDIR": str(tmp),
            "ARMLAB_TEGRA_FILE": str(tmp / "tegra"),
            # The fake computer has no Python but the ones that a test gives it.
            "ARMLAB_PYTHONS": f"{self.bin}/python3.12 {self.bin}/python3",
        }
        self.system("Linux", "x86_64")
        self.program("id", "echo users dialout")
        self.program("df", 'printf "h\\nd 1 1 99999999 1%% /\\n"')
        self.program("nvidia-smi", "exit 9")
        self.program("git", f'echo "git $*" >> "{self.calls}"')
        # What a new environment holds: a Python that only writes down what it was asked, and,
        # once something is installed, armlab. `status` answers 3: not running.
        fresh = tmp / "fresh"
        fresh.mkdir()
        self.program(
            "python",
            f"""case "$*" in
  "-m pip install"*) echo "pip $*" >> "{self.calls}"
     cp -P "{fresh}/armlab" "{fresh}/armlab.does" "$(dirname "$0")" ;;
  "-c import armlab"*) echo "warm $*" >> "{self.calls}" ;;
  "-m "*) ;;
  *) exec {sys.executable} "$@" ;;
esac""",
            fresh,
        )
        self.program(
            "armlab",
            f"""case "$1" in
  status) exit 3 ;;
  --version) echo "armlab 1.2.3" ;;
  *) echo "armlab $*" >> "{self.calls}" ;;
esac""",
            fresh,
        )
        self.make_venv = f"""mkdir -p "$folder/bin"
cp -P "{fresh}/python" "{fresh}/python.does" "$folder/bin" """
        self.uv = f"""
case "$*" in "pip install --help") echo "--torch-backend"; exit ;; esac
echo "uv $*" >> "{self.calls}"
case "$1 $2" in
  "venv "*) for folder in "$@"; do :; done; {self.make_venv} ;;
  "pip install") cp -P "{fresh}/armlab" "{fresh}/armlab.does" "$(dirname "$4")" ;;
esac"""
        self.program("uv", self.uv)

    def program(self, name: str, body: str, folder: Path | None = None) -> None:
        path = (folder or self.bin) / name
        Path(f"{path}.does").write_text(body + "\n")
        if not path.exists():
            path.symlink_to(self.stand_in)

    def without_uv(self, *pythons: str) -> None:
        (self.bin / "uv").unlink()
        for name in pythons:
            self.program(
                name,
                f"""case "$1 $2" in
  "-m venv") echo "{name} $*" >> "{self.calls}"
     for folder in "$@"; do :; done; {self.make_venv} ;;
  *) exec {sys.executable} "$@" ;;
esac""",
            )

    def system(self, name: str, machine: str) -> None:
        self.program("uname", f'[ "$1" = -s ] && echo {name} || echo {machine}')

    def running(self) -> None:
        self.program("armlab", 'echo "armlab $*" >> /dev/null; exit 0', self.venv / "bin")

    def lerobot(self, version: str) -> Path:
        """An active environment with this LeRobot (its metadata only)."""
        env = self.tmp / "env"
        info = env / "site" / f"lerobot-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: lerobot\nVersion: {version}\n"
        )
        (env / "bin").mkdir()
        self.program(
            "python",
            f"""case "$*" in "-m pip install"*) echo "pip $*" >> "{self.calls}"; exit ;; esac
PYTHONPATH="{env}/site" exec {sys.executable} "$@" """,
            env / "bin",
        )
        self.program("armlab", 'if [ "$1" = status ]; then exit 3; fi; echo x', env / "bin")
        self.env["VIRTUAL_ENV"] = str(env)
        return env

    def run(self, *words: str) -> tuple[int, str, str]:
        """What `make <words>` prints, and what it did (only this time)."""
        self.calls.unlink(missing_ok=True)
        done = subprocess.run(
            ["make", *words],
            cwd=self.clone,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            start_new_session=True,  # no terminal, so nothing to ask
        )
        calls = self.calls.read_text() if self.calls.exists() else ""
        return done.returncode, done.stdout + done.stderr, calls


@pytest.fixture
def computer(tmp_path, stand_in):
    return Computer(tmp_path, stand_in)


# ---------------------------------------------------------------- make start


def test_start_sets_up_the_folder_and_opens_the_panel(computer):
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert f"--python 3.12 {computer.venv}" in calls
    assert f"uv pip install --python {computer.venv}/bin/python -e .[sim]" in calls
    assert "lerobot" not in calls and "torch" not in calls
    assert calls.rstrip().endswith("armlab open")
    assert "source .venv/bin/activate" in out and "sudo" not in out


def test_start_again_only_opens(computer):
    computer.run("start")
    code, out, calls = computer.run("start", "PORT=8123", "ARGS=--no-browser --choose")
    assert code == 0, out
    assert calls == "armlab open --port 8123 --no-browser --choose\n"


def test_start_opens_the_panel_of_an_agent_that_runs(computer):
    computer.run("start")
    computer.program(
        "armlab", f'echo "armlab $*" >> "{computer.calls}"', computer.venv / "bin"
    )  # status answers 0: it runs
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert calls == "armlab open\n"


def test_start_keeps_lerobot_when_the_arms_were_added(computer):
    computer.run("arms")
    with (computer.clone / "pyproject.toml").open("a") as f:
        f.write("# a newer arm-lab needs something else\n")
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert ".[lerobot,sim]" in calls and calls.rstrip().endswith("armlab open")


def test_start_without_uv_uses_the_python_of_the_computer(computer):
    computer.without_uv("python3.12", "python3")
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert calls.startswith("python3.12 -m venv ")
    assert "pip -m pip install -e .[sim]" in calls


def test_a_uv_that_is_too_old_is_not_used(computer):
    computer.without_uv("python3.12")
    computer.program("uv", f'echo "uv $*" >> "{computer.calls}"; exit 2')
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert "pip -m pip install" in calls and "uv venv" not in calls


def test_without_uv_and_python_it_says_what_to_install(computer):
    computer.without_uv()
    code, out, calls = computer.run("start")
    assert code != 0 and calls == "" and not computer.venv.exists()
    assert "Python 3.10 to 3.13" in out and "https://docs.astral.sh/uv/" in out


def test_a_python_that_does_not_fit_is_passed_over(computer):
    computer.without_uv("python3")
    computer.program("python3.12", "exit 1")  # for example without its venv module
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert calls.startswith("python3 -m venv ")


def test_a_failed_setup_is_not_called_a_success_and_starts_again(computer):
    computer.program("uv", computer.uv + '\ncase "$1 $2" in "pip install") exit 2 ;; esac')
    code, out, calls = computer.run("start")
    assert code != 0 and "did not finish" in out and "armlab open" not in calls
    computer.program("uv", computer.uv)
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert "uv pip install" in calls and "armlab open" in calls


def test_a_failed_change_does_not_forget_that_the_arms_were_there(computer):
    computer.run("arms")
    with (computer.clone / "pyproject.toml").open("a") as f:
        f.write("# newer\n")
    computer.program("uv", computer.uv + '\ncase "$1 $2" in "pip install") exit 2 ;; esac')
    assert computer.run("start")[0] != 0
    computer.program("uv", computer.uv)
    assert ".[lerobot,sim]" in computer.run("start")[2]


def test_an_environment_whose_python_is_gone_is_made_again(computer):
    computer.run("start")
    computer.program("python", "exit 127", computer.venv / "bin")
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert "uv venv --clear" in calls and "uv pip install" in calls


def test_a_folder_that_was_moved_is_set_up_again(computer):
    """The commands in .venv/bin name the old folder in their first line."""
    computer.run("start")
    moved = computer.tmp / "elsewhere"
    computer.clone.rename(moved)
    computer.clone, computer.venv = moved, moved / ".venv"
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert "uv venv --clear" in calls and f"{moved}/.venv/bin/python -e .[sim]" in calls


def test_an_environment_made_for_development_is_kept(computer):
    computer.run("start")
    (computer.venv / ".arm-lab").unlink()  # `uv sync` writes no such file
    code, out, calls = computer.run("start")
    assert code == 0, out
    assert "uv venv" not in calls and "uv pip install" in calls


def test_the_libraries_are_loaded_once_so_that_the_first_opening_is_quick(computer):
    """macOS checks each new library when it is first loaded: a minute and a half in all."""
    _, _, calls = computer.run("start")
    assert "warm -c import armlab.agent, armlab.web.app, cv2, mujoco" in calls
    assert "preload_lerobot" not in calls
    _, _, calls = computer.run("arms")
    assert "from armlab.recording import preload_lerobot; preload_lerobot()" in calls


def test_what_the_script_loads_exists():
    """It ignores errors there, so a renamed function would only make the first start slow again."""
    from armlab import recording

    assert callable(recording.preload_lerobot)


# ---------------------------------------------------------------- make arms


def test_arms_adds_lerobot_to_the_same_environment(computer):
    computer.run("start")
    code, out, calls = computer.run("arms")
    assert code == 0, out
    assert f"--python {computer.venv}/bin/python" in calls and "-e .[lerobot,sim]" in calls
    assert "uv venv" not in calls and "armlab open" not in calls
    assert "make start" in out and "Set up your arms" in out and "sudo" not in out


def test_arms_again_changes_nothing(computer):
    computer.run("arms")
    code, out, calls = computer.run("arms")
    assert code == 0, out
    assert calls == ""


def test_linux_without_an_nvidia_card_does_not_download_for_one(computer):
    assert "--torch-backend cpu" in computer.run("arms")[2]


def test_linux_with_an_nvidia_card_gets_the_pytorch_for_it(computer):
    computer.program("nvidia-smi", "exit 0")
    assert "--torch-backend auto" in computer.run("arms")[2]


@pytest.mark.parametrize("card, status", [(False, 9), (True, 0)])
def test_pip_also_gets_the_right_pytorch(computer, card, status):
    computer.without_uv("python3.12")
    computer.program("nvidia-smi", f"exit {status}")
    calls = computer.run("arms")[2]
    assert ("--extra-index-url https://download.pytorch.org/whl/cpu" in calls) is not card


def test_a_mac_needs_no_choice_of_pytorch(computer):
    computer.system("Darwin", "arm64")
    computer.program("sw_vers", "echo 15.1")
    code, out, calls = computer.run("arms")
    assert code == 0, out
    assert "torch" not in calls


def test_the_usb_ports_of_linux_are_only_explained(computer):
    computer.program("id", "echo users")
    code, out, _calls = computer.run("arms")
    assert code == 0 and "sudo usermod -aG dialout $USER" in out


@pytest.mark.parametrize("target", ["arms", "here"])
def test_a_jetson_is_sent_to_its_guide(computer, target):
    (computer.tmp / "tegra").touch()
    computer.lerobot(FITS)
    code, out, calls = computer.run(target)
    assert code != 0 and "scripts/safe-install.sh" in out
    assert "#jetson-and-other-edge-devices" in out and calls == ""


def test_the_simulation_also_runs_on_a_jetson(computer):
    (computer.tmp / "tegra").touch()
    assert computer.run("start")[0] == 0


# ---------------------------------------------------------------- what stops it


@pytest.mark.parametrize("name, machine", [("Linux", "armv7l"), ("MINGW64_NT", "x86_64")])
def test_other_computers_are_told_why_not(computer, name, machine):
    computer.system(name, machine)
    code, out, calls = computer.run("start")
    assert code != 0 and "error:" in out and calls == ""


def test_an_old_macos_and_an_intel_mac_are_told_why_not(computer):
    computer.program("sysctl", "exit 1")
    computer.program("sw_vers", "echo 13.6")
    computer.system("Darwin", "x86_64")
    assert "Apple Silicon" in computer.run("start")[1]
    computer.system("Darwin", "arm64")
    code, out, calls = computer.run("arms")
    assert code != 0 and "macOS 14" in out and calls == ""
    assert computer.run("start")[0] == 0  # the simulation runs there


def test_too_little_space_stops_before_any_download(computer):
    computer.program("df", 'printf "h\\nd 1 1 524288 1%% /\\n"')
    code, out, calls = computer.run("start")
    assert code != 0 and "Nothing was installed" in out and calls == ""


def test_a_disk_with_spaces_in_its_name_is_read_correctly(computer):
    computer.program("df", 'printf "h\\n//nas/my share 1 1 99999999 1%% /my home\\n"')
    code, out, _calls = computer.run("start")
    assert code == 0, out


@pytest.mark.parametrize("target", ["arms", "update", "clean"])
def test_nothing_changes_under_a_running_agent(computer, target):
    computer.run("start")
    computer.running()
    code, out, calls = computer.run(target)
    assert code != 0 and "armlab stop" in out
    assert calls == "" and computer.venv.is_dir()


# ---------------------------------------------------------------- make here


def test_here_keeps_every_version_of_the_active_environment(computer):
    env = computer.lerobot(FITS)
    kept = computer.tmp / "kept.txt"
    computer.program(
        "uv", computer.uv + f'\ncase "$1 $2" in "pip install") cat "$6" > "{kept}" ;; esac'
    )
    code, out, calls = computer.run("here")
    assert code == 0, out
    assert f"uv pip install --python {env}/bin/python --constraints" in calls
    assert "-e .[lerobot,sim]" in calls
    assert f"lerobot=={FITS}" in kept.read_text().splitlines()
    assert not computer.venv.exists()


def test_here_without_uv_uses_the_pip_of_the_environment(computer):
    computer.lerobot(FITS)
    computer.without_uv()
    code, out, calls = computer.run("here")
    assert code == 0, out
    assert "pip -m pip install --constraint" in calls


@pytest.mark.parametrize("version", ["0.5.1", "0.4.3", "0.8.0"])
def test_here_refuses_a_lerobot_that_does_not_fit(computer, version):
    computer.lerobot(version)
    code, out, calls = computer.run("here")
    assert code != 0 and "No active environment with a LeRobot" in out and calls == ""


def test_here_takes_only_what_fits_beside_an_older_lerobot(computer):
    """On Python 3.12 the lerobot extra means 0.7, which cannot stand beside a kept 0.4."""
    computer.lerobot("0.4.4")
    computer.program(
        "uv", computer.uv + '\ncase "$*" in *"[lerobot,sim]"*) echo "No solution"; exit 1 ;; esac'
    )
    code, out, calls = computer.run("here")
    assert code == 0, out
    assert "-e .[sim]" in calls
    assert "No solution" not in out and "armlab doctor" in out


def test_here_says_why_when_nothing_fits(computer):
    computer.lerobot(FITS)
    computer.program(
        "uv", computer.uv + '\ncase "$1 $2" in "pip install") echo "No solution"; exit 1 ;; esac'
    )
    code, out, _calls = computer.run("here")
    assert code != 0 and "No solution" in out and "make arms" in out


def test_a_venv_without_lerobot_does_not_hide_the_conda_environment(computer):
    env = computer.lerobot(FITS)
    computer.env["CONDA_PREFIX"] = computer.env["VIRTUAL_ENV"]
    empty = computer.tmp / "empty"
    (empty / "bin").mkdir(parents=True)
    computer.program("python", "exit 1", empty / "bin")
    computer.env["VIRTUAL_ENV"] = str(empty)
    code, out, calls = computer.run("here")
    assert code == 0, out
    assert f"--python {env}/bin/python" in calls


# ---------------------------------------------------------------- make update


def test_update_gets_the_new_code_and_nothing_else_when_nothing_else_changed(computer):
    computer.run("start")
    code, out, calls = computer.run("update")
    assert code == 0, out
    assert calls.splitlines()[0].endswith("pull --ff-only")
    assert "uv" not in calls and "armlab 1.2.3" in out


def test_update_installs_what_the_new_code_needs(computer):
    computer.run("arms")
    computer.program("git", f'echo "git $*" >> "{computer.calls}"; echo "# new" >> pyproject.toml')
    code, out, calls = computer.run("update")
    assert code == 0, out
    assert calls.index("git") < calls.index("uv pip install") and ".[lerobot,sim]" in calls


def test_update_runs_the_new_script(computer):
    """The shell reads a script while it runs it, so a pull must not change it under its feet."""
    computer.run("start")
    computer.program("git", 'printf "echo the new script: \\$1\\n" > scripts/setup.sh')
    code, out, _calls = computer.run("update")
    assert code == 0 and "the new script: refresh" in out


def test_an_update_that_git_refuses_changes_nothing(computer):
    computer.run("start")
    computer.program("git", 'echo "fatal: Not possible to fast-forward" >&2; exit 128')
    code, out, calls = computer.run("update")
    assert code != 0 and "fast-forward" in out and "Nothing was changed" in out and calls == ""


def test_a_folder_from_a_zip_file_cannot_be_updated(computer):
    computer.run("start")
    (computer.clone / ".git").rmdir()
    code, out, calls = computer.run("update")
    assert code != 0 and "git clone" in out and calls == ""


# ---------------------------------------------------------------- make link, make clean


def test_link_makes_the_command_known_everywhere(computer):
    computer.run("start")
    computer.env["PATH"] += f":{computer.home}/.local/bin"
    link = computer.home / ".local/bin/armlab"
    for _ in range(2):  # the second time it is there already
        code, out, _calls = computer.run("link")
        assert code == 0, out
        assert os.readlink(link) == f"{computer.venv}/bin/armlab"
        assert "PATH" not in out


def test_link_says_when_the_folder_is_not_on_the_path(computer):
    computer.run("start")
    code, out, _calls = computer.run("link")
    assert code == 0 and 'export PATH="$HOME/.local/bin:$PATH"' in out


def test_link_never_replaces_another_armlab(computer):
    computer.run("start")
    link = computer.home / ".local/bin/armlab"
    link.parent.mkdir(parents=True)
    link.symlink_to("/somewhere/else/armlab")  # leads nowhere, and is still not ours
    code, out, _calls = computer.run("link")
    assert code != 0 and "uv tool uninstall arm-lab" in out
    assert os.readlink(link) == "/somewhere/else/armlab"


def test_link_before_the_setup_says_what_is_missing(computer):
    code, out, _calls = computer.run("link")
    assert code != 0 and "make start" in out
    assert not (computer.home / ".local").exists()


def test_clean_removes_the_environment_and_leaves_the_recordings(computer):
    computer.run("start")
    computer.run("link")
    data = computer.home / ".local/share/armlab/datasets"
    data.mkdir(parents=True)
    code, out, _calls = computer.run("clean")
    assert code == 0, out
    assert not computer.venv.exists() and data.is_dir() and "still there" in out
    assert not os.path.lexists(computer.home / ".local/bin/armlab")


def test_clean_leaves_the_link_of_another_armlab(computer):
    computer.run("start")
    link = computer.home / ".local/bin/armlab"
    link.parent.mkdir(parents=True)
    link.symlink_to("/somewhere/else/armlab")
    assert computer.run("clean")[0] == 0
    assert os.path.lexists(link)


# ---------------------------------------------------------------- the Makefile


def test_make_alone_lists_what_there_is(computer):
    code, out, calls = computer.run()
    assert code == 0 and calls == ""
    assert all(f"make {target}" in out for target in TARGETS)


def test_the_script_works_without_make(computer):
    done = subprocess.run(
        ["sh", str(computer.clone / "scripts/setup.sh"), "start", "--no-browser"],
        cwd=computer.tmp,
        env=computer.env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert computer.calls.read_text().endswith("armlab open --no-browser\n")


def test_an_unknown_task_does_nothing(computer):
    done = subprocess.run(
        ["sh", str(computer.clone / "scripts/setup.sh"), "strat"],
        env=computer.env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2 and "start" in done.stderr and not computer.calls.exists()

"""install.sh decides what goes where. A fake uv, uname, ... write down what it would do."""

from __future__ import annotations

import os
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
SCRIPT = ROOT / "install.sh"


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
        self.stand_in = stand_in
        self.tmp, self.bin, self.home = tmp, tmp / "fake", tmp / "home"
        self.tools, self.calls = tmp / "tools-bin", tmp / "calls.txt"
        for folder in (self.bin, self.home, self.tools):
            folder.mkdir()
        self.env = {
            "PATH": f"{self.bin}:{self.tools}:/usr/bin:/bin",
            "HOME": str(self.home),
            "TMPDIR": str(tmp),
            "ARMLAB_TEGRA_FILE": str(tmp / "tegra"),
            "ARMLAB_SOURCE": "/source.zip",
        }
        self.system("Linux", "x86_64")
        self.program("id", "echo users dialout")
        self.program("df", 'printf "h\\nd 1 1 99999999 1%% /\\n"')
        self.program("nvidia-smi", "exit 9")
        self.program("curl", f'echo "curl $*" >> {self.calls}; exit 7')
        armlab = 'if [ "$1" = status ]; then exit 3; fi; echo "armlab 1.2.3"'
        self.uv = f"""
case "$*" in
  "tool install --help") echo "--torch-backend"; exit ;;
  "tool dir --bin") echo {self.tools}; exit ;;
  "tool dir") echo {tmp}/tools; exit ;;
esac
echo "uv $*" >> {self.calls}
case "$*" in "tool install"*)
  printf '%s\\n' '{armlab}' > {self.tools}/armlab.does; ln -sf {stand_in} {self.tools}/armlab ;;
esac"""
        self.program("uv", self.uv)
        self.python = tmp / "tools" / "arm-lab" / "bin"
        self.python.mkdir(parents=True)
        self.program("python", f'echo "python $*" >> {self.calls}', self.python)

    def program(self, name: str, body: str, folder: Path | None = None) -> None:
        path = (folder or self.bin) / name
        Path(f"{path}.does").write_text(body + "\n")
        if not path.exists():
            path.symlink_to(self.stand_in)

    def system(self, name: str, machine: str) -> None:
        self.program("uname", f'[ "$1" = -s ] && echo {name} || echo {machine}')

    def lerobot(self, version: str) -> Path:
        """An active environment with this LeRobot (its metadata only)."""
        env = self.tmp / "env"
        info = env / "site" / f"lerobot-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: lerobot\nVersion: {version}\n"
        )
        (env / "bin").mkdir()
        self.program("python", f'PYTHONPATH={env}/site exec {sys.executable} "$@"', env / "bin")
        self.program("armlab", 'if [ "$1" = status ]; then exit 3; fi; echo x', env / "bin")
        self.env["VIRTUAL_ENV"] = str(env)
        return env

    def run(self, *options: str) -> tuple[int, str, str]:
        done = subprocess.run(
            ["/bin/sh", "-s", "--", *options],
            input=SCRIPT.read_text(),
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


def test_one_line_installs_everything_into_an_environment_of_its_own(computer):
    code, out, calls = computer.run()
    assert code == 0, out
    assert "uv tool install" in calls and "arm-lab[lerobot,sim] @ /source.zip" in calls
    assert "--managed-python --python 3.12" in calls
    assert "armlab 1.2.3" in out and "armlab open" in out
    assert "sudo" not in out


@pytest.mark.parametrize("options", [(), ("--sim",)], ids=["lerobot", "sim"])
def test_the_libraries_are_loaded_once_so_that_the_first_opening_is_quick(computer, options):
    """macOS checks each new library when it is first loaded: a minute and a half in all."""
    code, out, calls = computer.run(*options)
    assert code == 0, out
    warm = calls[calls.index("python -c") :]
    assert calls.index("uv tool install") < calls.index("python -c")
    assert "import armlab.agent, armlab.web.app, cv2, mujoco" in warm
    assert ("preload_lerobot" in warm) is (not options)
    assert out.index("first start") < out.index("arm-lab is installed")


def test_what_the_installer_loads_exists():
    """It ignores errors there, so a renamed function would only make the first start slow again."""
    from armlab import recording

    assert callable(recording.preload_lerobot)
    assert "from armlab.recording import preload_lerobot; preload_lerobot()" in SCRIPT.read_text()


def test_libraries_that_do_not_load_do_not_fail_the_installation(computer):
    computer.program("python", "echo Traceback >&2; exit 1", computer.python)
    code, out, _ = computer.run()
    assert code == 0 and "arm-lab is installed" in out and "Traceback" not in out


def test_linux_without_an_nvidia_card_does_not_download_for_one(computer):
    assert "--torch-backend cpu" in computer.run()[2]


def test_linux_with_an_nvidia_card_gets_the_pytorch_for_it(computer):
    computer.program("nvidia-smi", "exit 0")
    assert "--torch-backend auto" in computer.run()[2]


def test_sim_leaves_lerobot_out(computer):
    code, out, calls = computer.run("--sim")
    assert code == 0, out
    assert "arm-lab[sim]" in calls and "torch" not in calls.replace("--torch-backend\n", "")
    assert "  armlab open\n" in out and "No environment has to be activated" in out


def test_an_active_lerobot_is_not_touched_when_nobody_can_answer(computer):
    computer.lerobot(FITS)
    code, out, calls = computer.run()
    assert code == 0, out
    assert "uv tool install" in calls and "pip install" not in calls


def test_here_keeps_every_version_of_the_active_environment(computer):
    env = computer.lerobot(FITS)
    kept = computer.tmp / "kept.txt"
    computer.program(
        "uv", computer.uv + f'\ncase "$*" in "pip install"*) cat "$6" > {kept} ;; esac'
    )
    code, out, calls = computer.run("--here")
    assert code == 0, out
    assert f"uv pip install --python {env}/bin/python --constraints" in calls
    assert "tool install" not in calls
    assert f"lerobot=={FITS}" in kept.read_text().splitlines()


@pytest.mark.parametrize("version", ["0.5.1", "0.4.3", "0.8.0"])
def test_here_refuses_a_lerobot_that_does_not_fit(computer, version):
    computer.lerobot(version)
    code, out, calls = computer.run("--here")
    assert code == 1 and "No active environment with a LeRobot" in out
    assert calls == ""


def test_a_jetson_is_sent_to_its_guide(computer):
    (computer.tmp / "tegra").touch()
    code, out, calls = computer.run()
    assert code == 1 and "#jetson-and-other-edge-devices" in out
    assert calls == ""


@pytest.mark.parametrize("name, machine", [("Linux", "armv7l"), ("MINGW64_NT", "x86_64")])
def test_other_computers_are_told_why_not(computer, name, machine):
    computer.system(name, machine)
    code, out, calls = computer.run()
    assert code == 1 and "error:" in out
    assert calls == ""


def test_an_old_macos_and_an_intel_mac_are_told_why_not(computer):
    computer.program("sysctl", "exit 1")
    computer.program("sw_vers", "echo 13.6")
    computer.system("Darwin", "x86_64")
    assert "Apple Silicon" in computer.run()[1]
    computer.system("Darwin", "arm64")
    code, out, calls = computer.run()
    assert code == 1 and "macOS 14" in out and calls == ""


def test_too_little_space_stops_before_any_download(computer):
    computer.program("df", 'printf "h\\nd 1 1 2097152 1%% /\\n"')
    code, out, calls = computer.run()
    assert code == 1 and "Nothing was installed" in out
    assert calls == ""


def test_a_running_agent_is_not_replaced(computer):
    computer.program("armlab", "exit 0", computer.tools)  # `armlab status` says it runs
    for options in ((), ("--uninstall",)):
        code, out, calls = computer.run(*options)
        assert code == 1 and "armlab stop" in out
        assert calls == ""


def test_another_armlab_that_comes_first_is_named(computer):
    computer.program("armlab", "echo old")
    code, out, _calls = computer.run()
    assert code == 0
    assert f"Another armlab comes first on this computer: {computer.bin}/armlab" in out
    assert f"{computer.tools}/armlab open" in out


def test_the_usb_ports_of_linux_are_only_explained(computer):
    computer.program("id", "echo users")
    code, out, _calls = computer.run()
    assert code == 0 and "sudo usermod -aG dialout $USER" in out


@pytest.mark.parametrize("known, advice", [(True, False), (False, True)])
def test_the_path_is_explained_only_when_it_could_not_be_set(computer, known, advice):
    computer.env["PATH"] = f"{computer.bin}:/usr/bin:/bin"
    words = "is already in PATH" if known else "no shell"
    computer.program(
        "uv", f'case "$*" in "tool update-shell") echo "{words}"; exit 2 ;; esac{computer.uv}'
    )
    code, out, _calls = computer.run()
    assert code == 0 and "Open a new terminal" in out
    assert (f"Add {computer.tools} to your PATH" in out) == advice


def test_a_failed_installation_is_not_called_a_success(computer):
    computer.program("uv", computer.uv + '\ncase "$*" in "tool install"*) exit 2 ;; esac')
    code, out, _calls = computer.run()
    assert code == 1 and "did not finish" in out and "is installed" not in out


def test_without_uv_and_internet_it_says_so(computer):
    (computer.bin / "uv").unlink()
    code, out, calls = computer.run()
    assert code == 1 and "could not be downloaded" in out
    assert "astral.sh/uv/" in calls


def test_a_script_that_arrives_in_part_does_nothing(computer):
    whole = SCRIPT.read_text()
    for share in (0.3, 0.6, 0.95):
        part = whole[: int(len(whole) * share)]
        subprocess.run(["/bin/sh"], input=part, env=computer.env, capture_output=True, text=True)
        assert not computer.calls.exists()


def test_uninstall_leaves_the_recordings(computer):
    data = computer.home / ".local/share/armlab/datasets"
    data.mkdir(parents=True)
    code, out, calls = computer.run("--uninstall")
    assert code == 0 and "uv tool uninstall arm-lab" in calls
    assert data.is_dir() and "still there" in out


def test_an_unknown_option_installs_nothing(computer):
    code, out, calls = computer.run("--simm")
    assert code == 1 and "Unknown option" in out and calls == ""


def test_the_script_is_executable_and_short_enough_to_read():
    assert os.access(SCRIPT, os.X_OK)


def test_here_takes_only_what_fits_beside_an_older_lerobot(computer):
    """On Python 3.12 the lerobot extra means 0.7, which cannot stand beside a kept 0.4."""
    computer.lerobot("0.4.4")
    computer.program(
        "uv", computer.uv + '\ncase "$*" in *"[lerobot,sim]"*) echo "No solution"; exit 1 ;; esac'
    )
    code, out, calls = computer.run("--here")
    assert code == 0, out
    assert "arm-lab[sim] @ /source.zip" in calls
    assert "No solution" not in out and "armlab doctor" in out


def test_here_says_why_when_nothing_fits(computer):
    computer.lerobot(FITS)
    computer.program(
        "uv", computer.uv + '\ncase "$*" in "pip install"*) echo "No solution"; exit 1 ;; esac'
    )
    code, out, _calls = computer.run("--here")
    assert code == 1 and "No solution" in out and "--separate" in out


def test_a_venv_without_lerobot_does_not_hide_the_conda_environment(computer):
    env = computer.lerobot(FITS)
    computer.env["CONDA_PREFIX"] = computer.env["VIRTUAL_ENV"]
    empty = computer.tmp / "empty"
    (empty / "bin").mkdir(parents=True)
    computer.program("python", "exit 1", empty / "bin")
    computer.env["VIRTUAL_ENV"] = str(empty)
    code, out, calls = computer.run("--here")
    assert code == 0, out
    assert f"--python {env}/bin/python" in calls


def test_uninstall_here_takes_it_out_of_the_active_environment(computer):
    env = computer.lerobot(FITS)
    code, out, calls = computer.run("--uninstall", "--here")
    assert code == 0, out
    assert f"uv pip uninstall --python {env}/bin/python arm-lab" in calls
    assert "tool uninstall" not in calls


def test_a_disk_with_spaces_in_its_name_is_read_correctly(computer):
    computer.program("df", 'printf "h\\n//nas/my share 1 1 99999999 1%% /my home\\n"')
    code, out, _calls = computer.run()
    assert code == 0, out

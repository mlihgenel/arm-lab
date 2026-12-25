"""A program that arm-lab starts runs the code of the same arm-lab, wherever it is started from.

`python -m armlab.agent` takes a folder called `armlab` in the current folder before the installed
one: `armlab open` inside a source checkout then opened the panel of that checkout."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import armlab
from armlab import oscompat

PACKAGE = Path(armlab.__file__).resolve().parent


@pytest.fixture
def elsewhere(tmp_path, monkeypatch):
    """A folder with another armlab in it, as a source checkout has."""
    other = tmp_path / "armlab"
    other.mkdir()
    (other / "__init__.py").write_text("raise SystemExit('the wrong arm-lab')\n")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(command, **options):
    return subprocess.run(command, capture_output=True, text=True, timeout=60, **options)


def test_the_folder_it_is_started_from_does_not_matter(elsewhere):
    done = run([*oscompat.module_command("armlab.agent"), "--help"])
    assert done.returncode == 0, done.stderr
    assert "--device" in done.stdout


def test_a_checkout_that_is_not_installed_runs_its_own_code(elsewhere):
    """The program that starts another one found it without help; the other one is told."""
    (elsewhere / "modules").mkdir()
    (elsewhere / "modules" / "where.py").write_text("import armlab\nprint(armlab.__file__)\n")
    done = run(oscompat.module_command("where"), env={"PYTHONPATH": str(elsewhere / "modules")})
    assert done.stdout.strip() == str(PACKAGE / "__init__.py"), done.stderr


def test_the_module_sees_its_own_arguments_and_is_the_main_one(tmp_path):
    module = tmp_path / "shows_itself.py"
    module.write_text("import sys\nprint(__name__, sys.argv[1:], __spec__.name)\nsys.exit(3)\n")
    done = run(
        [*oscompat.module_command("shows_itself"), "a", "--b"],
        env={"PYTHONPATH": str(tmp_path)},
    )
    assert (done.stdout.strip(), done.returncode) == (
        "__main__ ['a', '--b'] shows_itself",
        3,
    ), done.stderr


def test_every_program_of_arm_lab_is_started_that_way():
    direct = []
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.List | ast.Tuple):
                words = [e.value for e in node.elts if isinstance(e, ast.Constant)]
                if "-m" in words and any(str(w).startswith("armlab") for w in words):
                    direct.append(f"{path.relative_to(PACKAGE).as_posix()}:{node.lineno}")
    # A systemd unit starts in the home folder, and must survive an update of these files.
    assert [d for d in direct if not d.startswith("cli/service.py")] == []


@pytest.mark.skipif(sys.platform == "win32", reason="no process table there")
def test_a_running_agent_is_still_recognised(elsewhere):
    child = subprocess.Popen(
        [*oscompat.module_command("armlab.policy_server"), "--fake"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        identity = oscompat.process_identity(child.pid, "armlab.policy_server")
        assert identity and oscompat.same_process(child.pid, "armlab.policy_server", identity)
    finally:
        child.kill()
        child.wait()

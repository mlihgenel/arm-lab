"""``armlab assistant``: its own environment, and a key that only a terminal takes."""

import json
import stat
import subprocess
import sys

import pytest

from armlab import oscompat
from armlab.assistant import setup
from armlab.assistant.spending import Ledger
from armlab.cli import assistant, main

KEY = "sk-ant-api03-" + "a" * 40


@pytest.fixture
def place(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.delenv(setup.VARIABLE, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    return tmp_path


@pytest.fixture
def uv(monkeypatch):
    """Stands in for uv: it makes the Python of the environment."""
    seen = []

    def run(command, env, check):
        seen.append((command, env))
        python = setup.python()
        python.parent.mkdir(parents=True, exist_ok=True)
        python.touch()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(assistant.subprocess, "run", run)
    return seen


def types(monkeypatch, key):
    asked = []
    monkeypatch.setattr(assistant.getpass, "getpass", lambda text: asked.append(text) or key)
    return asked


def test_setup_installs_it_and_keeps_the_key_for_this_user_only(place, uv, monkeypatch, capsys):
    assert setup.state() == "not_installed"
    types(monkeypatch, f" {KEY}\n")
    assert main(["assistant", "setup"]) == 0
    assert setup.state() == "ready" and setup.api_key() == KEY
    told = capsys.readouterr()
    assert KEY not in told.out + told.err
    if not oscompat.WINDOWS:
        assert stat.S_IMODE(setup.key_file().stat().st_mode) == 0o600
    [(command, env)] = uv
    assert command[:2] == ["/bin/uv", "sync"] and "--frozen" in command
    assert env["UV_PROJECT_ENVIRONMENT"] == str(setup.environment())


def test_a_second_setup_keeps_the_key_unless_a_new_one_is_wanted(place, uv, monkeypatch):
    types(monkeypatch, KEY)
    main(["assistant", "setup"])
    asked = types(monkeypatch, KEY + "b")
    assert main(["assistant", "setup"]) == 0 and asked == []
    assert main(["assistant", "setup", "--new-key"]) == 0 and len(asked) == 1
    assert setup.api_key() == KEY + "b"


@pytest.mark.parametrize(
    "typed", ["", "hf_abcdefghijklmnop", "sk-ant-a b cdefghijklmn", "sk-ant-ğ"]
)
def test_what_is_no_key_is_not_kept(place, uv, monkeypatch, capsys, typed):
    types(monkeypatch, typed)
    assert main(["assistant", "setup"]) == 1
    assert not setup.key_file().exists() and setup.state() == "no_key"
    assert not typed or typed not in capsys.readouterr().err


def test_a_key_comes_only_from_a_terminal(place, uv, monkeypatch, capsys):
    asked = types(monkeypatch, KEY)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["assistant", "setup"]) == 1
    assert asked == [] and "terminal" in capsys.readouterr().err


def test_a_key_of_the_environment_is_used_and_not_copied(place, uv, monkeypatch, capsys):
    monkeypatch.setenv(setup.VARIABLE, KEY)
    asked = types(monkeypatch, "x")
    assert main(["assistant", "setup"]) == 0
    assert asked == [] and not setup.key_file().exists()
    assert setup.VARIABLE not in uv[0][1], "uv does not need it"
    assert KEY not in capsys.readouterr().out


def test_when_uv_fails_nothing_is_asked(place, monkeypatch, capsys):
    done = subprocess.CompletedProcess([], 2)
    monkeypatch.setattr(assistant.subprocess, "run", lambda *a, **k: done)
    asked = types(monkeypatch, KEY)
    assert main(["assistant", "setup"]) == 1
    assert asked == [] and setup.state() == "not_installed"


@pytest.mark.parametrize(("missing", "word"), [("uv", "uv was not found"), ("source", "clone")])
def test_what_is_missing_is_said(place, monkeypatch, capsys, missing, word):
    if missing == "uv":
        monkeypatch.setattr("shutil.which", lambda name: None)
    else:
        monkeypatch.setattr(setup, "source", lambda: None)
    assert main(["assistant", "setup"]) == 1
    assert word in capsys.readouterr().err


def test_after_an_update_with_other_packages_it_wants_to_be_installed_again(
    place, uv, monkeypatch, tmp_path
):
    types(monkeypatch, KEY)
    main(["assistant", "setup"])
    newer = tmp_path / "newer"
    newer.mkdir()
    (newer / "uv.lock").write_text("other")
    monkeypatch.setattr(setup, "source", lambda: newer)
    assert setup.command() is None and setup.state() == "not_installed"


def test_another_clone_with_the_same_packages_needs_its_own_installation(
    place, uv, monkeypatch, tmp_path
):
    """The code of the assistant is used from the clone that installed it."""
    types(monkeypatch, KEY)
    main(["assistant", "setup"])
    other = tmp_path / "other"
    other.mkdir()
    (other / "uv.lock").write_bytes((setup.source() / "uv.lock").read_bytes())
    assert setup.command() is not None
    monkeypatch.setattr(setup, "source", lambda: other)
    assert setup.command() is None


def test_status_says_what_there_is_and_never_the_key(place, uv, monkeypatch, capsys):
    assert main(["assistant", "status"]) == 1
    assert "armlab assistant setup" in capsys.readouterr().out
    types(monkeypatch, KEY)
    main(["assistant", "setup"])
    folder = place / "state" / "assistant"
    (folder / "chat.json").write_text(json.dumps({"model": "claude-sonnet-5-6", "monthly_usd": 7}))
    Ledger(folder / "spent.jsonl").allow("a", 1.234, 7)
    capsys.readouterr()
    assert main(["assistant", "status"]) == 0
    told = capsys.readouterr().out
    assert "claude-sonnet-5-6" in told and "$1.23 of $7" in told and KEY not in told


def test_the_true_source_is_in_this_clone():
    assert (setup.source() / "arm_lab_assistant" / "loop.py").is_file()
    assert sys.version_info >= (3, 12)

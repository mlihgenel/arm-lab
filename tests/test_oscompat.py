"""Operating system helpers (armlab/oscompat.py) on the platform the tests run on."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from armlab import oscompat


def test_pid_alive_sees_this_process_and_not_an_exited_child():
    assert oscompat.pid_alive(os.getpid())
    assert not oscompat.pid_alive(0)
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    deadline = time.monotonic() + 10
    while oscompat.pid_alive(child.pid) and time.monotonic() < deadline:
        time.sleep(0.05)  # an exited, not yet reaped POSIX child must count as gone
    assert not oscompat.pid_alive(child.pid)
    child.wait()


def test_detached_process_runs_and_can_be_killed():
    proc = oscompat.detached_popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert oscompat.pid_alive(proc.pid)
        oscompat.hard_kill(proc.pid)
        proc.wait(timeout=10)
        assert not oscompat.pid_alive(proc.pid)
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.parametrize("inherit_env", [False, True])
def test_windows_detached_python_uses_real_interpreter_and_preserves_venv(monkeypatch, inherit_env):
    venv = r"C:\arm-lab\.venv\Scripts\python.exe"
    base = r"C:\Python312\python.exe"
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    monkeypatch.setattr(sys, "executable", venv)
    monkeypatch.setattr(sys, "_base_executable", base)
    monkeypatch.setenv("ARMLAB_TEST_CHILD", "inherited")
    provided = {"ARMLAB_TEST_CHILD": "provided"}
    command = [venv, "-m", "armlab.agent", "--port", "8123"]
    calls = []
    process = object()

    def popen(args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:  # CI/SSH jobs may forbid the breakaway flag
            raise OSError("breakaway not permitted")
        return process

    monkeypatch.setattr(oscompat.subprocess, "Popen", popen)
    kwargs = {} if inherit_env else {"env": provided}
    assert oscompat.detached_popen(command, **kwargs) is process
    assert len(calls) == 2
    for args, options in calls:
        assert args == [base, *command[1:]]
        assert options["env"]["__PYVENV_LAUNCHER__"] == venv
        assert options["env"]["ARMLAB_TEST_CHILD"] == ("inherited" if inherit_env else "provided")
    flags = oscompat._DETACHED_PROCESS | oscompat._CREATE_NEW_PROCESS_GROUP
    assert calls[0][1]["creationflags"] == flags | oscompat._CREATE_BREAKAWAY_FROM_JOB
    assert calls[1][1]["creationflags"] == flags
    assert command[0] == venv and provided == {"ARMLAB_TEST_CHILD": "provided"}


@pytest.mark.parametrize(
    "windows,command_kind", [(False, "current"), (True, "native"), (True, "other")]
)
def test_detached_process_other_launches_keep_their_executable_and_environment(
    monkeypatch, windows, command_kind
):
    base = r"C:\Python312\python.exe"
    venv = base if command_kind == "native" else r"C:\arm-lab\.venv\Scripts\python.exe"
    executable = r"C:\another\python.exe" if command_kind == "other" else venv
    monkeypatch.setattr(oscompat, "WINDOWS", windows)
    monkeypatch.setattr(sys, "executable", venv)
    monkeypatch.setattr(sys, "_base_executable", base)
    calls = []
    monkeypatch.setattr(
        oscompat.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs))
    )
    env = {"ARMLAB_TEST_CHILD": "provided"}
    command = [executable, "-c", "pass"]
    oscompat.detached_popen(command, env=env)
    assert calls[0][0] == command and calls[0][1]["env"] == env


def test_detached_python_reports_its_own_pid_and_virtual_environment(tmp_path):
    output = tmp_path / "process.json"
    code = (
        "import json, os, sys; "
        "print(json.dumps(dict(pid=os.getpid(), prefix=sys.prefix, executable=sys.executable)))"
    )
    with output.open("w", encoding="utf-8") as out:
        proc = oscompat.detached_popen([sys.executable, "-c", code], stdout=out)
        try:
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    info = json.loads(output.read_text(encoding="utf-8"))
    assert info["pid"] == proc.pid
    assert os.path.normcase(info["prefix"]) == os.path.normcase(sys.prefix)
    assert os.path.normcase(info["executable"]) == os.path.normcase(sys.executable)


def test_port_free_detects_a_listening_socket():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert not oscompat.port_free(port)
    assert oscompat.port_free(port)


def test_can_print_checks_the_stream_encoding():
    assert oscompat.can_print("✓", io.TextIOWrapper(io.BytesIO(), encoding="utf-8"))
    assert not oscompat.can_print("✓", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))


def test_lower_current_thread_priority_works_on_this_os():
    result = []
    t = threading.Thread(target=lambda: result.append(oscompat.lower_current_thread_priority()))
    t.start()
    t.join()
    assert result == [True]


@pytest.mark.timing
def test_short_waits_stay_short_with_the_high_res_timer():
    with oscompat.high_res_timer():
        start = time.perf_counter()
        threading.Event().wait(0.005)
        assert time.perf_counter() - start < 0.012  # not a 15.6 ms Windows tick


def test_replace_waits_for_a_short_windows_lock(tmp_path, monkeypatch):
    src, dst = tmp_path / "new", tmp_path / "old"
    src.write_text("new")
    dst.write_text("old")
    real = os.replace
    calls = []

    def locked_twice(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "file in use")  # a scanner holds the target open
        real(a, b)

    monkeypatch.setattr(oscompat.os, "replace", locked_twice)
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    oscompat.replace(src, dst, delay_s=0)
    assert dst.read_text() == "new" and len(calls) == 3
    monkeypatch.setattr(oscompat, "WINDOWS", False)  # POSIX: a refusal is a real error
    src.write_text("again")
    calls.clear()
    with pytest.raises(PermissionError):
        oscompat.replace(src, dst, delay_s=0)


def test_atomic_write_text_leaves_no_temporary_file(tmp_path):
    target = tmp_path / "sub" / "pose.yaml"
    oscompat.atomic_write_text(target, "a: 1\n")
    oscompat.atomic_write_text(target, "a: 2\n")
    assert target.read_text(encoding="utf-8") == "a: 2\n"
    assert [p.name for p in target.parent.iterdir()] == ["pose.yaml"]


@pytest.mark.skipif(sys.platform == "win32", reason="no open-file limit to lift on Windows")
def test_the_open_file_limit_is_lifted_towards_the_hard_limit(monkeypatch):
    import resource

    calls = []
    monkeypatch.setattr(resource, "getrlimit", lambda what: (1024, 4096))
    monkeypatch.setattr(resource, "setrlimit", lambda what, value: calls.append(value))
    assert oscompat.raise_open_file_limit() == 4096
    assert calls == [(4096, 4096)]
    calls.clear()
    monkeypatch.setattr(resource, "getrlimit", lambda what: (70000, resource.RLIM_INFINITY))
    assert oscompat.raise_open_file_limit() == 70000 and calls == []


def _refused_at_first(monkeypatch, times: int) -> list[object]:
    """The next reads of a file are refused, as on Windows while another thread replaces it."""
    read, refused = Path.read_bytes, []

    def read_bytes(path):
        if len(refused) < times:
            refused.append(path)
            raise PermissionError(13, "Permission denied")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(oscompat.time, "sleep", lambda seconds: None)
    return refused


def test_a_file_that_is_being_replaced_on_windows_is_read_a_moment_later(tmp_path, monkeypatch):
    file = tmp_path / "a.json"
    file.write_text("küp", encoding="utf-8")
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    refused = _refused_at_first(monkeypatch, 3)
    assert oscompat.read_text(file) == "küp" and len(refused) == 3
    refused = _refused_at_first(monkeypatch, 1000)
    with pytest.raises(PermissionError):  # it does not wait for ever
        oscompat.read_text(file)
    monkeypatch.setattr(oscompat, "WINDOWS", False)
    refused = _refused_at_first(monkeypatch, 1000)
    with pytest.raises(PermissionError):  # elsewhere it is a matter of rights
        oscompat.read_text(file)
    assert len(refused) == 1


def test_what_the_assistant_keeps_is_read_also_while_windows_replaces_it(tmp_path, monkeypatch):
    from armlab.assistant import experiments, keys, proposals, room, scenes, setup

    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv(setup.VARIABLE, raising=False)
    lab = experiments.Experiments(tmp_path / "experiments")
    made = lab.plan(
        goal="x",
        scene=experiments.Scene(name="desk", scene_id="s1", gripper_turn=0),
        measure=experiments.Measure(places=20, wanted=16),
        limits=experiments.Limits(),
        by="x",
    )
    _, secret = keys.KeyStore(tmp_path / "keys.json").make("Claude", "look")
    setup.save_key("sk-ant-none")
    settings = tmp_path / "chat.json"
    settings.write_text('{"monthly_usd": 7}', encoding="utf-8")
    (tmp_path / scenes.MADE).write_text('{"desk": {"by": "k", "revision": "r"}}', encoding="utf-8")
    box = tmp_path / "proposals.json"
    box.write_text('{"proposals": []}', encoding="utf-8")
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    reads = {
        "experiment": lambda: lab.current().id == made.id,
        "keys": lambda: keys.KeyStore(tmp_path / "keys.json").find(secret) is not None,
        "key of the provider": lambda: setup.api_key() == "sk-ant-none",
        "settings": lambda: room.read_settings(settings).monthly_usd == 7,
        "scenes": lambda: scenes.MadeBy(tmp_path)._read() != {},
        "suggestions": lambda: proposals.Proposals(box, list)._read() == ([], False),
    }
    for name, kept in reads.items():
        refused = _refused_at_first(monkeypatch, 2)
        assert kept(), name
        assert len(refused) == 2, name

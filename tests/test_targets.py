"""Sending over SSH, with a stand-in ``ssh`` that runs the remote side in a local folder."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import PureWindowsPath

import pytest
from fastapi.testclient import TestClient

from armlab import targets
from armlab.cli import main
from armlab.web import app as webapp
from tests.test_web_app import FakeWorker

posix = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in ssh is a shell script")


@pytest.fixture
def remote(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "targets.yaml").write_text("gpu:\n  ssh: me@gpu\n  datasets_dir: ~/in\n")
    home = tmp_path / "remote"
    home.mkdir()
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    script = bin_ / "ssh"
    script.write_text(
        '#!/bin/sh\nwhile [ "$1" = "-o" ]; do shift 2; done\n'
        '[ "$1" = "-l" ] && shift 2\nshift\n'
        f'cd "{home}" && HOME="{home}" exec sh -c "$*"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(targets, "ready_dataset", lambda path: None)
    return home


def dataset(tmp_path):
    path = tmp_path / "demo"
    for name, text in {
        "meta/info.json": "{}",
        "meta/armlab.json": '{"recording_status": "complete"}',
        "data/chunk-000/file-000.parquet": "rows" * 100,
        "videos/cam/chunk-000/file-000.mp4": "video" * 100,
        "images/cam/frame-000000.png": "temporary",
        ".repair-trash/old/file.parquet": "trash",
    }.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    return path


class Ctx:
    def __init__(self):
        self.phases = []
        self.lines = []

    def progress(self, fraction, phase):
        self.phases.append(phase)

    def log(self, line):
        self.lines.append(line)

    def run(self, command):
        return subprocess.call(command)

    def child(self, command, **kwargs):
        return subprocess.Popen(command, **kwargs)


@posix
@pytest.mark.parametrize("method", ["rsync", "tar"])
def test_a_dataset_arrives_without_temporary_files(tmp_path, remote, monkeypatch, method):
    if method == "rsync" and shutil.which("rsync") is None:
        pytest.skip("rsync not installed")
    if method == "tar":
        monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    path = dataset(tmp_path)
    ctx = Ctx()
    result = targets.send(path, "gpu", ctx)
    arrived = remote / "in" / "demo"
    names = sorted(f.relative_to(arrived).as_posix() for f in arrived.rglob("*") if f.is_file())
    assert names == [
        "data/chunk-000/file-000.parquet",
        "meta/armlab.json",
        "meta/info.json",
        "videos/cam/chunk-000/file-000.mp4",
    ]
    assert result == {"target": "gpu", "where": "me@gpu:~/in/demo", "files": 4}
    assert "verifying" in ctx.phases
    sidecar = json.loads((path / "meta/armlab.json").read_text())
    assert sidecar["transfers"][0]["where"] == "me@gpu:~/in/demo"
    (path / "videos/cam/chunk-000/file-000.mp4").unlink()
    targets.send(path, "gpu", Ctx())
    assert not (arrived / "videos/cam/chunk-000/file-000.mp4").exists()
    assert len(json.loads((path / "meta/armlab.json").read_text())["transfers"]) == 1


@posix
def test_a_short_copy_is_an_error(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    monkeypatch.setattr(targets, "remote_files", lambda t, folder: {"meta/info.json": 1})
    with pytest.raises(RuntimeError, match="did not arrive whole"):
        targets.send(dataset(tmp_path), "gpu", Ctx())


@posix
def test_tar_restores_the_previous_copy_if_installation_fails(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    path = dataset(tmp_path)
    targets.send(path, "gpu", Ctx())
    mv = tmp_path / "bin" / "mv"
    mv.write_text('#!/bin/sh\ncase "$1" in */new) exit 1;; esac\nexec /bin/mv "$@"\n')
    mv.chmod(mv.stat().st_mode | stat.S_IXUSR)
    (path / "meta/info.json").write_text("new")
    with pytest.raises(RuntimeError, match="tar over ssh failed"):
        targets.send(path, "gpu", Ctx())
    assert (remote / "in/demo/meta/info.json").read_text() == "{}"
    assert [p.name for p in (remote / "in").iterdir()] == ["demo"]


@pytest.mark.parametrize("name", ["demo; echo unsafe", "-demo", "demo name", "demo\n"])
def test_unsafe_dataset_names_are_refused_before_ssh(tmp_path, name):
    with pytest.raises(ValueError, match="unsafe dataset name"):
        targets.send(tmp_path / name, "gpu", Ctx())


def test_windows_builds_the_tar_command_even_when_rsync_is_available(tmp_path, monkeypatch):
    target = targets.Target(ssh="gpu", datasets_dir="~/in")
    monkeypatch.setattr(targets, "target", lambda name: target)
    monkeypatch.setattr(targets, "ready_dataset", lambda path: None)
    monkeypatch.setattr(targets.oscompat, "WINDOWS", True)
    monkeypatch.setattr(targets.shutil, "which", lambda name: "/bin/rsync")
    monkeypatch.setattr(
        targets, "_ssh", lambda *args: subprocess.CompletedProcess([], 0, stdout="rsync\n")
    )
    monkeypatch.setattr(targets, "local_files", lambda path: {})
    monkeypatch.setattr(targets, "remote_files", lambda *args: {})
    monkeypatch.setattr(targets, "save_transfer_sidecar", lambda *args: None)
    commands = []
    monkeypatch.setattr(
        targets,
        "_copy_with_tar",
        lambda t, path, folder, *_: commands.append(targets._tar_command(t, folder)),
    )
    targets.send(PureWindowsPath(r"C:\data\demo"), "gpu", Ctx())
    (command,) = commands
    assert command[:-1] == ["ssh", *targets.SSH_OPTIONS, "gpu"]
    assert "dest=~/in/demo;" in command[-1] and 'tar -xf - -C "$stage/new"' in command[-1]
    assert targets._remote_path("~/in/a b") == "~/'in/a b'"
    assert targets._rsync_command(target, tmp_path, "~/in/demo")[-1] == "gpu:~/in/demo/"


@posix
def test_verification_reports_surplus_files(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    remote_files = targets.remote_files
    monkeypatch.setattr(
        targets, "remote_files", lambda *args: {**remote_files(*args), "videos/old.mp4": 4}
    )
    with pytest.raises(RuntimeError, match=r"unexpected remote file.*videos/old.mp4"):
        targets.send(dataset(tmp_path), "gpu", Ctx())


@posix
def test_read_only_sidecar_keeps_a_successful_copy(tmp_path, remote, monkeypatch):
    def read_only(*args):
        raise PermissionError("read-only dataset")

    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    monkeypatch.setattr("armlab.hub.update_sidecar", read_only)
    ctx = Ctx()
    assert targets.send(dataset(tmp_path), "gpu", ctx)["files"] == 4
    assert "read-only dataset" in ctx.lines[-1]


@posix
def test_targets_commands(tmp_path, remote, capsys):
    assert main(["targets", "list"]) == 0 and "me@gpu:~/in" in capsys.readouterr().out
    assert main(["targets", "check", "gpu"]) == 0
    out = capsys.readouterr().out
    assert "ok   login without a password" in out and "ok   writable folder" in out
    assert main(["targets", "check", "nowhere"]) == 2
    assert "no target named" in capsys.readouterr().err


@pytest.mark.parametrize(
    "value",
    [
        {"ssh": "-oProxyCommand=evil"},
        {"ssh": "host; rm -rf /"},
        {"ssh": "gpu", "datasets_dir": "$(reboot)"},
        {"ssh": "gpu", "datasets_dir": "-rf"},
        {"ssh": "gpu", "datasets_dir": "a b"},
        {"ssh": "gpu", "unknown": 1},
    ],
)
def test_dangerous_or_unknown_settings_are_refused(value):
    with pytest.raises(ValueError):
        targets.Target.model_validate(value)


def test_targets_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path))
    with TestClient(
        webapp.create_app(FakeWorker(), sessions=None), base_url="http://localhost"
    ) as client:
        assert client.get("/api/targets").json() == {"targets": []}
        (tmp_path / "targets.yaml").write_text("box: {ssh: me@box}\n")
        assert client.get("/api/targets").json() == {"targets": [{"name": "box", "ssh": "me@box"}]}
        (tmp_path / "targets.yaml").write_text("box: {ssh: '-x'}\n")
        assert "error" in client.get("/api/targets").json()

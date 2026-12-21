"""Sending over SSH, with a stand-in ``ssh`` that runs the remote side in a local folder."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from armlab import targets
from armlab.cli import main
from armlab.dataset_revision import manifest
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
        '[ "$1" = "-l" ] && shift 2\n[ "$1" = "--" ] && shift\nshift\n'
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
    (path / "meta" / "credentials.txt").write_text("local only")
    (path / "data" / "chunk-000" / "debug.parquet").write_text("local only")
    (tmp_path / "outside").write_text("local only")
    (path / "data" / "chunk-000" / "file-001.parquet").symlink_to(tmp_path / "outside")
    (path / "meta" / "armlab.json").write_text(
        json.dumps(
            {
                "recording_status": "complete",
                "transfers": [{"target": "gpu", "where": "/local/path"}],
            }
        )
    )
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
    assert json.loads((arrived / "meta/armlab.json").read_text()) == {
        "recording_status": "complete"
    }
    assert "verifying" in ctx.phases
    sidecar = json.loads((path / "meta/armlab.json").read_text())
    assert sidecar["transfers"][0]["where"] == "me@gpu:~/in/demo"
    (path / "videos/cam/chunk-000/file-000.mp4").unlink()
    with pytest.raises(RuntimeError, match="would be removed.*file-000.mp4"):
        targets.send(path, "gpu", Ctx())
    assert (arrived / "videos/cam/chunk-000/file-000.mp4").exists()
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


@posix
def test_tar_preserves_a_file_added_after_preflight(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    path = dataset(tmp_path)
    targets.send(path, "gpu", Ctx())
    late = remote / "in/demo/meta/late.txt"
    remote_files = targets.remote_files

    def create_after_listing(t, folder):
        files = remote_files(t, folder)
        late.write_text("keep")
        return files

    monkeypatch.setattr(targets, "remote_files", create_after_listing)
    with pytest.raises(RuntimeError, match="tar over ssh failed"):
        targets.send(path, "gpu", Ctx())
    assert late.read_text() == "keep"


@posix
def test_preview_lists_the_staged_payload_without_copying_it(tmp_path, remote, monkeypatch):
    from armlab import transfer_files

    source = dataset(tmp_path)
    (source / "meta/armlab.json").write_text(
        json.dumps({"recording_status": "complete", "transfers": [{"where": "/local/path"}]})
    )
    with transfer_files.stage_dataset(source) as (_, staged):
        pass
    assert transfer_files.dataset_files(source) == staged

    def no_staging(*args, **kwargs):
        raise AssertionError("a preview must not copy the dataset")

    monkeypatch.setattr(targets, "stage_dataset", no_staging)
    plan = targets.preview({"path": str(source), "target": "gpu"})
    assert plan["files"] == sorted(staged)
    monkeypatch.setattr(targets, "stage_dataset", transfer_files.stage_dataset)
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    # The approval from the copy-free preview matches the staged job.
    targets.send(source, "gpu", Ctx(), plan["approval"])


@posix
def test_tar_replacement_keeps_local_only_folders_at_the_destination(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    for name in ("images/cam/frame-000000.png", ".repair-trash/old/file.parquet"):
        (arrived / name).parent.mkdir(parents=True, exist_ok=True)
        (arrived / name).write_text("made on the destination")
    (arrived / "previous.txt").write_text("approved for removal")
    plan = targets.preview({"path": str(source), "target": "gpu"})
    assert plan["remove"] == ["previous.txt"]
    targets.send(source, "gpu", Ctx(), plan["approval"])
    assert not (arrived / "previous.txt").exists()
    assert (arrived / "images/cam/frame-000000.png").read_text() == "made on the destination"
    assert (arrived / ".repair-trash/old/file.parquet").read_text() == "made on the destination"
    assert [p.name for p in (remote / "in").iterdir()] == ["demo"]


def _protected(arrived):
    for name in ("images/cam/frame-000000.png", ".repair-trash/old/file.parquet"):
        (arrived / name).parent.mkdir(parents=True, exist_ok=True)
        (arrived / name).write_text("made on the destination")


def _fake_mv(tmp_path, body):
    mv = tmp_path / "bin" / "mv"
    mv.write_text(f'#!/bin/sh\n{body}\nexec /bin/mv "$@"\n')
    mv.chmod(mv.stat().st_mode | stat.S_IXUSR)


@posix
def test_a_failed_protected_move_restores_everything_and_fails(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    _protected(arrived)
    (source / "meta/info.json").write_text("new")
    _fake_mv(tmp_path, 'case "$2" in */new/images) exit 1;; esac')
    with pytest.raises(RuntimeError, match="tar over ssh failed"):
        targets.send(source, "gpu", Ctx())
    assert (arrived / "meta/info.json").read_text() == "{}"  # the previous copy is back
    assert (arrived / "images/cam/frame-000000.png").read_text() == "made on the destination"
    assert (arrived / ".repair-trash/old/file.parquet").exists()
    assert [p.name for p in (remote / "in").iterdir()] == ["demo"]


@posix
def test_a_signal_right_after_the_swap_keeps_the_local_only_folders(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    _protected(arrived)
    (source / "meta/info.json").write_text("new")
    # TERM arrives as soon as the new copy has been moved into place
    _fake_mv(tmp_path, 'case "$1" in */new) /bin/mv "$@"; kill -TERM $PPID; exit 0;; esac')
    try:
        targets.send(source, "gpu", Ctx())
    except RuntimeError:
        pass  # whether the signal reaches the script in time is not what is tested
    assert (arrived / "images/cam/frame-000000.png").read_text() == "made on the destination"
    assert (arrived / ".repair-trash/old/file.parquet").exists()
    assert (arrived / "meta/info.json").read_text() in ("{}", "new")  # one whole copy
    assert [p.name for p in (remote / "in").iterdir()] == ["demo"]


@posix
@pytest.mark.parametrize("name", ["images", ".repair-trash"])
def test_a_protected_name_that_is_not_a_folder_is_refused_clearly(tmp_path, remote, name):
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    shutil.rmtree(arrived / name, ignore_errors=True)
    (arrived / name).symlink_to(outside)
    with pytest.raises(RuntimeError, match=f"{name} is not a plain folder"):
        targets.preview({"path": str(source), "target": "gpu"})
    with pytest.raises(RuntimeError, match=f"{name} is not a plain folder"):
        targets.send(source, "gpu", Ctx())
    assert (outside / "keep.txt").read_text() == "keep" and (arrived / name).is_symlink()


@posix
def test_a_protected_link_created_after_the_preview_is_not_deleted(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(targets.shutil, "which", lambda name: None)
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    inspect = targets._inspect

    def link_after_inspection(*args, **kwargs):
        result = inspect(*args, **kwargs)
        shutil.rmtree(arrived / "images", ignore_errors=True)
        (arrived / "images").symlink_to(outside)
        return result

    monkeypatch.setattr(targets, "_inspect", link_after_inspection)
    with pytest.raises(RuntimeError, match="tar over ssh failed"):
        targets.send(source, "gpu", Ctx())
    assert (arrived / "images").is_symlink() and arrived.is_dir()


@posix
def test_the_approval_notices_a_same_size_change_to_a_file_that_would_be_removed(tmp_path, remote):
    source = dataset(tmp_path)
    params = {"path": str(source), "target": "gpu"}
    targets.send(source, "gpu", Ctx())
    extra = remote / "in/demo/previous.txt"
    extra.write_text("first")
    plan = targets.preview(params)
    extra.write_text("other")  # same size, different content
    assert targets.preview(params)["approval"] != plan["approval"]
    with pytest.raises(RuntimeError, match="review the destination again"):
        targets.send(source, "gpu", Ctx(), plan["approval"])
    assert extra.read_text() == "other"


def test_a_linked_sidecar_is_refused_by_the_preview_and_the_transfer(tmp_path, monkeypatch):
    from armlab import transfer_files

    source = dataset(tmp_path)
    real = tmp_path / "elsewhere.json"
    real.write_text('{"recording_status": "in_progress"}')
    (source / "meta/armlab.json").unlink()
    (source / "meta/armlab.json").symlink_to(real)
    with pytest.raises(ValueError, match="meta/armlab.json is a link"):
        transfer_files.dataset_files(source)
    with pytest.raises(ValueError, match="meta/armlab.json is a link"):
        with transfer_files.stage_dataset(source):
            pass


@posix
def test_ssh_removes_only_files_in_the_confirmed_plan(tmp_path, remote):
    source = dataset(tmp_path)
    params = {"path": str(source), "target": "gpu"}
    assert targets.preview(params)["remove"] == []
    assert not (remote / "in").exists()
    targets.send(source, "gpu", Ctx())
    extra = remote / "in/demo/previous.txt"
    extra.write_text("first")
    plan = targets.preview(params)
    assert plan["remove"] == ["previous.txt"]
    assert "meta/info.json" in plan["replace"]
    extra.write_text("different size")
    with pytest.raises(RuntimeError, match="review the destination again"):
        targets.send(source, "gpu", Ctx(), plan["approval"])
    assert extra.read_text() == "different size"
    plan = targets.preview(params)
    targets.send(source, "gpu", Ctx(), plan["approval"])
    assert not extra.exists()


def test_legacy_layout_is_included_in_the_transfer(tmp_path):
    path = tmp_path / "legacy"
    files = (
        "meta/info.json",
        "meta/tasks.jsonl",
        "meta/episodes.jsonl",
        "meta/episodes_stats.jsonl",
        "data/chunk-000/episode-000000.parquet",
        "videos/chunk-000/observation.images.cam/episode-000000.mp4",
    )
    for name in files:
        file = path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{}")
    with targets.stage_dataset(path) as (staged, manifest):
        assert set(manifest) == set(files)
        assert all((staged / name).read_text() == "{}" for name in files)
    assert not staged.exists()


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
    monkeypatch.setattr(targets, "save_transfer_sidecar", lambda *args: None)
    commands = []
    copied = {}

    def copy(t, path, folder, files, ctx):
        commands.append(targets._tar_command(t, folder))
        copied.update(files)
        hashes = {e["path"]: e["sha256"] for e in manifest(path)}
        monkeypatch.setattr(targets, "remote_digests", lambda *args: (hashes, "sha256"))

    monkeypatch.setattr(targets, "_copy_with_tar", copy)
    monkeypatch.setattr(targets, "remote_files", lambda *args: copied)
    targets.send(dataset(tmp_path), "gpu", Ctx())
    (command,) = commands
    assert command[:-1] == ["ssh", *targets.SSH_OPTIONS, "--", "gpu"]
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
        (tmp_path / "targets.yaml").write_text("box: {ssh: [\n")
        assert client.get("/api/targets").json()["error"] == "targets.yaml contains invalid YAML"


# --- the install script against hostile or damaged input (it runs locally, in a temp "home") ---


def _tar_bytes(
    members: dict[str, bytes], *, manifest: bool = True, cut: int | None = None
) -> bytes:
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if manifest:
            listing = "".join(f"{len(data)} {name}\n" for name, data in members.items()).encode()
            info = tarfile.TarInfo(targets.MANIFEST)
            info.size = len(listing)
            archive.addfile(info, io.BytesIO(listing))
    data = buffer.getvalue()
    if cut is not None:  # end the stream right after the first ``cut`` members: no end blocks
        end = 0
        for index, member in enumerate(members.values()):
            if index == cut:
                break
            end += 512 + ((len(member) + 511) // 512) * 512
        return data[:end]
    return data


def _install(home, archive: bytes, remove=(), fingerprints=None, extra_env=None):
    t = targets.Target(ssh="me@gpu", datasets_dir="~/in")
    (home / "in").mkdir(exist_ok=True)  # send() creates it before the script runs
    script = targets._tar_command(t, "~/in/demo", tuple(remove), fingerprints)[-1]
    env = {**os.environ, "HOME": str(home), **(extra_env or {})}
    return subprocess.run(
        ["sh", "-c", script], input=archive, capture_output=True, env=env, cwd=home, timeout=30
    )


def _cksum(path) -> str:
    out = subprocess.run(["cksum", str(path)], capture_output=True, text=True).stdout.split()
    return f"{out[0]}:{out[1]}"


NEW_COPY = {"meta/info.json": b"{}", "data/a.parquet": b"rows"}


@posix
def test_install_refuses_a_removal_whose_content_changed_after_approval(tmp_path, remote):
    dest = remote / "in/demo"
    (dest / "meta").mkdir(parents=True)
    (dest / "notes.txt").write_text("old!")
    fingerprint = _cksum(dest / "notes.txt")
    (dest / "notes.txt").write_text("NEW!")  # same size, other content: the approval is stale
    done = _install(remote, _tar_bytes(NEW_COPY), ["notes.txt"], {"notes.txt": fingerprint})
    assert done.returncode != 0
    assert (dest / "notes.txt").read_text() == "NEW!"
    assert not (dest / "data").exists()  # the old copy is untouched


@posix
def test_install_removes_the_file_that_was_approved(tmp_path, remote):
    dest = remote / "in/demo"
    dest.mkdir(parents=True)
    (dest / "notes.txt").write_text("old!")
    done = _install(
        remote, _tar_bytes(NEW_COPY), ["notes.txt"], {"notes.txt": _cksum(dest / "notes.txt")}
    )
    assert done.returncode == 0, done.stderr
    assert not (dest / "notes.txt").exists() and (dest / "data/a.parquet").read_bytes() == b"rows"


@posix
def test_a_line_break_in_a_name_cannot_smuggle_a_file_past_the_approval(tmp_path, remote):
    dest = remote / "in/demo"
    (dest / "meta").mkdir(parents=True)
    (dest / "meta/x.txt").write_text("approved")
    hidden = dest / "zz\n." / "meta"
    hidden.mkdir(parents=True)
    (hidden / "x.txt").write_text("never approved")
    done = _install(
        remote, _tar_bytes(NEW_COPY), ["meta/x.txt"], {"meta/x.txt": _cksum(dest / "meta/x.txt")}
    )
    assert done.returncode != 0
    assert (hidden / "x.txt").read_text() == "never approved"


@posix
@pytest.mark.parametrize("cut", [0, 1])
def test_a_transfer_that_ended_early_never_goes_live(tmp_path, remote, cut):
    dest = remote / "in/demo"
    done = _install(remote, _tar_bytes(NEW_COPY, manifest=False, cut=cut))
    assert done.returncode != 0
    assert not dest.exists()  # a first send leaves nothing half-written
    assert not list((remote / "in").glob("demo.incoming.*"))


@posix
def test_a_transfer_that_ended_early_keeps_the_previous_copy(tmp_path, remote):
    dest = remote / "in/demo"
    dest.mkdir(parents=True)
    (dest / "old.txt").write_text("previous")
    fingerprint = {"old.txt": _cksum(dest / "old.txt")}
    done = _install(remote, _tar_bytes(NEW_COPY, manifest=False, cut=1), ["old.txt"], fingerprint)
    assert done.returncode != 0
    assert (dest / "old.txt").read_text() == "previous"


@posix
def test_a_file_that_is_shorter_than_its_listing_is_refused(tmp_path, remote):
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("data/a.parquet")
        info.size = 4
        archive.addfile(info, io.BytesIO(b"rows"))
        listing = b"9 data/a.parquet\n"
        info = tarfile.TarInfo(targets.MANIFEST)
        info.size = len(listing)
        archive.addfile(info, io.BytesIO(listing))
    done = _install(remote, buffer.getvalue())
    assert done.returncode != 0 and not (remote / "in/demo").exists()


@posix
def test_a_complete_transfer_installs_without_the_listing(tmp_path, remote):
    done = _install(remote, _tar_bytes(NEW_COPY))
    assert done.returncode == 0, done.stderr
    dest = remote / "in/demo"
    assert sorted(p.name for p in dest.rglob("*") if p.is_file()) == ["a.parquet", "info.json"]


@posix
def test_a_cleanup_failure_after_the_copy_is_live_is_not_a_failed_transfer(tmp_path, remote):
    dest = remote / "in/demo"
    (dest / "keep").mkdir(parents=True)
    (dest / "keep/old.txt").write_text("previous")
    fingerprints = {"keep/old.txt": _cksum(dest / "keep/old.txt")}
    bin_ = tmp_path / "shim"
    bin_.mkdir()
    rm = bin_ / "rm"
    rm.write_text('#!/bin/sh\ncase "$*" in "-rf "*incoming*) exit 1;; esac\nexec /bin/rm "$@"\n')
    rm.chmod(rm.stat().st_mode | stat.S_IXUSR)
    env = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
    done = _install(remote, _tar_bytes(NEW_COPY), ["keep/old.txt"], fingerprints, env)
    assert done.returncode == 0, done.stderr
    assert (dest / "data/a.parquet").exists()


def test_a_removal_without_its_approved_fingerprint_is_refused_before_anything_runs():
    t = targets.Target(ssh="me@gpu", datasets_dir="~/in")
    with pytest.raises(ValueError, match="fingerprint"):
        targets._tar_command(t, "~/in/demo", ("old.txt",), {})


def test_a_slow_destination_is_a_clear_error_not_a_crash(monkeypatch):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(targets.subprocess, "run", hang)
    t = targets.Target(ssh="me@gpu", datasets_dir="~/in")
    with pytest.raises(RuntimeError, match="no answer from me@gpu"):
        targets._ssh(t, "true", timeout=1)
    results = targets.check(t)
    assert results[0][1] is False and "no answer" in results[0][2]


@posix
@pytest.mark.parametrize(
    "mode", ["second-move-error", "term-before-second-move", "term-after-first-move"]
)
def test_rollback_returns_the_first_folder_after_a_partial_move(
    tmp_path, remote, monkeypatch, mode
):
    """Found by the mutation audit: a TERM right after the first protected folder moved made the
    cleanup delete it, because the install had not yet noted that it was moved."""
    monkeypatch.setattr(targets.shutil, "which", lambda _: None)
    source = dataset(tmp_path)
    targets.send(source, "gpu", Ctx())
    arrived = remote / "in/demo"
    _protected(arrived)
    (source / "meta/info.json").write_text("new")
    shims = {
        "second-move-error": 'case "$2" in */new/.repair-trash) exit 1;; esac',
        "term-before-second-move": (
            'case "$2" in */new/.repair-trash) kill -TERM "$PPID"; exit 0;; esac'
        ),
        "term-after-first-move": (
            'case "$2" in */new/images) /bin/mv "$@" || exit 1; kill -TERM "$PPID"; exit 0;; esac'
        ),
    }
    _fake_mv(tmp_path, shims[mode])
    with pytest.raises(RuntimeError, match="tar over ssh failed"):
        targets.send(source, "gpu", Ctx())
    assert (arrived / "meta/info.json").read_text() == "{}"  # the previous copy is back
    assert (arrived / "images/cam/frame-000000.png").read_text() == "made on the destination"
    assert (arrived / ".repair-trash/old/file.parquet").is_file()


def test_transfers_never_accept_an_unknown_or_changed_host_key():
    """A send can delete files at the destination: it must reach the approved machine, even if
    ~/.ssh/config relaxes host key checking for that host."""
    options = targets.SSH_OPTIONS
    assert "StrictHostKeyChecking=yes" in options and "BatchMode=yes" in options
    t = targets.Target(ssh="gpu", datasets_dir="~/in")
    command = targets._tar_command(t, "~/in/demo")
    assert command[command.index("gpu") - 1] == "--"

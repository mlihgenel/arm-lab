import hashlib
import json
import os
import shutil
import subprocess

import pytest

from armlab import targets
from tests.test_targets import Ctx, dataset, posix, remote  # noqa: F401

pytestmark = posix
INFO = "meta/info.json"


@pytest.fixture
def copied(tmp_path, remote):  # noqa: F811
    path = dataset(tmp_path)
    targets.send(path, "gpu", Ctx())
    return path, remote / "in/demo"


def history(path):
    return json.loads((path / "meta/armlab.json").read_text())["transfers"]


def test_preview_lists_changed_same_size_files_and_approval_covers_them(copied):
    path, dest = copied
    params = dict(path=str(path), target="gpu")
    before = targets.preview(params)
    (dest / INFO).write_text("ab")
    after = targets.preview(params)
    assert after["changed_same_size"] == [INFO]
    assert before["approval"] != after["approval"]
    (dest / INFO).write_text("cd")
    with pytest.raises(RuntimeError, match="review"):
        targets.send(path, "gpu", Ctx(), after["approval"])


@pytest.mark.parametrize("network", [True, False])
def test_failed_verification_keeps_previous_transfer_entry(copied, monkeypatch, network):
    path, dest = copied
    old = history(path)
    (path / INFO).write_text("[]")
    monkeypatch.setattr(targets.shutil, "which", lambda _: None)
    original = targets._copy_with_tar

    def copy(*args):
        original(*args)
        if network:

            def offline(*args, **kwargs):
                raise RuntimeError("offline")

            monkeypatch.setattr(targets, "_ssh", offline)
        else:
            (dest / INFO).write_text("ab")

    monkeypatch.setattr(targets, "_copy_with_tar", copy)
    with pytest.raises(RuntimeError, match="offline|content"):
        targets.send(path, "gpu", Ctx())
    assert history(path) == old


@pytest.mark.parametrize("tool", ["sha256sum", "shasum", "cksum"])
def test_sha256sum_missing_falls_back_to_shasum_then_cksum(tmp_path, monkeypatch, tool):
    binary = shutil.which(tool)
    if not binary:
        pytest.skip(tool)
    (tmp_path / tool).symlink_to(binary)
    (tmp_path / "sample").write_bytes(b"abc")
    calls = []

    def ssh(t, command, **kwargs):
        calls.append(command)
        return subprocess.run(
            ["/bin/sh", "-c", command],
            env={**os.environ, "PATH": str(tmp_path)},
            capture_output=True,
            text=True,
        )

    monkeypatch.setattr(targets, "_ssh", ssh)
    result, method = targets.remote_digests(targets.Target(ssh="fake"), str(tmp_path), ["sample"])
    assert len(calls) == 1
    assert method == ("cksum" if tool == "cksum" else "sha256")
    assert result["sample"] == (
        "1219131554" if tool == "cksum" else hashlib.sha256(b"abc").hexdigest()
    )


def test_cksum_verification_is_marked_weak(copied, monkeypatch):
    path, dest = copied

    def weak(t, folder, names):
        return {
            name: subprocess.check_output(["cksum", dest / name], text=True).split()[0]
            for name in names
        }, "cksum"

    monkeypatch.setattr(targets, "remote_digests", weak)
    targets.send(path, "gpu", Ctx())
    entry = history(path)[0]
    assert entry["method"] == "cksum" and entry["weak"] and entry["verified"]
    assert len(entry["digest"]) == 64


def test_read_only_ssh_history_survives(copied, monkeypatch):
    from armlab import dataset_revision

    path, dest = copied
    (path / "meta/armlab.json").unlink()
    plan = targets.preview(dict(path=str(path), target="gpu"))
    targets.send(path, "gpu", Ctx(), plan["approval"])
    assert dataset_revision.transfer_history(path)["transfers"][0]["verified"]
    assert not (path / "meta/armlab.json").exists()

"""Import from untrusted folders and repositories."""

import json
from types import SimpleNamespace

import pytest

from armlab import datasets_tools, recording, transfer_files
from armlab.jobs import Store, delete_episodes
from armlab.jobs.manager import JobManager


def link(path, target):
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def dataset(path, count=2):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq

    info = dict(
        codebase_version="v3.0",
        total_frames=count,
        total_episodes=count,
        fps=30,
        features={},
        data_path="data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
    )
    for prefix in ("meta/episodes", "data"):
        folder = path / prefix / "chunk-000"
        folder.mkdir(parents=True)
        rows = [
            {"episode_index": i, "length": 1, "data/chunk_index": 0, "data/file_index": 0}
            for i in range(count)
        ]
        pq.write_table(pa.Table.from_pylist(rows), folder / "file-000.parquet")
    (path / "meta/info.json").write_text(json.dumps(info))
    recording.write_sidecar(path, {"task": "lift", "hub": {"verified": True}})
    (path / "private.txt").write_text("ignore")
    return path


@pytest.fixture
def case(tmp_path):
    from armlab import dataset_import as imp

    src = dataset(tmp_path / "private-source")
    root = tmp_path / "out"
    ctx = SimpleNamespace(
        record={"id": "abc123456789"},
        progress=lambda *_: None,
        begin_commit=lambda: None,
        log=lambda *_: None,
    )

    def run():
        plan = imp.inspect(imp.Source("folder", path=src), root)
        return imp.run_folder(
            dict(path=str(src), write_root=str(root), name="lift", approval=plan["approval"]), ctx
        )

    return SimpleNamespace(src=src, root=root, dst=root / "lift", run=run, ctx=ctx, imp=imp)


def test_folder_import_leaves_the_original_untouched(case):
    def snapshot():
        return {
            f: (f.read_bytes(), f.stat().st_mtime_ns) for f in case.src.rglob("*") if f.is_file()
        }

    before = snapshot()
    case.run()
    assert snapshot() == before
    assert not (case.dst / "private.txt").exists()
    assert "hub" not in recording.read_sidecar(case.dst)


def test_import_is_listed_only_after_the_check(case):
    def check():
        assert recording.list_datasets(case.root, []) == []
        assert recording.read_sidecar(case.root / ".import-abc123456789")["validation"]["ok"]

    case.ctx.begin_commit = check
    case.run()
    assert recording.list_datasets(case.root, [])[0]["name"] == "lift"


def test_v2_dataset_is_refused_with_its_version(case):
    (case.src / "meta/info.json").write_text('{"codebase_version":"v2.1"}')
    with pytest.raises(ValueError, match="v2.1"):
        case.run()


def test_link_leaving_the_folder_is_refused(case, tmp_path):
    link(case.src / "data/link", tmp_path)
    with pytest.raises(ValueError, match="outside"):
        case.run()


def test_internal_link_becomes_a_file(case):
    (case.src / "stats").write_text("{}")
    link(case.src / "meta/stats.json", case.src / "stats")
    case.run()
    assert (case.dst / "meta/stats.json").read_text() == "{}"
    assert not (case.dst / "meta/stats.json").is_symlink()


def test_source_changed_during_copy_fails(case):
    def change(*_):
        (case.src / "meta/info.json").write_text("{}")

    case.ctx.progress = change
    with pytest.raises(ValueError, match="changed"):
        case.run()
    assert not list(case.root.iterdir())


def test_name_taken_meanwhile_does_not_overwrite(case):
    def claim():
        case.dst.mkdir()
        (case.dst / "keep").touch()

    case.ctx.begin_commit = claim
    with pytest.raises(OSError):
        case.run()
    assert [p.name for p in case.dst.iterdir()] == ["keep"]


def test_not_enough_space_is_refused_before_copying(case, monkeypatch):
    monkeypatch.setattr(recording, "free_bytes", lambda _: 1)
    with pytest.raises(ValueError, match="disk space"):
        case.run()
    assert not case.root.exists()


def test_damaged_dataset_is_reported_not_raised(case, monkeypatch):
    def fail(*a, **kw):
        raise KeyError("length")

    monkeypatch.setattr(datasets_tools, "validate", fail)
    with pytest.raises(ValueError, match="damaged"):
        case.run()
    assert not list(case.root.iterdir())


@pytest.fixture
def stopped(tmp_path):
    root = tmp_path / "write"
    manager = JobManager(Store(tmp_path / "jobs"), write_root=lambda: root)
    rec = manager.store.new("import_folder", "lift", {"write_root": str(root)})
    stage = root / (".import-" + rec["id"])
    stage.mkdir(parents=True)
    return manager, rec, stage


def test_cancel_leaves_no_staging_folder(stopped):
    manager, rec, stage = stopped
    manager.store.write(dict(rec, state="cancelled"))
    assert not manager.pause_if_idle()
    manager.poll()
    assert not stage.exists()


def test_crash_leaves_no_staging_folder(stopped):
    manager, rec, stage = stopped
    manager.store.write(dict(rec, state="running", pid=99999999))
    manager.poll()
    assert manager.store.get(rec["id"])["state"] == "lost"
    assert not stage.exists()


def test_cleanup_never_leaves_the_write_root(stopped, tmp_path):
    manager, rec, stage = stopped
    other = tmp_path / stage.name
    other.mkdir()
    rec["params"]["write_root"] = str(tmp_path)
    manager.store.write(dict(rec, state="cancelled"))
    manager.poll()
    assert other.exists() and stage.exists()
    stage.rmdir()
    link(stage, other)
    rec["params"]["write_root"] = str(stage.parent)
    manager.store.write(dict(rec, state="cancelled"))
    manager.poll()
    assert stage.is_symlink() and other.exists()


def test_imported_dataset_cannot_be_continued(case):
    case.run()
    assert recording.append_problem(case.dst, 30, {}) == "added datasets cannot be continued"
    assert recording.list_datasets(case.root, [])[0]["imported"]["source"] == "folder"


def test_episodes_of_an_imported_dataset_can_be_deleted(case, monkeypatch):
    case.run()
    monkeypatch.setattr(
        delete_episodes.lerobot_compat,
        "delete_episodes",
        lambda path, repo, episodes, target: dataset(target, 1),
    )
    result = delete_episodes.run(dict(path=str(case.dst), episodes=[0]), case.ctx)
    assert result["episodes"] == 1
    assert recording.read_sidecar(case.dst)["imported"]["source"] == "folder"


def test_the_source_is_kept_only_if_the_dataset_names_one(case):
    side = recording.read_sidecar(case.src)
    sim = {"scene_id": "s1", "mujoco": "3", "gripper_turn": 90}
    recording.write_sidecar(case.src, {**side, "source": "sim", "sim": sim})
    case.run()
    kept = recording.read_sidecar(case.dst)
    assert (kept["source"], kept["sim"]) == ("sim", sim)
    assert recording.list_datasets(case.root, [])[0]["source"] == "sim"


def test_no_source_is_made_up_for_a_dataset_without_one(case):
    case.run()
    side = recording.read_sidecar(case.dst)
    assert "source" not in side and "sim" not in side
    assert recording.list_datasets(case.root, [])[0]["source"] is None


def test_imported_mark_is_not_sent_to_the_hub(case):
    case.run()
    side = recording.read_sidecar(case.dst)
    assert "imported" in side
    assert "imported" not in json.loads(transfer_files.sidecar_payload(side))


def test_source_path_is_not_stored(case):
    result = case.run()
    side = recording.read_sidecar(case.dst)
    assert side["task"] == "lift"
    assert str(case.src) not in json.dumps([side, result])


def test_wrong_folder_does_not_trigger_inventory(case, monkeypatch):
    monkeypatch.setattr(case.imp, "_inventory", lambda *_: pytest.fail("walked tree"))
    with pytest.raises(ValueError, match="meta/info"):
        case.imp.inspect(case.imp.Source("folder", case.src / "data"), case.root)


def test_private_trees_are_not_walked(case):
    (case.src / ".git").mkdir()
    link(case.src / ".git/link", case.src.parent)
    assert case.imp.inspect(case.imp.Source("folder", case.src), case.root)["skipped"] == 2


def test_read_root_is_already_listed(case):
    with pytest.raises(ValueError, match="already"):
        case.imp.inspect(
            case.imp.Source("folder", case.src), case.root, read_roots=[case.src.parent]
        )
    with pytest.raises(ValueError, match="already"):
        case.imp.run_folder(
            dict(path=str(case.src), write_root=str(case.root)),
            case.ctx,
            read_roots=[case.src.parent],
        )


def test_task_preview_is_bounded(case, monkeypatch):
    monkeypatch.setattr(case.imp, "_tasks", lambda _: [22, "x" * 300])
    assert case.imp.inspect(case.imp.Source("folder", case.src), case.root)["tasks"] == ["x" * 200]


@pytest.fixture
def remote(case, monkeypatch, tmp_path):
    import hashlib
    import shutil
    import socket

    hf = pytest.importorskip("huggingface_hub")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("network access"))
    sha = "a" * 40
    files = [p.relative_to(case.src).as_posix() for p in case.src.rglob("*") if p.is_file()]

    def details(*args, **kw):
        return SimpleNamespace(
            sha=sha,
            private=True,
            card_data={"license": "mit"},
            siblings=[
                SimpleNamespace(rfilename=name, size=(case.src / name).stat().st_size)
                for name in files
            ],
        )

    def tree(*args, **kw):
        assert kw["revision"] == sha
        return [
            SimpleNamespace(
                path=name,
                size=(case.src / name).stat().st_size,
                lfs={"sha256": hashlib.sha256((case.src / name).read_bytes()).hexdigest()},
            )
            for name in files
        ]

    api = SimpleNamespace(dataset_info=details, list_repo_tree=tree)
    monkeypatch.setattr(hf, "HfApi", lambda: api)
    monkeypatch.setattr(hf, "hf_hub_download", lambda *a, **kw: str(case.src / kw["filename"]))

    def download(**kw):
        assert kw["revision"] == sha and kw["repo_type"] == "dataset"
        for name in kw["allow_patterns"]:
            dst = kw["local_dir"] / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(case.src / name, dst)
        (kw["local_dir"] / ".cache").mkdir()

    monkeypatch.setattr(hf, "snapshot_download", download)
    from armlab.jobs import import_hub

    monkeypatch.setattr(
        import_hub,
        "_download",
        lambda ctx, stage, repo, sha, sizes: import_hub.snapshot(stage, repo, sha, list(sizes)),
    )
    source = case.imp.Source("hub", repo_id="me/demo")

    def run():
        plan = case.imp.inspect(source, case.root)
        return case.imp.run_hub(
            dict(
                repo_id="me/demo",
                revision=plan["revision"],
                approval=plan["approval"],
                name="lift",
                write_root=str(case.root),
            ),
            case.ctx,
        )

    return SimpleNamespace(run=run, api=api, files=files, sha=sha, source=source)


def test_download_is_pinned_to_the_previewed_commit(case, remote):
    remote.run()
    assert not (case.dst / ".cache").exists()
    assert recording.read_sidecar(case.dst)["imported"]["revision"] == remote.sha


def test_verified_import_trains_without_upload(case, remote):
    from armlab import dataset_revision, trainruns

    remote.run()
    assert trainruns._uploaded(case.dst) == ("me/demo", remote.sha)
    assert dataset_revision.quick_status(case.dst) == "uploaded"


def test_extra_remote_files_need_an_upload(case, remote):
    (case.src / "meta/other.txt").touch()
    remote.files.append("meta/other.txt")
    remote.run()
    assert "hub" not in recording.read_sidecar(case.dst)


def test_private_repository_without_login_says_sign_in(case, remote):
    def denied(*args, **kwargs):
        error = RuntimeError()
        error.response = SimpleNamespace(status_code=401)
        raise error

    remote.api.dataset_info = denied
    with pytest.raises(ValueError, match="Sign in"):
        case.imp.inspect(remote.source, case.root)


def test_unknown_license_is_not_written_as_apache(case):
    from armlab import hub

    case.run()
    assert hub.card_license(case.dst, "apache-2.0") is None
    assert hub.card_license(case.src, "apache-2.0") == "apache-2.0"


def test_hub_silence_gives_up(case, remote, monkeypatch):
    import time

    from armlab import hub

    monkeypatch.setattr(hub, "HUB_TIMEOUT_S", 0.02)
    remote.api.dataset_info = lambda *a, **kw: time.sleep(0.2)
    with pytest.raises(ValueError, match="timed out"):
        case.imp.inspect(remote.source, case.root)


def test_recorded_card_is_byte_identical_and_unknown_license_is_absent(case):
    pytest.importorskip("lerobot")
    from lerobot.datasets.lerobot_dataset import create_lerobot_dataset_card

    from armlab import hub

    def render(value):
        return str(create_lerobot_dataset_card(license=value, repo_id="me/demo")).encode()

    assert render(hub.card_license(case.src, "apache-2.0")) == render("apache-2.0")
    case.run()
    assert b"license:" not in render(hub.card_license(case.dst, "apache-2.0"))


def test_download_silence_stops_the_writer(tmp_path, monkeypatch):
    import io
    import subprocess
    from contextlib import nullcontext

    from armlab.jobs import import_hub

    child = SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None, killed=False)

    def wait(timeout=None):
        if timeout:
            raise subprocess.TimeoutExpired("download", timeout)

    child.wait = wait
    child.kill = lambda: setattr(child, "killed", True)
    ctx = SimpleNamespace(child=lambda *a, **kw: nullcontext(child), progress=lambda *a: None)
    monkeypatch.setattr(import_hub, "IDLE_SECONDS", -1)
    with pytest.raises(ValueError, match="timed out"):
        import_hub._download(ctx, tmp_path, "me/demo", "a" * 40, {"meta/info.json": 123})
    assert child.killed


def test_real_lerobot_recording_can_be_imported(tmp_path, monkeypatch):
    pytest.importorskip("lerobot")
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    from armlab import dataset_import as imp
    from tests.test_hub import dataset as record

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    src = record(tmp_path)
    root = tmp_path / "out"
    plan = imp.inspect(imp.Source("folder", src), root)
    ctx = SimpleNamespace(
        record={"id": "abc123456789"}, progress=lambda *_: None, begin_commit=lambda: None
    )
    imp.run_folder(
        dict(name="lift", path=str(src), write_root=str(root), approval=plan["approval"]), ctx
    )
    assert LeRobotDataset("local/lift", root=root / "lift").num_episodes == 1


def test_explicit_license_takes_precedence(case):
    from armlab import hub

    case.run()
    assert hub.card_license(case.dst, "mit", explicit=True) == "mit"


def test_metadata_size_error_is_specific(remote, case):
    original = remote.api.dataset_info

    def huge(*args, **kwargs):
        metadata = original(*args, **kwargs)
        for row in metadata.siblings:
            row.size = 20 * 1024**2
        return metadata

    remote.api.dataset_info = huge
    with pytest.raises(ValueError, match="Metadata too large"):
        case.imp.inspect(remote.source, case.root)


def test_downloader_disables_xet_for_byte_progress(tmp_path):
    from armlab.jobs import import_hub

    def launch(*args, **kwargs):
        assert kwargs.get("env", {}).get("HF_HUB_DISABLE_XET") == "1"
        raise InterruptedError

    with pytest.raises(InterruptedError):
        import_hub._download(SimpleNamespace(child=launch), tmp_path, "me/demo", "a" * 40, {})


def test_dataset_import_command_asks_first(case, monkeypatch, capsys):
    from armlab.cli import dataset as cli
    from armlab.cli import main

    monkeypatch.setattr(
        cli,
        "_device",
        lambda _: SimpleNamespace(
            datasets=SimpleNamespace(write_root=str(case.root), read_roots=[])
        ),
    )
    monkeypatch.setattr(cli, "_recording_path", lambda _: None)
    args = ["dataset", "import", str(case.src), "--name", "lift"]
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    assert main(args) == 0
    assert not case.dst.exists()
    assert "2 episodes" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert main(args) == 0
    assert case.dst.exists()
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("unexpected prompt"))
    assert main([*args[:-1], "second", "--yes"]) == 0
    assert (case.root / "second").exists()

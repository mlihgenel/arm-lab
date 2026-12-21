import json
from types import SimpleNamespace

import pytest

from armlab import hub
from armlab.dataset_revision import local_status
from armlab.recording import read_sidecar
from tests.test_hub import Ctx, dataset, fake_hub  # noqa: F401


@pytest.fixture
def upload(tmp_path, fake_hub):  # noqa: F811
    path = dataset(tmp_path)
    return path, dict(path=str(path), repo_id="me/demo"), fake_hub


def test_upload_records_commit_oid_as_data_revision(upload):
    path, params, calls = upload
    ctx = Ctx()
    result = hub.run(params, ctx)
    record = read_sidecar(path)["hub"]
    assert record["revision"] == result["revision"] == "a" * 40
    assert record["verified"] and record["files"] == len(calls["files"])
    assert local_status(path) == "uploaded"
    assert "hf_secret123456789" not in str((record, ctx.lines, result))
    calls["existing"] = SimpleNamespace(sha="b" * 40, private=True)
    assert hub.remote_status(path)["state"] == "hub_verified"


@pytest.mark.parametrize("fault", ["fail", "delta"])
def test_failed_upload_keeps_previous_good_record(upload, fault):
    path, params, calls = upload
    hub.run(params, Ctx())
    old = read_sidecar(path)["hub"]
    calls[fault] = 1
    with pytest.raises(RuntimeError) as error:
        hub.run(params, Ctx())
    assert "hf_secret" not in str(error.value)
    assert read_sidecar(path)["hub"] == old


def test_account_change_invalidates_approval(upload):
    path, params, calls = upload
    plan = hub.preview(params)
    calls["user"] = "other"
    with pytest.raises(RuntimeError, match="review"):
        hub.run(dict(params, approval=plan["approval"]), Ctx())
    assert not calls["files"]


def test_verify_remote_detects_size_mismatch_and_lfs():
    entries = [dict(path="data/a", bytes=3, sha256="a" * 64)]
    tree = [SimpleNamespace(path="data/a", size=3, lfs={"sha256": "b" * 64})]
    api = SimpleNamespace(list_repo_tree=lambda *a, **k: tree)
    assert hub.verify_remote(api, "me/demo", "a" * 40, entries)
    tree[0].lfs = None
    assert not hub.verify_remote(api, "me/demo", "a" * 40, entries)
    tree[0].size = 2
    assert hub.verify_remote(api, "me/demo", "a" * 40, entries)
    tree.clear()
    assert hub.verify_remote(api, "me/demo", "a" * 40, entries)


@pytest.mark.parametrize(
    "fault,state",
    [
        ("logout", "no_login"),
        ("offline", "unreachable"),
        ("changed", "hub_differs"),
        ("public", "hub_differs"),
        ("missing", "hub_differs"),
    ],
)
def test_remote_status(tmp_path, fault, state):
    (tmp_path / "meta").mkdir()
    side = tmp_path / "meta/armlab.json"
    side.write_text(
        json.dumps({"hub": dict(repo_id="me/demo", revision="a" * 40, verified=True, private=True)})
    )

    class Api:
        def whoami(self):
            if fault == "offline":
                raise OSError("hf_secret123456789")
            return {"name": None if fault == "logout" else "me"}

        def repo_info(self, *args, **kwargs):
            if fault == "missing":
                raise FileNotFoundError()
            return SimpleNamespace(
                sha=("c" if fault == "changed" else "a") * 40, private=fault != "public"
            )

    result = hub.remote_status(tmp_path, api=Api())
    assert result["state"] == state and result["checked_at"]
    assert "hf_secret" not in str(result)


def test_preview_checks_previous_upload_and_saves_check(upload):
    path, params, calls = upload
    hub.run(params, Ctx())
    calls["existing"] = SimpleNamespace(sha="c" * 40, private=True)
    plan = hub.preview(params)
    assert plan["remote_status"]["state"] == "hub_differs"
    assert read_sidecar(path)["hub"]["last_check"] == plan["remote_status"]


def test_cli_hub_reports_verified_revision(monkeypatch, tmp_path, capsys):
    from armlab.cli import main

    (tmp_path / "meta").mkdir()
    monkeypatch.setattr(
        hub, "run", lambda *a: dict(url="example", revision="a" * 40, verified=True)
    )
    assert main(["send", str(tmp_path), "--device", "mock", "--hub", "--repo-id", "me/demo"]) == 0
    output = capsys.readouterr().out
    assert "a" * 40 in output and "verified=True" in output


@pytest.mark.parametrize("missing", [False, True])
def test_hub_record_falls_back_to_state_dir_when_read_only(upload, monkeypatch, missing):
    path, params, calls = upload
    side = path / "meta/armlab.json"
    if missing:
        side.unlink()
    else:
        monkeypatch.setattr(hub, "writable_sidecar", lambda p: False)
    before = read_sidecar(path)
    hub.run(params, Ctx())
    assert read_sidecar(path) == before
    assert local_status(path) == "uploaded"
    calls["existing"] = SimpleNamespace(sha="b" * 40, private=True)
    assert hub.remote_status(path)["state"] == "hub_verified"
    assert read_sidecar(path) == before


def test_no_upload_is_unverified(tmp_path):
    assert hub.remote_status(tmp_path, api=object())["state"] == "unverified"


def test_preview_and_run_save_hash_cache(upload, monkeypatch):
    from armlab import dataset_revision as rev
    from armlab import paths

    path, params, calls = upload
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(path.parent / "state"))
    hub.preview(params)
    cache = paths.state_dir() / "hash-cache.json"
    assert str(path / "meta/info.json") in json.loads(cache.read_text())
    original = rev._hash_file
    hashed = []

    def count(p, advance):
        hashed.append(p)
        return original(p, advance)

    monkeypatch.setattr(rev, "_hash_file", count)
    hub.preview(params)
    assert not hashed
    cache.unlink()
    hub.run(params, Ctx())
    assert str(path / "meta/info.json") in json.loads(cache.read_text())


def test_preview_shows_account_and_actual_visibility(upload):
    _, params, calls = upload
    calls["existing"] = SimpleNamespace(sha="c" * 40, private=True)
    plan = hub.preview(dict(params, private=False))
    assert plan["account"] == "me" and plan["visibility"] == "private"
    calls["existing"].private = False
    with pytest.raises(RuntimeError, match="public"):
        hub.preview(params)


def test_upload_record_keeps_the_episode_count(upload):
    path, params, calls = upload
    hub.run(params, Ctx())
    side = read_sidecar(path)
    assert side["hub"]["episodes"] == side["episodes_saved"] > 0


def test_a_silent_network_does_not_hold_the_dataset(tmp_path, monkeypatch):
    """The Hub client has no time limit of its own: a dropped connection must not lock anything."""
    import threading

    from armlab.jobs import lock_dataset

    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(hub, "HUB_TIMEOUT_S", 0.1)
    path = tmp_path / "demo"
    (path / "meta").mkdir(parents=True)
    record = dict(revision="a" * 40, verified=True, repo_id="me/demo", private=True)
    (path / "meta/armlab.json").write_text(json.dumps({"hub": record}))
    release = threading.Event()
    api = SimpleNamespace(whoami=lambda: release.wait(5) and {"name": "me"})
    done = []
    asking = threading.Thread(target=lambda: done.append(hub.remote_status(path, api=api)))
    asking.start()
    asking.join(2)
    try:
        assert done and done[0]["state"] == "unreachable"
        with lock_dataset(path):
            pass
    finally:
        release.set()
        asking.join(5)


def test_account_and_preview_give_up_on_a_silent_network(monkeypatch):
    import threading
    import time

    hf = pytest.importorskip("huggingface_hub")
    monkeypatch.setattr(hub, "HUB_TIMEOUT_S", 0.1)
    monkeypatch.setattr(hf, "get_token", lambda: "hf_secret123456789")
    release = threading.Event()

    class Api:
        def whoami(self):
            release.wait(3)
            return {"name": "me"}

        def repo_info(self, *args, **kwargs):
            release.wait(3)

    monkeypatch.setattr(hf, "HfApi", Api)
    start = time.monotonic()
    try:
        assert hub.account()["state"] == "unreachable"
        with pytest.raises(RuntimeError, match="Hub request failed"):
            hub._inspect(Api(), "me/demo", True, [])
        assert time.monotonic() - start < 2
    finally:
        release.set()

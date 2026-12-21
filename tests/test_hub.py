"""Hugging Face upload with the Hub faked: nothing here talks to the network."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from armlab import hub
from armlab.cli import main


class Ctx:
    def __init__(self):
        self.lines = []

    def progress(self, fraction, phase):
        self.lines.append(phase)

    def log(self, line):
        self.lines.append(line)


@pytest.mark.parametrize("repo_id", ["me/demo", "my-org/so101.v2"])
def test_a_good_request(repo_id):
    assert hub.check_request(repo_id, True, "apache-2.0") == (repo_id, True, "apache-2.0")


@pytest.mark.parametrize(
    ("repo_id", "private", "license_"),
    [
        ("demo", True, "mit"),
        ("a/b/c", True, "mit"),
        ("../x/y", True, "mit"),
        ("me/de mo", True, "mit"),
        (None, True, "mit"),
        ("me/demo", "yes", "mit"),
        ("me/demo", True, "rm -rf"),
    ],
)
def test_bad_requests(repo_id, private, license_):
    with pytest.raises(ValueError):
        hub.check_request(repo_id, private, license_)


@pytest.fixture
def fake_hub(monkeypatch):
    """Records what would be uploaded."""
    hf = pytest.importorskip("huggingface_hub")
    pytest.importorskip("lerobot")
    from huggingface_hub.errors import RepositoryNotFoundError
    from huggingface_hub.utils import filter_repo_objects
    from lerobot.datasets import lerobot_dataset

    calls: dict = {
        "existing": None,
        "files": [],
        "sidecar": None,
        "card": False,
        "created": None,
        "remote": {"README.md"},
    }

    class Api:
        def whoami(self):
            return {"name": calls.get("user", "me"), "auth": {"token": "hf_secret123456789"}}

        def list_repo_tree(self, repo_id, repo_type, revision, recursive):
            assert recursive and revision == "a" * 40
            return calls["tree"]

        def repo_info(self, repo_id, repo_type):
            if calls["existing"] is None:
                response = type("R", (), {"status_code": 404, "headers": {}, "request": None})()
                raise RepositoryNotFoundError("missing", response=response)
            return calls["existing"]

        def create_repo(self, repo_id, private, repo_type, exist_ok):
            calls["created"] = (repo_id, private, repo_type)

        def list_repo_files(self, repo_id, repo_type, revision):
            return sorted(calls["remote"])

        def upload_folder(self, folder_path, allow_patterns, **kwargs):
            calls["remote"].difference_update(kwargs["delete_patterns"] or [])
            every = [
                p.relative_to(folder_path).as_posix() for p in folder_path.rglob("*") if p.is_file()
            ]
            calls["files"] = sorted(filter_repo_objects(every, allow_patterns=allow_patterns))
            sidecar = folder_path / "meta/armlab.json"
            if sidecar.is_file():
                calls["sidecar"] = json.loads(sidecar.read_text())
            calls["remote"].update(calls["files"])
            calls["tree"] = [
                SimpleNamespace(
                    path=f, size=(folder_path / f).stat().st_size + calls.get("delta", 0)
                )
                for f in calls["files"]
            ]
            if calls.get("fail"):
                raise OSError("hf_secret123456789")
            return SimpleNamespace(oid="a" * 40)

        def delete_tag(self, *args, **kwargs):
            pass

        def create_tag(self, *args, **kwargs):
            pass

    class Card:
        def push_to_hub(self, **kwargs):
            calls["card"] = True
            return SimpleNamespace(oid="b" * 40)

    # never the login of the computer running the tests
    monkeypatch.setattr(hf, "get_token", lambda: "hf_secret123456789")
    monkeypatch.setattr(hf, "HfApi", Api)
    monkeypatch.setattr(lerobot_dataset, "HfApi", Api)
    monkeypatch.setattr(lerobot_dataset, "create_lerobot_dataset_card", lambda **kw: Card())
    return calls


def dataset(tmp_path):
    from tests.test_lerobot_durability import make_backend, record, set_saved

    path = tmp_path / "durable"
    backend = make_backend(path)
    record(backend, 0)
    backend.save_episode()
    backend.close()
    set_saved(path, 1)
    (path / ".repair-trash" / "meta").mkdir(parents=True)
    (path / ".repair-trash" / "meta" / "info.json").write_text("{}")
    return path


def test_upload_sends_only_the_dataset(tmp_path, fake_hub):
    path = dataset(tmp_path)
    (path / "meta" / "credentials.txt").write_text("local only")
    sidecar = path / "meta/armlab.json"
    sidecar.write_text(json.dumps({**json.loads(sidecar.read_text()), "hub": {"url": "/local"}}))
    result = hub.run({"path": str(path), "repo_id": "me/demo", "private": True}, Ctx())
    assert result == {
        "verified": True,
        "revision": "a" * 40,
        "repo_id": "me/demo",
        "url": "https://huggingface.co/datasets/me/demo",
    }
    assert fake_hub["created"] == ("me/demo", True, "dataset") and fake_hub["card"]
    tops = {f.split("/")[0] for f in fake_hub["files"]}
    assert tops == {"meta", "data", "videos"}
    assert "meta/info.json" in fake_hub["files"] and "meta/armlab.json" in fake_hub["files"]
    assert "meta/credentials.txt" not in fake_hub["files"]
    assert "hub" not in fake_hub["sidecar"]
    assert fake_hub["remote"] == {*fake_hub["files"], "README.md"}
    side = json.loads((path / "meta/armlab.json").read_text())
    assert side["hub"]["repo_id"] == "me/demo" and side["hub"]["private"] is True


def test_a_private_upload_never_goes_into_a_public_repository(tmp_path, fake_hub):
    path = dataset(tmp_path)
    fake_hub["existing"] = type("Info", (), {"private": False})()
    with pytest.raises(RuntimeError, match="is public"):
        hub.run({"path": str(path), "repo_id": "me/demo", "private": True}, Ctx())
    assert not fake_hub["files"]


def test_upload_preserves_surplus_files_at_an_existing_destination(tmp_path, fake_hub):
    path = dataset(tmp_path)
    fake_hub["existing"] = type("Info", (), {"private": True, "sha": "revision-before"})()
    fake_hub["remote"].add("videos/previous.mp4")
    with pytest.raises(RuntimeError, match="would be removed.*videos/previous.mp4"):
        hub.run({"path": str(path), "repo_id": "me/demo"}, Ctx())
    assert not fake_hub["files"] and fake_hub["created"] is None
    assert fake_hub["remote"] == {"README.md", "videos/previous.mp4"}

    params = {"path": str(path), "repo_id": "me/demo"}
    plan = hub.preview(params)
    assert plan["remove"] == ["videos/previous.mp4"]
    assert "meta/info.json" in plan["files"]
    fake_hub["existing"].sha = "revision-changed"
    with pytest.raises(RuntimeError, match="review the destination again"):
        hub.run({**params, "approval": plan["approval"]}, Ctx())
    assert fake_hub["remote"] == {"README.md", "videos/previous.mp4"}
    current = hub.preview(params)
    hub.run({**params, "approval": current["approval"]}, Ctx())
    assert "videos/previous.mp4" not in fake_hub["remote"]


def test_an_unfinished_dataset_is_not_uploaded(tmp_path, fake_hub):
    path = dataset(tmp_path)
    side = json.loads((path / "meta/armlab.json").read_text())
    side["recording_status"] = "in_progress"
    (path / "meta/armlab.json").write_text(json.dumps(side))
    with pytest.raises(RuntimeError, match="not completed"):
        hub.run({"path": str(path), "repo_id": "me/demo"}, Ctx())
    assert not fake_hub["files"] and fake_hub["created"] is None


def test_send_command_needs_a_destination_and_a_login(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "demo" / "meta").mkdir(parents=True)
    with pytest.raises(SystemExit):  # --hub or --to
        main(["send", str(tmp_path / "demo")])
    monkeypatch.setattr(hub, "identity", lambda: {"user": None, "reason": "not logged in"})
    assert main(["send", str(tmp_path / "demo"), "--hub", "--device", "mock"]) == 2
    assert "not logged in" in capsys.readouterr().err


def test_an_older_dataset_without_a_sidecar_is_uploaded_untouched(tmp_path, fake_hub):
    path = dataset(tmp_path)
    (path / "meta/armlab.json").unlink()
    before = sorted(f.relative_to(path).as_posix() for f in path.rglob("*"))
    hub.run({"path": str(path), "repo_id": "me/old"}, Ctx())
    assert "meta/info.json" in fake_hub["files"]
    assert sorted(f.relative_to(path).as_posix() for f in path.rglob("*")) == before


def test_read_only_sidecar_keeps_a_successful_upload(tmp_path, fake_hub, monkeypatch):
    def read_only(*args):
        raise PermissionError("read-only dataset")

    monkeypatch.setattr(hub, "update_sidecar", read_only)
    path = dataset(tmp_path)
    ctx = Ctx()
    assert hub.run({"path": str(path), "repo_id": "me/demo"}, ctx)["repo_id"] == "me/demo"
    assert "read-only dataset" in ctx.lines[-1]


@pytest.mark.parametrize(
    "code,state",
    [(200, "signed_in"), (401, "denied"), (403, "denied"), (500, "unreachable"), (0, "no_login")],
)
def test_account_never_contains_token(monkeypatch, code, state):
    hf = pytest.importorskip("huggingface_hub")
    secret = "hf_private123456789"
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    monkeypatch.setattr(hf, "get_token", lambda: secret if code else None)

    class Api:
        def whoami(self):
            if code != 200:
                error = OSError(secret)
                error.response = SimpleNamespace(status_code=code)
                raise error
            return dict(name="me", orgs=[dict(name="lab")], auth=secret)

    monkeypatch.setattr(hf, "HfApi", Api)
    result = hub.account()
    assert result["state"] == state and secret not in str(result)
    assert result["computer"] and result["checked_at"]
    if code == 200:
        assert result["user"] == "me" and result["orgs"] == ["lab"]
        assert result["token_source"] == "saved"
        monkeypatch.setenv("HF_TOKEN", secret)
        result = hub.account()
        assert result["token_source"] == "environment" and secret not in str(result)

"""Import routes share panel authority and never expose job parameters."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab.jobs import Store
from armlab.jobs.manager import JobManager
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from armlab.worker import Worker
from tests.test_dataset_import import dataset, link
from tests.test_panel_sessions import ORIGIN, issue, tab
from tests.test_web_app import FakeWorker


@pytest.fixture
def api(tmp_path, monkeypatch):
    # Windows normally allows the entire drive. Use the same isolated boundary on all hosts.
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("armlab.dataset_import.allowed_roots", lambda device: [tmp_path.resolve()])
    worker = FakeWorker()
    worker.device = SimpleNamespace(
        datasets=SimpleNamespace(write_root=str(tmp_path / "out"), read_roots=[])
    )
    worker.job_params = Worker.job_params.__get__(worker)
    jobs = JobManager(Store(tmp_path / "jobs"))
    monkeypatch.setattr(jobs, "_spawn", lambda *_: None)
    with TestClient(create_app(worker, sessions=None, jobs=jobs), base_url=ORIGIN) as client:
        yield client


def test_viewer_cannot_browse_folders(tmp_path):
    sessions = PanelSessions()
    jobs = JobManager(Store(tmp_path / "jobs"))
    with TestClient(
        create_app(FakeWorker(), sessions=sessions, jobs=jobs), base_url=ORIGIN
    ) as client:
        viewer = tab(client, issue(client, sessions))
        for route in ("/api/import/folders", "/api/import/preview", "/api/import"):
            assert client.post(route, headers=viewer, json={}).status_code == 403


def test_browse_outside_the_roots_is_refused(api, tmp_path):
    link(tmp_path / "escape", tmp_path.parent)
    for path in (tmp_path / "..", tmp_path / "escape", Path("/etc")):
        for endpoint in ("folders", "preview"):
            body = {"path": str(path)}
            if endpoint == "preview":
                body["source"] = "folder"
            assert api.post("/api/import/" + endpoint, json=body).status_code == 403


def test_browse_returns_no_file_names(api, tmp_path):
    (tmp_path / "secret.txt").touch()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "folder/meta").mkdir(parents=True)
    (tmp_path / "folder/meta/info.json").touch()
    response = api.post("/api/import/folders", json={})
    assert response.status_code == 200
    assert "secret.txt" not in response.text and ".hidden" not in response.text
    assert {"name": "folder", "path": str(tmp_path / "folder"), "dataset": True} in response.json()[
        "folders"
    ]


def test_permission_error_is_explained(api, monkeypatch):
    def deny(*args):
        raise PermissionError

    monkeypatch.setattr(Path, "iterdir", deny)
    response = api.post("/api/import/folders", json={})
    assert response.status_code == 403 and "folder" in response.json()["error"]


def test_import_needs_the_reviewed_source(api, tmp_path):
    src = dataset(tmp_path / "source")
    body = dict(source="folder", path=str(src))
    preview = api.post("/api/import/preview", json=body)
    assert preview.status_code == 200
    request = dict(body, name="lift", approval=preview.json()["plan"]["approval"])
    (src / "meta/stats.json").write_text("{}")
    reply = api.post("/api/import", json=request)
    assert reply.status_code == 409 and reply.json()["review"]
    assert api.get("/api/jobs").json()["jobs"] == []


def test_job_response_hides_source_path(api, tmp_path):
    src = dataset(tmp_path / "private-location")
    body = dict(source="folder", path=str(src))
    plan = api.post("/api/import/preview", json=body).json()["plan"]
    response = api.post("/api/import", json=dict(body, name="lift", approval=plan["approval"]))
    assert response.status_code == 202
    jobs = api.get("/api/jobs")
    assert jobs.json()["jobs"][0]["kind"] == "import_folder"
    assert str(src) not in response.text + jobs.text


def test_jobs_endpoint_does_not_start_an_import(api):
    for kind in ("import_folder", "import_hub"):
        assert api.post("/api/jobs", json=dict(kind=kind, dataset="lift")).status_code == 400


def test_root_refusal_is_not_a_system_permission(api, tmp_path):
    response = api.post("/api/import/folders", json={"path": str(tmp_path.parent)})
    assert (
        response.json()["error"] == "Choose a folder in your home folder or on a connected drive."
    )


def test_preview_does_not_hold_runtime(api, tmp_path, monkeypatch):
    from armlab import dataset_import
    from armlab.agent.runtime import AgentRuntime

    runtime = []
    original = AgentRuntime.operation

    def track(self, **kw):
        runtime.append(self)
        return original(self, **kw)

    monkeypatch.setattr(AgentRuntime, "operation", track)

    def inspect(*args, **kwargs):
        assert runtime[-1]._operations == 0
        return {"approval": "b" * 64}

    monkeypatch.setattr(dataset_import, "inspect", inspect)
    assert (
        api.post("/api/import/preview", json=dict(source="folder", path=str(tmp_path))).status_code
        == 200
    )


def test_hub_preview_pins_the_job_to_the_reviewed_commit(api, monkeypatch):
    from armlab import dataset_import

    commits = []

    def inspect(source, *args, **kwargs):
        assert source.repo_id == "me/demo"
        commits.append(source.revision)
        return dict(revision="a" * 40, approval="b" * 64, problems=[])

    monkeypatch.setattr(dataset_import, "inspect", inspect)
    body = dict(source="hub", repo_id="https://huggingface.co/datasets/me/demo/tree/main")
    assert api.post("/api/import/preview", json=dict(body, token="rejected")).status_code == 400
    response = api.post("/api/import/preview", json=body)
    assert response.status_code == 200
    request = dict(body, name="lift", approval=response.json()["plan"]["approval"])
    assert api.post("/api/import", json=dict(request, approval="x")).status_code == 409
    assert api.post("/api/import", json=request).status_code == 202
    assert commits == ["main", "a" * 40]
    assert api.get("/api/jobs").json()["jobs"][0]["kind"] == "import_hub"


def test_folder_limit_and_parent(api, tmp_path):
    for number in range(501):
        (tmp_path / str(number)).mkdir()
    result = api.post("/api/import/folders", json={}).json()
    assert len(result["folders"]) == 500
    assert result["truncated"] and result["parent"] is None


def test_device_roots_and_home_are_allowed(tmp_path, monkeypatch):
    from armlab.dataset_import import allowed_roots

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    device = SimpleNamespace(
        datasets=SimpleNamespace(write_root=tmp_path / "out", read_roots=[tmp_path / "old"])
    )
    roots = allowed_roots(device)
    assert {tmp_path.resolve(), (tmp_path / "out").resolve(), (tmp_path / "old").resolve()} <= set(
        roots
    )

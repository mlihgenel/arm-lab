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


# ------------------------------------------------------------------ panel import UI


_PLAN = """
const samplePlan = (more = {}) => ({
  name: "pick_cube", name_free: true, episodes: 10, frames: 6000, fps: 30, duration_s: 200,
  robot_type: "so101_follower", cameras: [{ name: "front", width: 640, height: 480 }],
  tasks: ["Pick up the cube"], tasks_more: 0, files: 12, skipped: 1,
  bytes: 212_000_000, free_bytes: 210_000_000_000, license: null, private: null, revision: null,
  problems: [], warnings: [], training_problems: [], approval: "a".repeat(64), ...more,
});
"""


def test_add_address_is_not_a_dataset_name():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
    globalThis.location = { hash: "#/datasets/add" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    view.operator = true;
    view.datasetsLoaded = true;
    view.datasets = [{ dataset_id: "id-add", name: "add", root_kind: "write" }];
    const calls = [];
    globalThis.fetch = async (url) => {
      calls.push(url);
      return { ok: true, json: async () => ({
        ok: true, path: "/data/u", parent: null, shortcuts: [], folders: [], truncated: false,
      }) };
    };
    view.route();
    assert.equal(view.page, "datasets");
    assert.equal(view.datasetAdd, true);
    assert.equal(view.selected, null);
    assert.equal(location.hash, "#/datasets/add");
    // A real dataset literally named "add" still opens by its id.
    location.hash = "#/datasets/id:id-add";
    view.route();
    assert.equal(view.datasetAdd, false);
    assert.equal(view.selectedDataset().id, "id-add");
    """)


def test_source_names_the_agent_computer():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
    view.cfg = { name: "bench", host: "jetson-nano" };
    assert.ok(view.importComputerLabel().includes("jetson-nano"));
    assert.ok(view.importOtherComputerNote().includes("jetson-nano"));
    view.cfg = { name: "bench" };
    assert.ok(view.importComputerLabel().length > 0);
    """)


def test_import_steps_and_messages():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    globalThis.location = { hash: "#/datasets/add" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    view.operator = true;
    view.cfg = { name: "bench", host: "lab-pc" };
    const calls = [];
    let jobs = [];
    let datasets = [];
    globalThis.fetch = async (url, opts) => {
      const body = opts?.body ? JSON.parse(opts.body) : null;
      calls.push([url, body]);
      if (url === "/api/import/folders") {
        return { ok: true, json: async () => ({
          ok: true, path: "/data/u", parent: null,
          shortcuts: [{ name: "Home", path: "/data/u" }],
          folders: [{ name: "pick_cube", path: "/data/u/pick_cube", dataset: true }],
          truncated: false,
        }) };
      }
      if (url === "/api/import/preview") {
        return { ok: true, json: async () => ({ ok: true, plan: samplePlan() }) };
      }
      if (url === "/api/import") {
        jobs = [{ id: "j1", kind: "import_folder", dataset: "pick_cube", state: "running",
          progress: 0.4, phase: "copying", created_at: "2026-12-22T20:00:00" }];
        return { ok: true, status: 202, json: async () => ({ ok: true, id: "j1" }) };
      }
      if (url === "/api/jobs") return { ok: true, json: async () => ({ jobs }) };
      if (url === "/api/datasets") return { ok: true, json: async () => ({ datasets }) };
      return { ok: true, json: async () => ({}) };
    };
    view.route();
    await view.loadImportFolders();
    assert.equal(view.importStep, "choose");
    assert.equal(view.importFolder.folders.length, 1);
    view.pickImportFolder(view.importFolder.folders[0]);
    assert.equal(view.importPath, "/data/u/pick_cube");
    await view.previewImport();
    assert.equal(view.importStep, "check");
    assert.equal(view.importName, "pick_cube");
    assert.equal(view.importCanStart(), true);
    await view.startImport();
    assert.equal(view.importStep, "copy");
    assert.equal(view.importJobId, "j1");
    assert.equal(view.importJob().state, "running");
    // Finish the job: dataset list refreshes and next step points to Upload (folder import).
    jobs = [{ id: "j1", kind: "import_folder", dataset: "pick_cube", state: "done",
      progress: 1, phase: "done", message: "added", created_at: "2026-12-22T20:00:00" }];
    datasets = [{ dataset_id: "new-1", name: "pick_cube", root_kind: "write",
      recording_status: "complete", imported: { source: "folder" } }];
    await view.loadJobs();
    assert.equal(view.importJob().state, "done");
    assert.equal(view.importResultDataset().id, "new-1");
    assert.equal(view.importNextStep().command, "upload");
    """
    )


def test_add_is_closed_while_there_are_problems():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = true;
    view.datasetAdd = true;
    view.importStep = "check";
    view.importName = "pick_cube";
    view.importReviewed = { source: "folder", path: "/data/u/pick_cube" };
    view.importPlan = samplePlan({ problems: ["Not enough free space"] });
    assert.equal(view.importCanStart(), false);
    assert.ok(view.importStartWhy().includes("Not enough free space"));
    // Clearing blocking problems but giving an invalid name still keeps Add closed.
    view.importPlan = samplePlan({ problems: [] });
    view.importName = "Bad Name!";
    assert.equal(view.importCanStart(), false);
    assert.ok(view.importStartWhy().length > 0);
    // Existing writable dataset name also blocks Add.
    view.datasets = [{ dataset_id: "d1", name: "pick_cube", root_kind: "write" }];
    view.importName = "pick_cube";
    assert.equal(view.importCanStart(), false);
    view.importName = "pick_cube-2";
    assert.equal(view.importCanStart(), true);
    """
    )


def test_leaving_the_page_keeps_the_job_running():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
    globalThis.location = { hash: "#/datasets/add" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    view.operator = true;
    view.datasetAdd = true;
    view.importStep = "copy";
    view.importJobId = "j9";
    view.importJobName = "pick_cube";
    view.jobs = [{ id: "j9", kind: "import_folder", dataset: "pick_cube", state: "running",
      progress: 0.5, phase: "copying", created_at: "2026-12-22T20:00:00" }];
    const cancelled = [];
    globalThis.fetch = async (url) => {
      if (url.includes("/cancel")) cancelled.push(url);
      return { ok: true, json: async () => ({ jobs: view.jobs, datasets: [], targets: [] }) };
    };
    location.hash = "#/control";
    view.route();
    assert.equal(cancelled.length, 0);
    assert.equal(view.importJobId, "j9");
    // Returning to #/datasets/add shows the running job again.
    location.hash = "#/datasets/add";
    view.route();
    assert.equal(view.datasetAdd, true);
    assert.equal(view.importStep, "copy");
    assert.equal(view.importJob().id, "j9");
    """)


def test_a_late_preview_opens_nothing():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    globalThis.location = { hash: "#/datasets/add" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    view.operator = true;
    view.page = "datasets";
    view.datasetAdd = true;
    view.importSource = "folder";
    view.importPath = "/data/u/a";
    let resolvePreview;
    globalThis.fetch = (url) => {
      if (url === "/api/import/preview") {
        return new Promise((resolve) => { resolvePreview = resolve; });
      }
      return Promise.resolve({ ok: true, json: async () => ({ datasets: [], targets: [] }) });
    };
    const pending = view.previewImport();
    // 1. User switches source before preview finishes -> late reply must be ignored.
    view.setImportSource("hub");
    resolvePreview({ ok: true, json: async () => ({ ok: true, plan: samplePlan() }) });
    await pending;
    assert.equal(view.importPlan, null);
    assert.equal(view.importStep, "choose");

    // 2. User leaves #/datasets/add before preview finishes -> late reply must be ignored.
    view.importRepo = "me/demo";
    const pending2 = view.previewImport();
    location.hash = "#/control";
    view.route();
    resolvePreview({ ok: true, json: async () => ({ ok: true, plan: samplePlan() }) });
    await pending2;
    assert.equal(view.importPlan, null);
    assert.equal(view.importStep, "choose");
    """
    )


def test_what_was_previewed_is_what_is_sent():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = true;
    view.datasetAdd = true;
    view.importSource = "hub";
    view.importRepo = "me/demo";
    view.importRevision = "main";
    const sent = [];
    globalThis.fetch = async (url, opts) => {
      const body = opts?.body ? JSON.parse(opts.body) : null;
      sent.push([url, body]);
      if (url === "/api/import/preview") {
        return { ok: true, json: async () => ({
          ok: true, plan: samplePlan({ revision: "c".repeat(40), approval: "d".repeat(64) }),
        }) };
      }
      if (url === "/api/import") {
        return { ok: true, status: 202, json: async () => ({ ok: true, id: "j2" }) };
      }
      return { ok: true, json: async () => ({ jobs: [] }) };
    };
    await view.previewImport();
    // Mutating the input fields after preview drops the preview so stale source is never sent.
    view.importSourceChanged();
    assert.equal(view.importPlan, null);
    // Preview again and submit: exact previewed source + approval are sent.
    await view.previewImport();
    view.importName = "my_demo";
    await view.startImport();
    const startCall = sent.find(([url]) => url === "/api/import");
    assert.deepEqual(JSON.parse(JSON.stringify(startCall[1])), {
      source: "hub", repo_id: "me/demo", revision: "main",
      name: "my_demo", approval: "d".repeat(64),
    });
    """
    )


def test_double_click_starts_one_import():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = true;
    view.datasetAdd = true;
    view.importStep = "check";
    view.importName = "pick_cube";
    view.importPlan = samplePlan();
    view.importReviewed = { source: "folder", path: "/data/u/pick_cube" };
    const starts = [];
    let finish;
    globalThis.fetch = (url) => {
      if (url === "/api/import") {
        starts.push(url);
        return new Promise((resolve) => { finish = resolve; });
      }
      return Promise.resolve({ ok: true, json: async () => ({ jobs: [] }) });
    };
    // detail > 1 is ignored.
    assert.equal(await view.startImport({ detail: 2 }), undefined);
    assert.equal(starts.length, 0);
    // Concurrent clicks send only one request.
    const first = view.startImport({ detail: 1 });
    const second = view.startImport({ detail: 1 });
    finish({ ok: true, status: 202, json: async () => ({ ok: true, id: "j3" }) });
    await Promise.all([first, second]);
    assert.equal(starts.length, 1);
    """
    )


def test_viewer_cannot_add():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = false;
    view.datasetAdd = true;
    view.importPath = "/data/u/pick_cube";
    view.importPlan = samplePlan();
    view.importReviewed = { source: "folder", path: "/data/u/pick_cube" };
    view.importName = "pick_cube";
    const calls = [];
    globalThis.fetch = async (url) => {
      calls.push(url);
      return { ok: true, json: async () => ({}) };
    };
    assert.equal(view.importCanCheck(), false);
    assert.equal(view.importCanStart(), false);
    assert.equal(view.importStartWhy(), T.viewOnlyWhy);
    await view.loadImportFolders();
    await view.previewImport();
    await view.startImport();
    assert.equal(calls.length, 0);
    """
    )


def test_folder_names_are_shown_as_text():
    from armlab.web import page as panel_page

    html = panel_page.render()
    assert "x-html" not in html
    assert 'href="#/datasets/add"' in html or "openDatasetAdd" in html
    assert "importFolder" in html
    assert "importPlan" in html


def test_failed_import_try_again_keeps_inputs_and_review_again_drops_plan():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = true;
    view.datasetAdd = true;
    view.importSource = "folder";
    view.importPath = "/data/u/pick_cube";
    view.importName = "pick_cube";
    view.importStep = "check";
    view.importPlan = samplePlan();
    view.importReviewed = { source: "folder", path: "/data/u/pick_cube" };
    globalThis.fetch = async () => ({
      ok: false, status: 409, json: async () => ({ error: "The source changed.", review: true }),
    });
    await view.startImport({ detail: 1 });
    assert.equal(view.importError, "The source changed.");
    assert.equal(view.importPlan, null);
    assert.equal(view.importStep, "choose");
    assert.equal(view.importPath, "/data/u/pick_cube");
    // Try again after a failed job keeps the typed path and name.
    view.importJobId = "j-fail";
    view.importJobName = "pick_cube";
    view.importStep = "copy";
    view.importTryAgain();
    assert.equal(view.importStep, "choose");
    assert.equal(view.importJobId, null);
    assert.equal(view.importPath, "/data/u/pick_cube");
    assert.equal(view.importName, "pick_cube");
    """
    )


def test_typing_while_folders_load_does_not_block_them():
    from tests.test_web_static import _run_panel_script

    _run_panel_script("""
    view.operator = true;
    view.datasetAdd = true;
    let resolveFolders;
    globalThis.fetch = (url) => {
      if (url === "/api/import/folders") {
        return new Promise((resolve) => { resolveFolders = resolve; });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    };
    const loading = view.loadImportFolders();
    assert.equal(view.importFolderLoading, true);
    // Typing a path invalidates preview, NOT folder loading.
    view.importPath = "/data/u/other";
    view.importSourceChanged();
    resolveFolders({
      ok: true,
      json: async () => ({
        ok: true, path: "/data/u", parent: null, shortcuts: [], folders: [], truncated: false,
      }),
    });
    await loading;
    assert.equal(view.importFolderLoading, false);
    assert.equal(view.importFolder.path, "/data/u");
    """)


def test_browsing_during_a_check_does_not_block_it():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    view.operator = true;
    view.datasetAdd = true;
    view.importSource = "folder";
    view.importPath = "/data/u/pick_cube";
    let resolvePreview;
    globalThis.fetch = (url) => {
      if (url === "/api/import/preview") {
        return new Promise((resolve) => { resolvePreview = resolve; });
      }
      if (url === "/api/import/folders") {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            ok: true, path: "/data/u/sub", parent: "/data/u",
            shortcuts: [], folders: [], truncated: false,
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    };
    const checking = view.previewImport();
    assert.equal(view.importChecking, true);
    await view.loadImportFolders("/data/u/sub");
    resolvePreview({ ok: true, json: async () => ({ ok: true, plan: samplePlan() }) });
    await checking;
    assert.equal(view.importChecking, false);
    assert.equal(view.importStep, "check");
    """
    )


def test_leaving_during_both_requests_leaves_nothing_loading():
    from tests.test_web_static import _run_panel_script

    _run_panel_script(
        _PLAN
        + """
    globalThis.location = { hash: "#/datasets/add" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    view.operator = true;
    view.page = "datasets";
    view.datasetAdd = true;
    view.importSource = "folder";
    view.importPath = "/data/u/pick_cube";
    let resolveFolders, resolvePreview;
    globalThis.fetch = (url) => {
      if (url === "/api/import/folders") {
        return new Promise((resolve) => { resolveFolders = resolve; });
      }
      if (url === "/api/import/preview") {
        return new Promise((resolve) => { resolvePreview = resolve; });
      }
      return Promise.resolve({ ok: true, json: async () => ({ datasets: [], targets: [] }) });
    };
    const p1 = view.loadImportFolders();
    const p2 = view.previewImport();
    assert.equal(view.importFolderLoading, true);
    assert.equal(view.importChecking, true);
    location.hash = "#/control";
    view.route();
    assert.equal(view.importFolderLoading, false);
    assert.equal(view.importChecking, false);
    resolveFolders({
      ok: true,
      json: async () => ({
        ok: true, path: "/data/u", parent: null, shortcuts: [], folders: [], truncated: false,
      }),
    });
    resolvePreview({ ok: true, json: async () => ({ ok: true, plan: samplePlan() }) });
    await Promise.all([p1, p2]);
    assert.equal(view.importFolderLoading, false);
    assert.equal(view.importChecking, false);
    assert.equal(view.importPlan, null);
    assert.equal(view.importFolder, null);
    """
    )

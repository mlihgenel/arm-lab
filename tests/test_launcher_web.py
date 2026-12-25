"""`armlab open --web`: the start page's pairing, its request checks and what it owns."""

from __future__ import annotations

import contextlib
import ntpath
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import oscompat
from armlab.cli import launcher, panel, remote
from armlab.cli.launch_common import LaunchError
from armlab.web import launcher as web
from armlab.web.sessions import PanelSessions

HOST = "127.0.0.1:8790"
ORIGIN = f"http://{HOST}"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "config").mkdir()
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text("Host jetson\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(oscompat, "port_free", lambda port: True)
    return tmp_path


class FakeTunnel:
    def __init__(self) -> None:
        self.closed = False

    def poll(self):
        return 0 if self.closed else None


class FakeRemote:
    """remote.open_connection, probe_remote and _pair_remote without SSH."""

    def __init__(self, monkeypatch) -> None:
        self.opened: list[str] = []
        self.tunnels: list[FakeTunnel] = []
        self.recording: bool | None = False
        self.pairs = 0

        @contextlib.contextmanager
        def open_connection(args, *, web=False):
            assert web and args.no_browser and not args.stop_on_exit
            tunnel = FakeTunnel()
            self.opened.append(args.host)
            self.tunnels.append(tunnel)
            try:
                yield remote.RemoteReady(object(), tunnel, "http://127.0.0.1:9000/#pair=t1", {})
            finally:
                tunnel.closed = True

        def probe(spec, *, web=False):
            if self.recording is None:
                raise LaunchError("SSH failed")
            return {"recording": self.recording}

        def pair(spec, tunnel, *, web, allow_setup=False):
            self.pairs += 1
            return f"http://127.0.0.1:9000/#pair=fresh{self.pairs}"

        monkeypatch.setattr(remote, "open_connection", open_connection)
        monkeypatch.setattr(remote, "probe_remote", probe)
        monkeypatch.setattr(remote, "_pair_remote", pair)


@pytest.fixture
def fake_local(monkeypatch):
    started: list[str | None] = []
    switches: list[bool] = []
    monkeypatch.setattr(web, "switches", switches, raising=False)

    @contextlib.contextmanager
    def local_launch(device, port, *, setup, switch, mock_setup):
        started.append(device)
        switches.append(switch)
        yield launcher.LocalReady(object(), 8791, False)

    monkeypatch.setattr(launcher, "local_launch", local_launch)
    monkeypatch.setattr(
        panel, "panel_url", lambda port, local_port=None: f"http://x:{port}/#pair=p"
    )
    return started


def paired(controller: web.Controller) -> TestClient:
    sessions = PanelSessions()
    client = TestClient(web.create_launcher_app(controller, sessions), base_url=ORIGIN)
    reply = client.post(
        "/api/session", json={"ticket": sessions.issue(HOST)}, headers={"Origin": ORIGIN}
    )
    assert reply.status_code == 200
    client.headers.update({"X-Armlab-Tab": reply.json()["tab"], "Origin": ORIGIN})
    return client


def test_page_needs_pairing_and_refuses_other_hosts_origins_and_big_bodies(cfg):
    sessions = PanelSessions()
    client = TestClient(web.create_launcher_app(web.Controller(), sessions), base_url=ORIGIN)
    page = client.get("/")
    assert page.status_code == 200
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert (
        "unsafe" not in page.headers["content-security-policy"].split("script-src")[1].split(";")[0]
    )
    assert client.get("/api/choices").status_code == 401
    assert (
        client.post("/api/session", json={"ticket": "x"}, headers={"Origin": ORIGIN}).status_code
        == 401
    )
    # DNS rebinding: a site whose name points at 127.0.0.1.
    assert client.get("/", headers={"Host": "evil.example:8790"}).status_code == 403
    ticket = sessions.issue(HOST)
    other = client.post(
        "/api/session", json={"ticket": ticket}, headers={"Origin": "http://evil.example"}
    )
    assert other.status_code == 403
    assert (
        client.post("/api/session", content=b"x" * 5000, headers={"Origin": ORIGIN}).status_code
        == 413
    )
    # A ticket works once.
    assert (
        client.post("/api/session", json={"ticket": ticket}, headers={"Origin": ORIGIN}).status_code
        == 200
    )
    assert (
        client.post(
            "/api/session",
            json={"ticket": ticket},
            headers={"Origin": ORIGIN, "X-Armlab-Browser": ""},
        ).status_code
        == 401
    )


def test_state_changes_need_the_tab_and_the_exact_origin(cfg, fake_local):
    client = paired(web.Controller())
    tab = client.headers["X-Armlab-Tab"]
    assert (
        client.post(
            "/api/open", json={"id": "demo:mock"}, headers={"X-Armlab-Tab": "nope"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/open", json={"id": "demo:mock"}, headers={"Origin": "http://127.0.0.1:1"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/open", json={"id": "demo:mock"}, headers={"X-Armlab-Tab": tab}
        ).status_code
        == 200
    )
    assert fake_local  # the demo went through the shared local launch


@pytest.mark.parametrize("windows_home", [False, True], ids=["native-home", "windows-home"])
def test_lists_the_terminal_choices_without_local_paths(cfg, monkeypatch, windows_home):
    if windows_home:
        # Python on Windows expands ~ using USERPROFILE, even if HOME is set.
        home = Path(ntpath.expanduser("~"))
        assert home == cfg
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    client = paired(web.Controller())
    data = client.get("/api/choices").json()
    ids = [c["id"] for c in data["choices"]]
    assert ids == [launcher_id(c) for c in launcher.choices()]
    assert "remote:jetson" in ids and "demo:mock" in ids
    assert str(cfg) not in str(data)
    assert data["current"] is None


def launcher_id(c) -> str:
    return web.choice_id(c.kind, c.name)


def test_only_listed_choices_open_and_no_path_or_command_is_accepted(cfg, fake_local, monkeypatch):
    fake = FakeRemote(monkeypatch)
    client = paired(web.Controller())
    for wanted in ("local:/etc/passwd", "remote:evil;rm -rf /", "demo:../../x", "", 5, None):
        reply = client.post("/api/open", json={"id": wanted})
        assert reply.status_code == 400, wanted
    assert fake.opened == [] and fake_local == []


def test_demo_opens_through_local_launch_and_a_second_open_gets_a_fresh_link(cfg, fake_local):
    controller = web.Controller(agent_port=8791)
    client = paired(controller)
    first = client.post("/api/open", json={"id": "demo:mock"}).json()
    assert first["url"] == "http://x:8791/#pair=p"
    assert fake_local == [str(web.paths.BUILTIN_DEVICES / "mock.yaml")]
    again = client.post("/api/open", json={"id": "demo:mock"}).json()
    assert again["url"] == "http://x:8791/#pair=p"
    assert len(fake_local) == 2  # local_launch reuses a running agent, or starts a stopped one
    assert client.get("/api/choices").json()["current"]["id"] == "demo:mock"


def test_remote_tunnel_is_owned_closed_on_close_and_on_shutdown(cfg, monkeypatch):
    fake = FakeRemote(monkeypatch)
    controller = web.Controller()
    client = paired(controller)
    assert client.post("/api/open", json={"id": "remote:jetson"}).json()["url"].endswith("#pair=t1")
    assert fake.opened == ["jetson"] and not fake.tunnels[0].closed
    again = client.post("/api/open", json={"id": "remote:jetson"}).json()
    assert again["url"].endswith("#pair=fresh1") and fake.opened == ["jetson"]
    assert client.post("/api/close", json={}).status_code == 200
    assert fake.tunnels[0].closed and controller.current is None
    client.post("/api/open", json={"id": "remote:jetson"})
    controller.shutdown()
    assert fake.tunnels[1].closed


def test_a_recording_remote_keeps_its_tunnel(cfg, fake_local, monkeypatch):
    """Closing the last panel connection makes the agent discard the episode in progress."""
    fake = FakeRemote(monkeypatch)
    client = paired(web.Controller())
    client.post("/api/open", json={"id": "remote:jetson"})
    for recording in (True, None):  # recording, or its state cannot be read
        fake.recording = recording
        assert client.post("/api/close", json={}).status_code == 409
        switched = client.post("/api/open", json={"id": "demo:mock"})
        assert switched.status_code == 409 and "recording" in switched.json()["error"]
        assert client.post("/api/exit", json={}).status_code == 409
        assert not fake.tunnels[0].closed and fake_local == []
    fake.recording = False
    assert client.post("/api/open", json={"id": "demo:mock"}).status_code == 200
    assert fake.tunnels[0].closed


def test_a_failed_open_leaves_nothing_owned(cfg, monkeypatch):
    @contextlib.contextmanager
    def refused(args, *, web=False):
        raise LaunchError("Device unknown on jetson; cannot verify requested device.")
        yield

    monkeypatch.setattr(remote, "open_connection", refused)
    controller = web.Controller()
    client = paired(controller)
    reply = client.post("/api/open", json={"id": "remote:jetson"})
    assert reply.status_code == 400 and "Device unknown" in reply.json()["error"]
    assert controller.current is None


def test_one_open_at_a_time(cfg, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    @contextlib.contextmanager
    def slow(args, *, web=False):
        entered.set()
        release.wait(5)
        yield remote.RemoteReady(object(), FakeTunnel(), "http://127.0.0.1:9000/#pair=t", {})

    monkeypatch.setattr(remote, "open_connection", slow)
    controller = web.Controller()
    worker = threading.Thread(target=controller.open, args=("remote:jetson",))
    worker.start()
    assert entered.wait(5)
    with pytest.raises(LaunchError) as busy:
        controller.open("demo:mock")
    assert busy.value.code == 409
    release.set()
    worker.join(5)
    controller.shutdown()


def test_web_flags_are_checked(cfg, capsys):
    from armlab.cli import main

    assert main(["open", "--web-port", "8790", "--demo"]) == 2
    assert "--web-port only applies" in capsys.readouterr().err
    assert main(["open", "--web", "--local-port", "9000"]) == 2


def test_panel_links_carry_the_list_port_and_the_choice_is_remembered(cfg, fake_local):
    client = paired(web.Controller(agent_port=8791, web_port=8790))
    assert client.post("/api/open", json={"id": "demo:mock"}).json()["url"] == (
        "http://x:8791/#pair=p&launcher=8790"
    )
    assert launcher.last_choice().kind == "demo"


def test_the_last_device_is_offered_once_and_never_stops_another_agent(cfg, fake_local):
    client = paired(web.Controller(auto="demo:mock"))
    assert client.get("/api/choices").json()["auto"] == "demo:mock"
    assert client.get("/api/choices").json()["auto"] is None  # Change device shows the list
    client.post("/api/open", json={"id": "demo:mock", "auto": True})
    client.post("/api/open", json={"id": "demo:mock"})
    assert web.switches == [False, True]


def test_a_failed_open_is_not_remembered(cfg, monkeypatch):
    @contextlib.contextmanager
    def refused(*args, **kwargs):
        raise LaunchError("port in use")
        yield

    monkeypatch.setattr(launcher, "local_launch", refused)
    client = paired(web.Controller())
    assert client.post("/api/open", json={"id": "demo:mock"}).status_code == 400
    assert launcher.last_choice() is None


def test_labels_do_not_repeat_the_heading_they_are_listed_under(cfg):
    labels = {c["id"]: c["label"] for c in web.Controller().listing()["choices"]}
    assert labels["remote:jetson"] == "jetson"
    assert labels["demo:mock"] == "Demo with mock arms"
    assert "This Computer" not in str(labels)


def test_another_running_device_is_explained_without_a_path_or_a_command(cfg, monkeypatch):
    from armlab.cli import daemon

    record = {"pid": 1, "port": 8000, "device": "bench", "device_path": str(cfg / "bench.yaml")}
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=1: {"state": "DISCONNECTED"})
    client = paired(web.Controller())
    reply = client.post("/api/open", json={"id": "demo:mock", "auto": True})
    error = reply.json()["error"]
    assert reply.status_code == 400 and "bench" in error
    assert str(cfg) not in error and "armlab stop" not in error
    # A click that could not switch says what to do, still without the path.
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=1: {"state": "IDLE"})
    error = client.post("/api/open", json={"id": "demo:mock"}).json()["error"]
    assert "isconnect" in error and str(cfg) not in error


_PAGE = r"""
const assert = require("node:assert/strict"), vm = require("node:vm"), fs = require("node:fs");
const ids = {}, handlers = {};
function element() {
  const e = { hidden: false, textContent: "", dataset: {}, children: [], on: {}, className: "",
    append(...c) { e.children.push(...c); }, replaceChildren(...c) { e.children = c; }, focus() {},
    addEventListener(name, fn) { e.on[name] = fn; },
    setAttribute(name, value) { e[name] = value; } };
  return e;
}
const byId = (id) => ids[id] ??= element();
const rows = () => ["local", "remote", "demo"].flatMap((n) => byId(n + "-list").children);
const buttons = () => rows().map((li) => li.children.at(-1));
const words = (e) => [e.textContent, ...e.children.flatMap(words)].filter(Boolean);
const location = { hash: "#pair=t", pathname: "/", went: [], reloads: 0,
  assign(url) { this.went.push(url); }, reload() { this.reloads++; } };
let auto = null, last = null, answer = () => null;
const local = { id: "local:so101", kind: "local", label: "so101", detail: "", source: "" };
let choices = [{ id: "demo:mock", kind: "demo", label: "Demo", detail: "", source: "" }];
const context = vm.createContext({ location, AbortSignal, console,
  document: { getElementById: byId, createElement: element, querySelectorAll: buttons },
  history: { replaceState() { location.hash = ""; } },
  sessionStorage: { getItem: () => "", setItem() {} },
  addEventListener: (name, fn) => { handlers[name] = fn; },
  fetch: async (path, options) => {
    const r = path === "/api/session" ? { ok: true, body: { tab: "t", proof: "p" } }
      : answer(path, options) ?? { ok: true, body: { choices, current: null, auto, last } };
    return { ok: r.ok, status: r.ok ? 200 : 400, json: async () => r.body };
  } });
const tick = () => new Promise((r) => setTimeout(r, 5));
const start = async () => {
  vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context); await tick();
};
(async () => {
"""


def run_page(body: str) -> None:
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this page test")
    script = _PAGE + body + "})().catch((e) => { console.error(e); process.exit(1); });"
    page = str(web.STATIC_DIR / "js" / "launcher.js")
    done = subprocess.run([node, "-e", script, page], capture_output=True, text=True, timeout=20)
    assert done.returncode == 0, done.stderr


def test_the_last_device_opens_by_itself_in_the_same_tab():
    run_page("""
  auto = "demo:mock";
  let sent;
  answer = (path, options) => {
    if (path !== "/api/open") return null;
    sent = JSON.parse(options.body);
    return { ok: true, body: { url: "http://127.0.0.1:1/#pair=x" } };
  };
  await start();
  assert.deepEqual(sent, { id: "demo:mock", auto: true });
  assert.deepEqual(location.went, ["http://127.0.0.1:1/#pair=x"]);
""")


def test_launcher_error_keeps_the_list():
    run_page("""
  await start();
  answer = () => ({ ok: false, body: { error: "not paired" } });  // the list cannot be read either
  assert.equal(buttons()[0].textContent, "Open");
  assert.equal(buttons()[0]["aria-label"], "Open: Demo");
  buttons()[0].on.click();
  assert.equal(buttons()[0].textContent, "Opening\u2026");
  assert.equal(buttons()[0].disabled, true);
  await tick();
  assert.equal(byId("notice").textContent, "not paired");
  assert.ok(words(rows()[0]).includes("Demo"));
  assert.equal(buttons()[0].textContent, "Try again");
  assert.equal(buttons()[0]["aria-label"], "Try again: Demo");
  assert.equal(buttons()[0].disabled, false);
  assert.equal(location.went.length, 0);
""")


def test_launcher_first_start_without_devices():
    run_page("""
  const setup = { ...choices[0], id: "setup:new", kind: "setup", label: "Set up a device" };
  choices = [setup, ...choices];
  let sent;
  answer = (path, options) => {
    if (path !== "/api/open") return null;
    sent = JSON.parse(options.body);
    return { ok: false, body: { error: "port in use" } };
  };
  await start();
  assert.equal(byId("first").hidden, false);
  assert.equal(byId("local-box").hidden, true);      // the big button says it already
  assert.equal(byId("title").textContent, "Set up your arms");
  byId("start-setup").on.click();
  await tick();
  assert.deepEqual(sent, { id: "setup:new", auto: false });
  assert.equal(byId("notice").textContent, "port in use");
  assert.equal(byId("start-setup").textContent, "Try again");
  // With a device the page is a list, and setup is one row of it.
  choices = [local, ...choices];
  byId("reload-btn").on.click();
  await tick();
  assert.equal(byId("first").hidden, true);
  assert.equal(byId("local-box").hidden, false);
  assert.equal(byId("title").textContent, "Choose a device");
  assert.deepEqual(buttons().map((b) => b.textContent), ["Open", "Try again", "Open"]);
""")


def test_launcher_marks_last_used_device():
    run_page("""
  choices = [local, ...choices];
  last = "local:so101";
  await start();
  assert.ok(words(rows()[0]).includes("Last used"));
  assert.ok(!words(rows()[1]).includes("Last used"));
""")


def test_listing_names_the_last_used_choice(cfg):
    assert web.Controller().listing()["last"] is None
    launcher.remember("demo", "mock")
    assert web.Controller().listing()["last"] == "demo:mock"


def test_a_new_link_in_an_open_page_is_used():
    run_page("""
  await start();
  location.hash = "#other";
  handlers.hashchange?.();
  assert.equal(location.reloads, 0);
  location.hash = "#pair=new";
  handlers.hashchange?.();
  assert.equal(location.reloads, 1);
""")


def test_the_device_list_really_starts_and_ctrl_c_ends_it(tmp_path):
    """`armlab open` as a process: everything else here goes around the server it starts."""
    import os
    import queue
    import signal
    import subprocess
    import sys
    import threading
    import urllib.request

    env = dict(os.environ, PYTHONUNBUFFERED="1", HF_HOME=str(tmp_path / "hf"))
    for name in ("CONFIG", "DATA", "STATE"):
        env[f"ARMLAB_{name}_DIR"] = str(tmp_path / name.lower())
    code = "import sys; from armlab.cli import main; sys.exit(main())"
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    process = subprocess.Popen(
        [sys.executable, "-c", code, "open", "--web", "--no-browser"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **flags,
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def read():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    seen = []
    try:
        while (line := lines.get(timeout=30)) is not None:
            seen.append(line)
            if "One-time link" in line:
                break
        assert line, "".join(seen)
        link = line.split()[-1]
        assert "/#pair=" in link
        with urllib.request.urlopen(link.partition("#")[0], timeout=10) as page:
            assert page.status == 200
        if os.name != "nt":
            process.send_signal(signal.SIGINT)
            assert process.wait(10) == 0
    finally:
        process.kill()
        process.wait(10)

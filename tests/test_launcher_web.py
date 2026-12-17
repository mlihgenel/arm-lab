"""`armlab open --web`: the start page's pairing, its request checks and what it owns."""

from __future__ import annotations

import contextlib
import threading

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
    (tmp_path / ".ssh" / "config").write_text("Host orin\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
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

        def pair(spec, tunnel, *, web):
            self.pairs += 1
            return f"http://127.0.0.1:9000/#pair=fresh{self.pairs}"

        monkeypatch.setattr(remote, "open_connection", open_connection)
        monkeypatch.setattr(remote, "probe_remote", probe)
        monkeypatch.setattr(remote, "_pair_remote", pair)


@pytest.fixture
def fake_local(monkeypatch):
    started: list[str | None] = []

    @contextlib.contextmanager
    def local_launch(device, port):
        started.append(device)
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


def test_lists_the_terminal_choices_without_local_paths(cfg):
    client = paired(web.Controller())
    data = client.get("/api/choices").json()
    ids = [c["id"] for c in data["choices"]]
    assert ids == [launcher_id(c) for c in launcher.choices()]
    assert "remote:orin" in ids and "demo:mock" in ids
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
    assert len(fake_local) == 1  # reused, not started again
    assert client.get("/api/choices").json()["current"]["id"] == "demo:mock"


def test_remote_tunnel_is_owned_closed_on_close_and_on_shutdown(cfg, monkeypatch):
    fake = FakeRemote(monkeypatch)
    controller = web.Controller()
    client = paired(controller)
    assert client.post("/api/open", json={"id": "remote:orin"}).json()["url"].endswith("#pair=t1")
    assert fake.opened == ["orin"] and not fake.tunnels[0].closed
    again = client.post("/api/open", json={"id": "remote:orin"}).json()
    assert again["url"].endswith("#pair=fresh1") and fake.opened == ["orin"]
    assert client.post("/api/close", json={}).status_code == 200
    assert fake.tunnels[0].closed and controller.current is None
    client.post("/api/open", json={"id": "remote:orin"})
    controller.shutdown()
    assert fake.tunnels[1].closed


def test_a_recording_remote_keeps_its_tunnel(cfg, fake_local, monkeypatch):
    """Closing the last panel connection makes the agent discard the episode in progress."""
    fake = FakeRemote(monkeypatch)
    client = paired(web.Controller())
    client.post("/api/open", json={"id": "remote:orin"})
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
        raise LaunchError("Device unknown on orin; cannot verify requested device.")
        yield

    monkeypatch.setattr(remote, "open_connection", refused)
    controller = web.Controller()
    client = paired(controller)
    reply = client.post("/api/open", json={"id": "remote:orin"})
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
    worker = threading.Thread(target=controller.open, args=("remote:orin",))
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
    assert "--web-port only applies to --web" in capsys.readouterr().err
    assert main(["open", "--web", "--local-port", "9000"]) == 2

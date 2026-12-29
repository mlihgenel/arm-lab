"""Tests for the FastAPI layer using a FakeWorker (no hardware)."""

from __future__ import annotations

import concurrent.futures
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, State, StatusSnapshot
from armlab.web import app as webapp


class FakeWorker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.submitted: list[Command] = []
        self.clients_log: list[int] = []
        self.gone = 0
        self.preview_listeners: list = []
        self.never_resolve = False
        self.reply: Ack | ErrorMsg | None = None
        self.jpeg: bytes | None = b"\xff\xd8fake-jpeg\xff\xd9"
        self.camera_error: Exception | None = None

    def live_pose(self):
        return None

    def _answer(self, method: str, cmd_id: str, name: str) -> concurrent.futures.Future:
        self.calls.append((method, cmd_id))
        fut: concurrent.futures.Future = concurrent.futures.Future()
        if not self.never_resolve:
            fut.set_result(self.reply or Ack(id=cmd_id, cmd=name))
        return fut

    def delete_dataset(self, name: str, dataset_id: str | None = None):
        outcome = {"missing": FileNotFoundError, "busy": RuntimeError, "Bad": ValueError}
        if name in outcome:
            raise outcome[name](name)
        return Path("/datasets/.trash") / name

    def submit(self, cmd: Command):
        self.submitted.append(cmd)
        return self._answer("submit", cmd.id, cmd.type.value)

    def request_stop(self, cmd_id: str, *, person: bool = True):
        name = "request_stop" if person else "assistant_stop"
        return self._answer(name, cmd_id, "stop")

    def request_estop(self, cmd_id: str):
        return self._answer("request_estop", cmd_id, "estop")

    def snapshot(self) -> StatusSnapshot:
        return StatusSnapshot(state=State.IDLE, hz=60.0)

    def set_clients(self, n: int) -> None:
        self.clients_log.append(n)

    def client_gone(self) -> None:
        self.gone += 1

    def datasets(self) -> list[dict]:
        return [{"name": "demo"}]

    def public_config(self) -> dict:
        return {"device": "test"}

    def preview_active(self):
        return False

    def preview_latest(self):
        return None

    def preview_subscribe(self, callback):
        self.preview_listeners.append(callback)
        return lambda: self.preview_listeners.remove(callback)

    def camera_jpeg(self) -> bytes | None:
        if self.camera_error is not None:
            raise self.camera_error
        return self.jpeg


@pytest.fixture
def worker() -> FakeWorker:
    return FakeWorker()


@pytest.fixture
def client(worker: FakeWorker):
    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        yield c


def test_index_served(client):
    r = client.get("/old")
    assert r.status_code == 200
    assert "<html" in r.text.lower()
    assert client.get("/static/style.css").status_code == 200


def test_status_shape(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["type"] == "status" and body["state"] == "IDLE" and body["hz"] == 60.0
    assert r.headers["cache-control"] == "no-store"


def test_cmd_valid_ack(client, worker):
    r = client.post("/api/cmd", json={"type": "connect", "args": {}, "v": 1})
    assert r.status_code == 200
    assert r.json()["type"] == "ack" and r.json()["cmd"] == "connect"
    assert worker.calls[0][0] == "submit"
    assert r.headers["cache-control"] == "no-store"


def test_stale_worker_refuses_motion_but_accepts_estop(client, worker, monkeypatch):
    monkeypatch.setattr(worker, "snapshot", lambda: StatusSnapshot(worker_stale=True))
    refused = client.post("/api/cmd", json={"type": "teleop_start", "v": 1}).json()
    assert refused["code"] == "busy"
    assert worker.submitted == []
    assert client.post("/api/estop").json()["type"] == "ack"


def test_dataset_links_are_limited_to_hugging_face(client, worker, monkeypatch):
    safe = "https://huggingface.co/datasets/team/example"
    monkeypatch.setattr(
        worker, "datasets", lambda: [{"hub": value} for value in ("javascript:void(0)", safe)]
    )
    assert client.get("/api/datasets").json()["datasets"] == [{"hub": None}, {"hub": safe}]


def test_invalid_body_schema(client):
    r = client.post("/api/cmd", content=b"not json")
    assert r.status_code == 200 and r.json()["code"] == "schema"
    r = client.post("/api/cmd", json=[1, 2])
    assert r.json()["code"] == "schema"


def test_unknown_type_schema(client):
    r = client.post("/api/cmd", json={"type": "explode"})
    assert r.json()["type"] == "error" and r.json()["code"] == ErrorCode.SCHEMA.value


@pytest.mark.parametrize("kind", ["rest_go", "sim_reset", "sim_play"])
def test_nobody_from_outside_can_ask_in_the_name_of_an_ai_app(client, worker, kind):
    """No tool would wait for it, so nothing would stop the arm when the app goes away."""
    args = {"assistant": {"name": "Claude", "call": "c1"}, "stops": 0}
    reply = client.post("/api/cmd", json={"type": kind, "args": args, "v": 1}).json()
    assert reply["code"] == "schema"
    assert not worker.submitted


def test_unknown_version(client):
    r = client.post("/api/cmd", json={"type": "connect", "v": 2})
    assert r.json()["code"] == "version"


def test_client_id_ignored(client, worker):
    r = client.post("/api/cmd", json={"type": "connect", "id": "mine"})
    assert r.json()["id"] != "mine"
    assert worker.submitted[0].id != "mine"


def test_stop_estop_fast_path(client, worker):
    client.post("/api/cmd", json={"type": "stop"})
    client.post("/api/cmd", json={"type": "estop"})
    assert [c[0] for c in worker.calls] == ["request_stop", "request_estop"]
    assert not worker.submitted


def test_busy_passthrough(client, worker):
    worker.reply = ErrorMsg(id="x", cmd="connect", code=ErrorCode.BUSY, message="no")
    r = client.post("/api/cmd", json={"type": "connect"})
    assert r.json()["code"] == "busy"


def test_timeout(client, worker, monkeypatch):
    monkeypatch.setattr(webapp, "CMD_TIMEOUT_S", 0.1)
    worker.never_resolve = True
    r = client.post("/api/cmd", json={"type": "connect"})
    assert r.json()["code"] == "internal" and r.json()["message"] == "timeout"


def test_tracked_command_cancelled_before_dispatch(client, worker, monkeypatch):
    monkeypatch.setattr(webapp, "CMD_TIMEOUT_S", 0.01)
    fut = concurrent.futures.Future()
    worker.submit = lambda cmd: fut
    request_id = uuid.uuid4().hex

    result = client.post("/api/cmd", json={"type": "connect", "request_id": request_id}).json()

    assert result["code"] == "cancelled"
    assert not fut.set_running_or_notify_cancel()
    assert client.get(f"/api/cmd/{request_id}").json() == result


def test_tracked_command_recovers_running_result_without_resubmitting(client, worker, monkeypatch):
    monkeypatch.setattr(webapp, "CMD_TIMEOUT_S", 0.01)
    fut = concurrent.futures.Future()

    def submit(cmd):
        worker.submitted.append(cmd)
        assert fut.set_running_or_notify_cancel()
        return fut

    worker.submit = submit
    request_id = uuid.uuid4().hex
    command = {"type": "connect", "request_id": request_id}
    pending = client.post("/api/cmd", json=command).json()
    assert pending["type"] == "pending"
    assert client.get(f"/api/cmd/{request_id}").json() == pending
    assert client.post("/api/cmd", json=command).json() == pending
    # stop gets a normal timeout: 10 ms is less than one tick of asyncio's clock on Windows
    monkeypatch.setattr(webapp, "CMD_TIMEOUT_S", 2.0)
    assert client.post("/api/stop").json()["type"] == "ack"
    fut.set_result(Ack(id=pending["id"], cmd="connect"))
    result = client.get(f"/api/cmd/{request_id}").json()
    assert result["type"] == "ack" and result["id"] == pending["id"]
    assert client.post("/api/cmd", json=command).json() == result
    assert len(worker.submitted) == 1


def test_estop_stop_shortcuts(client, worker):
    assert client.post("/api/estop").json()["type"] == "ack"
    assert client.post("/api/stop").json()["type"] == "ack"
    assert [c[0] for c in worker.calls] == ["request_estop", "request_stop"]


def test_datasets_config(client):
    assert client.get("/api/datasets").json() == {"datasets": [{"name": "demo"}]}
    cfg = client.get("/api/config").json()
    assert cfg["device"] == "test"
    assert cfg["mode"] == "run" and cfg["setup"] is False
    assert cfg["transitioning"] is False


def test_camera_snapshot_ok(client, worker):
    r = client.get("/api/camera/snapshot.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "no-store"
    assert r.content == worker.jpeg


def test_camera_snapshot_no_frame(client, worker):
    worker.jpeg = None
    r = client.get("/api/camera/snapshot.jpg")
    assert r.status_code == 503
    assert r.json()["detail"] == webapp.NO_FRAME_DETAIL


def test_camera_snapshot_raises(client, worker):
    worker.camera_error = RuntimeError("encoder broke")
    r = client.get("/api/camera/snapshot.jpg")
    assert r.status_code == 500
    assert "encoder broke" in r.json()["detail"]


def test_camera_mjpg_503_when_preview_inactive(client):
    r = client.get("/api/camera.mjpg")
    assert r.status_code == 503


def test_camera_mjpg_streams_new_frames_only(worker, monkeypatch):
    monkeypatch.setattr(webapp, "MJPEG_POLL_S", 0.001)
    monkeypatch.setattr(webapp, "MJPEG_IDLE_TIMEOUT_S", 0.05)
    frames = iter([(1, b"\xff\xd8A\xff\xd9"), (1, b"\xff\xd8A\xff\xd9"), (2, b"\xff\xd8B\xff\xd9")])
    worker.preview_active = lambda: True
    worker.preview_latest = lambda: next(frames, (2, b"\xff\xd8B\xff\xd9"))
    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        r = c.get("/api/camera.mjpg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("multipart/x-mixed-replace; boundary=frame")
    body = r.content
    assert body.count(b"--frame\r\n") == 2  # seq 1 sent once, seq 2 once, then idle timeout
    assert b"Content-Type: image/jpeg" in body and b"A" in body and b"B" in body
    assert worker.preview_listeners == []  # the stream unsubscribed when it ended


def test_camera_mjpg_waits_for_the_new_frame_signal(worker, monkeypatch):
    """No polling: with a long fallback sleep, frames still go out as soon as they are announced."""
    monkeypatch.setattr(webapp, "MJPEG_POLL_S", 5.0)
    monkeypatch.setattr(webapp, "MJPEG_IDLE_TIMEOUT_S", 0.0)
    seq = 0
    consumed: set[int] = set()
    finished = threading.Event()

    def latest():
        consumed.add(seq)
        return (seq, b"\xff\xd8" + bytes([65 + seq]) + b"\xff\xd9")

    def announce():
        nonlocal seq
        for i in range(1, 4):
            time.sleep(0.05)
            seq = i
            for cb in list(worker.preview_listeners):
                cb()
            # The next frame is announced only once the stream has read this one: the stream must
            # not end (preview_active) before it has sent the last frame, however slow it is.
            deadline = time.monotonic() + 3
            while i not in consumed and time.monotonic() < deadline:
                time.sleep(0.005)
        finished.set()
        for cb in list(worker.preview_listeners):  # wake the stream so that it sees the end
            cb()

    worker.preview_active = lambda: not finished.is_set()
    worker.preview_latest = latest
    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        t = threading.Thread(target=announce)
        t0 = time.monotonic()
        t.start()
        r = c.get("/api/camera.mjpg")
        t.join()
    assert time.monotonic() - t0 < 2.0  # never waited out the 5 s fallback
    assert r.content.count(b"--frame\r\n") >= 3


def test_camera_streams_leave_connections_free_for_the_emergency_stop(worker, monkeypatch):
    """A browser opens six connections to one address; six streams held back E-STOP."""
    monkeypatch.setattr(webapp, "MJPEG_POLL_S", 0.005)
    showing = threading.Event()
    showing.set()
    worker.preview_active = showing.is_set
    worker.preview_latest = lambda: (time.monotonic_ns(), b"\xff\xd8A\xff\xd9")

    def wait_for(count):
        deadline = time.monotonic() + 3
        while len(worker.preview_listeners) != count and time.monotonic() < deadline:
            time.sleep(0.005)
        assert len(worker.preview_listeners) == count

    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        streams = [threading.Thread(target=c.get, args=("/api/camera.mjpg",)) for _ in range(4)]
        for stream in streams:
            stream.start()
        try:
            wait_for(4)
            late = threading.Timer(1, showing.clear)  # ends a fifth stream that was let in
            late.start()
            refused = c.get("/api/camera.mjpg")
            late.cancel()
            assert refused.status_code == 503
            assert "other tabs" in refused.json()["detail"]
        finally:
            showing.clear()
            for stream in streams:
                stream.join()
        wait_for(0)
        assert c.get("/api/camera.mjpg").json()["detail"] == webapp.PREVIEW_OFF_DETAIL


def test_ws_status_and_client_tracking(worker, monkeypatch):
    monkeypatch.setattr(webapp, "PUSH_INTERVAL_S", 0.02)
    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        with c.websocket_connect("/ws", headers={"host": "localhost"}) as ws:
            msg = ws.receive_json()
            assert msg["type"] == "status" and msg["state"] == "IDLE"
            ws.send_text("ping")
            ws.send_json({"type": "ping"})
            ws.receive_json()
    deadline = time.monotonic() + 1
    while worker.gone == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert worker.clients_log == [1, 0]
    assert worker.gone == 1


def test_ws_ping_timeout(worker, monkeypatch, caplog):
    caplog.set_level("INFO", logger="armlab.web.app")
    monkeypatch.setattr(webapp, "PUSH_INTERVAL_S", 0.05)
    with TestClient(
        webapp.create_app(worker, sessions=None, ping_timeout_s=0.3), base_url="http://localhost"
    ) as c:
        with c.websocket_connect("/ws", headers={"host": "localhost"}) as ws:
            deadline = time.monotonic() + 2
            while worker.gone == 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert worker.gone == 1
            assert worker.clients_log == [1, 0]
            assert "ping timeout" in caplog.text
            del ws


def test_shutdown_needs_the_stop_token(worker):
    exits = []
    app = webapp.create_app(worker, sessions=None, stop_token="s3cret")
    app.state.request_exit = lambda: exits.append(True)
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/api/shutdown").status_code == 403
        assert (
            c.post("/api/shutdown", headers={webapp.STOP_TOKEN_HEADER: "nope"}).status_code == 403
        )
        assert exits == []
        r = c.post("/api/shutdown", headers={webapp.STOP_TOKEN_HEADER: "s3cret"})
        assert r.status_code == 202 and exits == [True]


def test_shutdown_is_closed_without_a_token(client):
    # `armlab serve` by hand: no token, so nothing can stop the agent over HTTP
    assert client.post("/api/shutdown", headers={webapp.STOP_TOKEN_HEADER: ""}).status_code == 403


# ---------------------------------------------------------------- other web pages


@pytest.mark.parametrize("path", ["/api/cmd", "/api/estop", "/api/stop"])
def test_a_foreign_web_page_cannot_send_commands(client, worker, path):
    # what fetch(..., {mode: "no-cors", body}) from another site sends: no preflight
    r = client.post(
        path,
        content='{"type": "connect"}',
        headers={"Origin": "https://evil.example", "Content-Type": "text/plain"},
    )
    assert r.status_code == 403
    assert worker.submitted == [] and worker.calls == []


def test_a_rebound_dns_name_is_refused(worker):
    # DNS rebinding: evil.example now resolves to 127.0.0.1, so the page is "same-origin"
    with TestClient(
        webapp.create_app(worker, sessions=None), base_url="http://evil.example:8000"
    ) as c:
        assert c.get("/api/status").status_code == 403
        assert c.post("/api/cmd", json={"type": "connect"}).status_code == 403
    assert worker.submitted == []


def test_the_panel_and_command_line_tools_are_allowed(client, worker):
    same_origin = {"Origin": "http://localhost"}  # base_url of the client fixture
    assert (
        client.post("/api/cmd", json={"type": "connect"}, headers=same_origin).json()["type"]
        == "ack"
    )
    assert client.post("/api/stop").json()["type"] == "ack"  # curl: no Origin
    for host in ("127.0.0.1:8000", "[::1]:8000", "localhost:8123"):  # tunnels use other ports
        assert client.get("/api/status", headers={"host": host}).status_code == 200
    r = client.get("/api/camera/snapshot.jpg")
    assert r.headers["cross-origin-resource-policy"] == "same-origin"  # no <img> elsewhere
    assert r.headers["x-content-type-options"] == "nosniff"
    js = client.get("/static/js/panel.js")  # with nosniff a wrong type would stop the panel
    assert js.headers["content-type"].startswith("text/javascript")


def test_a_foreign_page_cannot_open_the_status_websocket(client, worker):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws", headers={"host": "localhost:8000", "origin": "https://evil.example"}
        ) as ws:
            ws.receive_text()
    assert worker.clients_log == []  # never counted as a panel
    with client.websocket_connect(
        "/ws", headers={"host": "localhost:8000", "origin": "http://localhost:8000"}
    ) as ws:
        assert '"type":"status"' in ws.receive_text()


def test_origin_problem():
    ok = webapp.origin_problem
    assert ok("localhost:8000", "http://localhost:8000", True) is None
    assert ok("LOCALHOST:8000", "http://localhost:8000", True) is None
    assert ok("localhost:8000", None, True) is None
    assert ok("localhost:8000", "http://localhost:9000", True)  # another local page
    assert ok("localhost:8000", "null", True)  # sandboxed frame, file://
    assert ok("localhost:8000", "https://evil.example", False) is None  # GET: only Host counts
    assert ok("evil.example:8000", None, False)
    assert ok(None, None, False)


def test_the_panel_page_carries_a_content_security_policy(client):
    import base64
    import hashlib
    import re

    r = client.get("/old")
    policy = r.headers["content-security-policy"]
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert "unsafe-inline" not in policy.split("script-src")[1].split(";")[0]
    # every inline script of the page is allowed by its hash, and there are no others
    inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", r.text, re.S)
    assert len(inline) == 1
    digest = base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode()
    assert f"'sha256-{digest}'" in policy
    assert not re.search(r"\son[a-z]+\s*=", r.text), "inline event handlers would be blocked"


@pytest.mark.parametrize(
    ("name", "status"), [("demo", 200), ("Bad", 400), ("missing", 404), ("busy", 409)]
)
def test_delete_dataset(client, name, status):
    r = client.post(f"/api/datasets/{name}/delete")
    assert r.status_code == status and r.json()["ok"] is (status == 200)


def test_delete_dataset_is_refused_from_another_origin(client):
    r = client.post("/api/datasets/demo/delete", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_hub_identity_never_includes_a_token(client, monkeypatch):
    monkeypatch.setattr(webapp.hub, "account", lambda: {"user": "me", "orgs": []})
    assert client.get("/api/hub").json() == {"user": "me", "orgs": []}


def test_oversized_bodies_are_refused_before_reading(client, worker):
    """One unauthenticated 400 MiB body grew the agent by 290 MB and stalled the control loop."""
    big = b'{"type": "connect", "pad": "' + b"a" * (1024 * 1024) + b'"}'
    for path in ("/api/cmd", "/api/jobs", "/api/session", "/api/pairing"):
        r = client.post(path, content=big, headers={"Content-Type": "application/json"})
        assert r.status_code == 413, path
    assert not worker.calls

    def chunks():  # no Content-Length: the limit counts what arrives
        for _ in range(100):
            yield b"a" * 4096

    r = client.post("/api/cmd", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    assert not worker.calls
    ok = client.post("/api/cmd", json={"type": "connect"})
    assert ok.json()["type"] == "ack"


def test_deeply_nested_json_is_a_clean_schema_error(client, worker):
    body = "[" * 20000 + "]" * 20000
    r = client.post("/api/cmd", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["code"] == "schema"
    assert not worker.calls


def test_ws_timed_heartbeat_rate_limit_status_and_estop(worker, monkeypatch):
    import json

    monkeypatch.setattr(webapp, "PUSH_INTERVAL_S", 0.02)
    with TestClient(webapp.create_app(worker, sessions=None), base_url="http://localhost") as c:
        with (
            c.websocket_connect("/ws", headers={"host": "localhost"}) as first,
            c.websocket_connect("/ws", headers={"host": "localhost"}) as second,
        ):
            assert first.receive_json()["type"] == second.receive_json()["type"] == "status"
            for invalid in ("ping", "ping:", "ping:1234567890123", "ping:1a", "ping:１２"):
                first.send_text(invalid)
            first.send_text("ping:123456789012")
            second.send_text("ping:7")

            def read_pong(ws, wanted):
                for _ in range(25):
                    message = ws.receive_text()
                    if message == wanted:
                        return
                    assert json.loads(message)["type"] == "status"
                pytest.fail(f"missing {wanted}")

            read_pong(first, "pong:123456789012")
            read_pong(second, "pong:7")
            # A burst cannot generate more replies or hold the HTTP E-STOP path.
            for n in range(25):
                first.send_text(f"ping:{n}")
            started = time.monotonic()
            assert c.post("/api/estop").json()["type"] == "ack"
            assert time.monotonic() - started < 0.5
            for _ in range(5):
                assert first.receive_json()["type"] == "status"
            time.sleep(1.05)
            first.send_text("ping:42")
            # The interval has elapsed; pending status frames still arrive in order.
            for _ in range(100):
                message = first.receive_text()
                if message == "pong:42":
                    break
                assert json.loads(message)["type"] == "status"
            else:
                pytest.fail("second timing ping was not answered")
            assert first.receive_json()["type"] == "status"


def test_api_hub_cache_and_refresh(client, monkeypatch):
    calls = []

    def account():
        calls.append(1)
        return {"user": str(len(calls))}

    monkeypatch.setattr(webapp.hub, "account", account)
    assert client.get("/api/hub").json()["user"] == "1"
    assert client.get("/api/hub").json()["user"] == "1"
    assert client.get("/api/hub?refresh=1").json()["user"] == "2"


def test_hub_refresh_works_within_one_clock_tick(client, monkeypatch):
    """Windows' monotonic clock moves in steps of about 15 ms."""
    users = iter(["old", "new"])
    monkeypatch.setattr(webapp.hub, "account", lambda: {"user": next(users)})
    clock = SimpleNamespace(monotonic=lambda: 100.0, perf_counter=time.perf_counter)
    monkeypatch.setattr(webapp, "time", clock)
    assert client.get("/api/hub").json()["user"] == "old"
    assert client.get("/api/hub?refresh=1").json()["user"] == "new"


def test_account_change_between_preview_and_upload_rejects_approval(worker, monkeypatch):
    worker.job_params = lambda kind, dataset, params: params
    jobs = SimpleNamespace(
        store=SimpleNamespace(folder=Path("/jobs")),
        ensure_ready=lambda: None,
        submit=lambda *args: pytest.fail("stale approval queued"),
    )
    app = webapp.create_app(worker, sessions=None, jobs=jobs)
    plan = dict(account="me", visibility="private", approval="a" * 64)
    monkeypatch.setattr(webapp.hub, "preview", lambda params: plan)
    body = dict(kind="hub_push", dataset="demo", params={"repo_id": "me/demo"})
    with TestClient(app, base_url="http://localhost") as c:
        shown = c.post("/api/jobs/preview", json=body).json()["plan"]
        assert shown["account"] == "me" and shown["visibility"] == "private"
        body["params"]["approval"] = shown["approval"]
        plan.update(account="other", approval="b" * 64)
        response = c.post("/api/jobs", json=body)
        assert response.status_code == 409 and "review again" in response.json()["error"]
        assert response.json()["review"] is True


def test_a_recording_refuses_an_upload_before_asking_the_hub(worker, monkeypatch):
    from armlab.jobs.manager import Refused

    def recording():
        raise Refused("finish the recording first")

    worker.job_params = lambda kind, dataset, params: params
    jobs = SimpleNamespace(store=SimpleNamespace(folder=Path("/jobs")), ensure_ready=recording)
    monkeypatch.setattr(webapp.hub, "preview", lambda params: pytest.fail("asked the Hub"))
    body = dict(kind="hub_push", dataset="demo", params={"approval": "a" * 64})
    with TestClient(
        webapp.create_app(worker, sessions=None, jobs=jobs), base_url="http://localhost"
    ) as c:
        response = c.post("/api/jobs", json=body)
    assert response.status_code == 409
    assert response.json() == {"ok": False, "error": "finish the recording first"}


def test_hub_check_unreachable_is_not_verified(client, worker, monkeypatch):
    worker.datasets = lambda: [dict(name="user/demo", dataset_id="abc", path="/data/demo")]

    def check(path):
        assert path == Path("/data/demo")
        return dict(state="unreachable", checked_at="2026-12-22T14:20:00", detail="offline")

    monkeypatch.setattr(webapp.hub, "remote_status", check)
    url = "/api/datasets/user/demo/hub-check"
    assert client.post(url + "?dataset_id=old").status_code == 409
    response = client.post(url + "?dataset_id=abc")
    assert response.status_code == 200 and response.json()["state"] == "unreachable"


def test_hub_check_requires_operator(worker):
    from tests.test_panel_sessions import ORIGIN, PanelSessions, issue, socket_for, tab

    sessions = PanelSessions()
    with TestClient(webapp.create_app(worker, sessions=sessions), base_url=ORIGIN) as c:
        owner = tab(c, issue(c, sessions))
        with socket_for(c, owner):
            viewer = tab(c)
            assert c.post("/api/datasets/demo/hub-check", headers=viewer).status_code == 403


@pytest.mark.parametrize(
    "kind, option", [("connect", "without_leader"), ("disconnect", "undo_release")]
)
def test_client_cannot_supply_internal_undo_connection_option(client, worker, kind, option):
    reply = client.post("/api/cmd", json={"type": kind, "args": {option: True}}).json()
    assert reply["code"] == "schema"
    assert not worker.submitted


def test_status_socket_does_not_dispatch_internal_undo_options(worker, monkeypatch):
    monkeypatch.setattr(webapp, "PUSH_INTERVAL_S", 0.02)
    with TestClient(
        webapp.create_app(worker, sessions=None), base_url="http://localhost"
    ) as client:
        with client.websocket_connect("/ws", headers={"host": "localhost"}) as ws:
            assert ws.receive_json()["type"] == "status"
            ws.send_json({"type": "connect", "args": {"without_leader": True}})
            ws.send_json({"type": "disconnect", "args": {"undo_release": True}})
            assert ws.receive_json()["type"] == "status"
    assert not worker.submitted

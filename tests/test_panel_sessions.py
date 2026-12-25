"""Authenticated panel traffic, with a fake worker and no physical hardware."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from armlab.web.app import create_app
from armlab.web.sessions import BROWSER_HEADER, PANEL_HEADER, SUBPROTOCOL, TAB_HEADER, PanelSessions
from tests.test_web_app import FakeWorker

ORIGIN = "http://127.0.0.1:8123"


@pytest.fixture
def panel():
    worker = FakeWorker()
    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        yield client, worker, sessions


def test_an_unpaired_client_cannot_read_or_operate_the_panel(panel):
    client, worker, _ = panel
    for path in ("/", "/old", "/next"):
        assert client.get(path).status_code == 200
    for path in ("/api/status", "/api/config", "/api/datasets", "/api/camera.mjpg"):
        assert client.get(path).status_code == 401
    assert client.post("/api/estop").status_code == 401
    assert client.post("/api/cmd", json={"type": "connect"}).status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            ORIGIN.replace("http:", "ws:") + "/ws", headers={"Origin": ORIGIN}
        ):
            pytest.fail("unpaired socket accepted")
    assert not worker.calls


def issue(client, sessions):
    response = client.post(
        "/api/pairing", json={"host": "127.0.0.1:8123"}, headers={PANEL_HEADER: sessions.key}
    )
    assert response.status_code == 200
    return response.json()["ticket"]


def tab(client, ticket=None):
    response = client.post(
        "/api/session",
        json={"ticket": ticket},
        headers={"Origin": ORIGIN, BROWSER_HEADER: getattr(client, "panel_proof", "")},
    )
    assert response.status_code == 200, response.text
    client.panel_proof = response.json()["proof"]
    return {TAB_HEADER: response.json()["tab"], "Origin": ORIGIN}


def socket_for(client, credentials):
    return client.websocket_connect(
        ORIGIN.replace("http:", "ws:") + "/ws",
        headers={"Origin": ORIGIN},
        subprotocols=[SUBPROTOCOL, credentials[TAB_HEADER]],
    )


def test_pairing_is_local_one_time_and_bound_to_browser_port(panel):
    client, _, sessions = panel
    assert client.post("/api/pairing", json={"host": "127.0.0.1:8123"}).status_code == 403
    code = issue(client, sessions)
    other = "http://127.0.0.1:8124"
    assert (
        client.post(
            "/api/session",
            json={"ticket": code},
            headers={"Origin": other, "Host": "127.0.0.1:8124"},
        ).status_code
        == 401
    )
    response = client.post("/api/session", json={"ticket": code}, headers={"Origin": ORIGIN})
    assert response.status_code == 200
    assert (
        "HttpOnly" in response.headers["set-cookie"]
        and "SameSite=strict" in response.headers["set-cookie"]
    )
    assert (
        client.post("/api/session", json={"ticket": code}, headers={"Origin": ORIGIN}).status_code
        == 401
    )
    assert client.get("/api/status").status_code == 403
    assert client.post("/api/session", json={}, headers={"Origin": ORIGIN}).status_code == 401
    credentials = {TAB_HEADER: response.json()["tab"]}
    assert client.get("/api/status", headers=credentials).status_code == 200
    assert client.get("/api/status", headers={"Host": "127.0.0.1:8124"}).status_code == 401
    assert client.get("/api/datasets", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post("/api/estop", headers={"Origin": ORIGIN}).status_code == 403


def wait_role(socket, expected):
    for _ in range(15):
        socket.send_text("ping")
        if socket.receive_json()["operator"] is expected:
            return
    pytest.fail(f"operator role did not become {expected}")


def test_one_live_operator_and_viewer_estop(panel):
    client, worker, sessions = panel
    first = tab(client, issue(client, sessions))
    second = tab(client)
    assert first[TAB_HEADER] != second[TAB_HEADER]
    with socket_for(client, first) as one, socket_for(client, second) as two:
        assert not one.receive_json()["operator"]
        assert not two.receive_json()["operator"]
        assert client.post("/api/session/take", headers=first).status_code == 200
        wait_role(one, True)
        assert client.post("/api/session/take", headers=second).status_code == 409
        assert client.post("/api/cmd", headers=second, json={"type": "connect"}).status_code == 403
        assert (
            client.post("/api/cmd", headers=first, json={"type": "connect"}).json()["type"] == "ack"
        )
        assert client.post("/api/estop", headers=second).json()["type"] == "ack"
        assert client.post("/api/session/release", headers=first).status_code == 200
        wait_role(one, False)
        assert client.post("/api/session/take", headers=second).status_code == 200
        wait_role(two, True)
        assert client.post("/api/estop", headers=first).json()["type"] == "ack"
        assert (
            client.post("/api/cmd", headers=first, json={"type": "estop_reset"}).status_code == 403
        )
        assert worker.clients_log[:3] == [1, 0, 1]


def test_the_status_says_whether_control_is_free(panel):
    client, _, sessions = panel
    first = tab(client, issue(client, sessions))
    second = tab(client)

    def wait_free(socket, expected):
        for _ in range(15):
            socket.send_text("ping")
            if socket.receive_json()["control_free"] is expected:
                return
        pytest.fail(f"control_free did not become {expected}")

    with socket_for(client, second) as viewer:
        with socket_for(client, first) as operator:
            wait_free(viewer, True)
            assert client.post("/api/session/take", headers=first).status_code == 200
            wait_free(viewer, False)
            wait_free(operator, False)
        wait_free(viewer, True)  # its connection ended


def test_lost_operator_socket_does_not_let_a_viewer_mask_the_disconnect(panel):
    client, worker, sessions = panel
    first = tab(client, issue(client, sessions))
    second = tab(client)
    with socket_for(client, second) as viewer:
        with socket_for(client, first) as operator:
            assert client.post("/api/session/take", headers=first).status_code == 200
            wait_role(operator, True)
        assert worker.clients_log == [1, 0]
        assert worker.gone == 1
        assert not viewer.receive_json()["operator"]
        assert client.post("/api/cmd", headers=first, json={"type": "connect"}).status_code == 403
        assert client.post("/api/estop", headers=first).json()["type"] == "ack"
        with socket_for(client, first) as restored:
            assert restored.receive_json()["operator"]
            assert worker.clients_log == [1, 0, 1]
            assert worker.submitted == []


def test_local_key_only_authorizes_status_and_pairing(panel):
    client, worker, sessions = panel
    key = {PANEL_HEADER: sessions.key}
    assert client.get("/api/status", headers=key).status_code == 200
    assert client.get("/api/datasets", headers=key).status_code == 401
    assert client.post("/api/stop", headers=key).status_code == 401
    assert not worker.calls


def test_expired_pairing_and_idle_session_are_refused(panel, monkeypatch):
    from types import SimpleNamespace

    from armlab.web import sessions as auth

    client, worker, sessions = panel
    now = 1.0
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    expired = issue(client, sessions)
    now += auth.PAIR_TTL_S
    assert (
        client.post(
            "/api/session", json={"ticket": expired}, headers={"Origin": ORIGIN}
        ).status_code
        == 401
    )
    credentials = tab(client, issue(client, sessions))
    now += auth.SESSION_IDLE_S
    assert client.get("/api/status", headers=credentials).status_code == 401
    assert client.post("/api/estop", headers=credentials).status_code == 401
    assert not worker.calls


def test_paired_camera_uses_same_origin_cookie(panel):
    client, worker, sessions = panel
    worker.jpeg = b"fake JPEG"
    tab(client, issue(client, sessions))
    response = client.get("/api/camera/snapshot.jpg", headers={"Sec-Fetch-Site": "same-origin"})
    assert response.content == b"fake JPEG"
    assert response.headers["cache-control"] == "no-store"
    cross_origin = client.get("/api/camera/snapshot.jpg", headers={"Sec-Fetch-Site": "same-site"})
    assert cross_origin.status_code == 403


def test_pairing_a_second_forwarded_port_preserves_the_first_browser_session(panel):
    client, _, sessions = panel
    first = tab(client, issue(client, sessions))
    other_host = "127.0.0.1:8124"
    other_origin = f"http://{other_host}"
    ticket = client.post(
        "/api/pairing", json={"host": other_host}, headers={PANEL_HEADER: sessions.key}
    ).json()["ticket"]
    paired = client.post(
        other_origin + "/api/session", json={"ticket": ticket}, headers={"Origin": other_origin}
    )
    assert paired.status_code == 200
    second = {TAB_HEADER: paired.json()["tab"], "Origin": other_origin}
    assert client.get(other_origin + "/api/status", headers=second).status_code == 200
    assert client.get("/api/status", headers=first).status_code == 200
    assert client.get(other_origin + "/api/status", headers=first).status_code == 403


def test_reloads_never_lock_the_panel_or_its_estop_out(panel):
    """Every page load opens a tab; closed pages never say goodbye. 500 reloads once filled the
    table, after which no browser (and no E-STOP button) could open the panel for 12 hours."""
    client, _, sessions = panel
    credentials = tab(client, issue(client, sessions))
    with socket_for(client, credentials):
        assert client.post("/api/session/take", headers=credentials).status_code == 200
        for _ in range(500):
            latest = tab(client)  # asserts 200
        assert len(sessions.tabs) <= 128
        assert client.post("/api/estop", headers=latest).json()["type"] == "ack"
        # the operator's live tab was never evicted
        assert sessions.controls(sessions.tabs[credentials[TAB_HEADER]])


def test_many_fresh_browsers_evict_the_oldest_idle_one(panel):
    client, _, sessions = panel
    for _ in range(40):
        client.cookies.clear()
        client.panel_proof = ""
        credentials = tab(client, issue(client, sessions))  # asserts 200
    assert len(sessions.browsers) <= 32
    assert client.post("/api/estop", headers=credentials).json()["type"] == "ack"


def test_refusals_carry_the_security_headers_too(panel):
    """The header middleware wraps the session gate, so even a 401/403 is not cacheable and cannot
    be embedded by another site."""
    client, _, _ = panel
    for response in (
        client.get("/api/status"),  # not paired: 401
        client.post("/api/estop", headers={"Origin": "http://evil.example"}),  # 403
        client.get("/static/js/state.js"),
    ):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert client.get("/api/status").headers["cache-control"] == "no-store"
    assert client.get("/static/js/state.js").headers["cache-control"] == "no-cache"


def test_an_oversized_body_and_a_server_error_carry_the_security_headers_too():
    worker = FakeWorker()

    def broken():
        raise RuntimeError("boom")

    worker.snapshot = broken
    with TestClient(
        create_app(worker, sessions=None), base_url=ORIGIN, raise_server_exceptions=False
    ) as client:
        for response, status in (
            (client.post("/api/cmd", content=b"x" * 70_000), 413),
            (client.get("/api/status"), 500),
        ):
            assert response.status_code == status
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["cross-origin-resource-policy"] == "same-origin"
            assert response.headers["cache-control"] == "no-store"


def test_paired_socket_timing_ping_keeps_status_and_estop_available(panel):
    import json

    client, _, sessions = panel
    credentials = tab(client, issue(client, sessions))
    with socket_for(client, credentials) as ws:
        assert ws.receive_json()["type"] == "status"
        ws.send_text("ping:123")
        assert client.post("/api/estop", headers=credentials).json()["type"] == "ack"
        for _ in range(10):
            message = ws.receive_text()
            if message == "pong:123":
                break
            assert json.loads(message)["type"] == "status"
        else:
            pytest.fail("paired timing ping missing")
        assert ws.receive_json()["type"] == "status"


def test_paired_viewer_can_run_doctor_checks_but_cross_origin_and_unpaired_cannot():
    worker = FakeWorker()
    sessions = PanelSessions()
    calls = []

    def provider():
        calls.append(True)
        return {"ok": True, "failed": 0, "warnings": 0, "checks": []}

    with TestClient(
        create_app(worker, sessions=sessions, doctor_report=provider), base_url=ORIGIN
    ) as client:
        assert client.get("/api/doctor").status_code == 401
        assert client.post("/api/doctor", headers={"Origin": ORIGIN}).status_code == 401
        credentials = tab(client, issue(client, sessions))
        assert client.get("/api/doctor", headers=credentials).json()["report"] is None
        assert not calls
        assert client.post("/api/doctor", headers={"Origin": ORIGIN}).status_code == 403
        assert (
            client.post(
                "/api/doctor", headers={**credentials, "Origin": "https://evil.example"}
            ).status_code
            == 403
        )
        assert (
            client.post("/api/doctor", headers={TAB_HEADER: credentials[TAB_HEADER]}).status_code
            == 403
        )
        assert not calls
        response = client.post("/api/doctor", headers=credentials)
        assert response.status_code == 200 and response.json()["report"]["ok"]
        assert calls == [True]
        assert client.get("/api/doctor", headers=credentials).json()["report"]["ok"]

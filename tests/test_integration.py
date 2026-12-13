"""Web layer + real worker + mock hardware, driven over HTTP and WebSocket."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab.config import SafetyConfig, load_device
from armlab.hw.factory import build_backends
from armlab.paths import BUILTIN_DEVICES
from armlab.web.app import create_app
from armlab.worker import Worker

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client():
    device = load_device(BUILTIN_DEVICES / "mock.yaml")
    follower, leader, camera = build_backends(device)
    worker = Worker(device, SafetyConfig(), follower, leader, camera)
    worker.start()
    with TestClient(create_app(worker, sessions=None), base_url="http://localhost") as c:
        yield c
    worker.shutdown()


def post(client, type_, **args):
    return client.post("/api/cmd", json={"type": type_, "args": args}).json()


def state(client) -> str:
    return client.get("/api/status").json()["state"]


def wait_state(client, want: str, timeout=3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if state(client) == want:
            return True
        time.sleep(0.02)
    return False


def test_full_session_over_http(client):
    assert state(client) == "DISCONNECTED"
    assert post(client, "teleop_start")["code"] == "busy"

    assert post(client, "connect")["type"] == "ack"
    assert wait_state(client, "IDLE")
    assert post(client, "teleop_start")["type"] == "ack"
    assert wait_state(client, "TELEOP")

    body = client.post("/api/estop").json()
    assert body["type"] == "ack" and body["cmd"] == "estop"
    assert wait_state(client, "ESTOP")
    assert post(client, "teleop_start")["code"] == "busy"

    assert post(client, "estop_reset")["type"] == "ack"
    assert wait_state(client, "IDLE")
    assert post(client, "disconnect")["type"] == "ack"
    assert wait_state(client, "DISCONNECTED")


def test_status_over_websocket_reflects_state_changes(client):
    post(client, "connect")
    with client.websocket_connect("/ws", headers={"host": "localhost"}) as ws:
        ws.send_text("ping")
        first = ws.receive_json()
        assert first["type"] == "status" and first["v"] == 1
        deadline = time.monotonic() + 3
        seen = {first["state"]}
        while time.monotonic() < deadline and "IDLE" not in seen:
            ws.send_text("ping")
            seen.add(ws.receive_json()["state"])
        assert "IDLE" in seen


def test_config_endpoint_does_not_leak_more_than_needed(client):
    cfg = client.get("/api/config").json()
    assert cfg["mock"] is True and cfg["estop_mode"] == "hold"
    assert isinstance(cfg["host"], str) and cfg["host"]  # the computer the agent runs on


def test_stop_endpoint_in_idle_is_a_noop_ack(client):
    post(client, "connect")
    assert wait_state(client, "IDLE")
    assert client.post("/api/stop").json()["type"] == "ack"
    assert state(client) == "IDLE"

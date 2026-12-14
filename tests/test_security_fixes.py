"""Regressions found while reviewing the security fixes (Codex, 2026-12-14)."""

from __future__ import annotations

import argparse
import asyncio
import json
from types import SimpleNamespace

import pytest

from armlab import hub, oscompat
from armlab.cli import _parser, daemon
from armlab.web import app as webapp
from armlab.web import sessions as panel_sessions


@pytest.fixture
def record(tmp_path, monkeypatch):
    path = tmp_path / "agent.json"
    path.write_text(json.dumps({"pid": 1234, "port": 8123, "stop_token": "t", "identity": "a"}))
    monkeypatch.setattr(daemon, "pid_file", lambda: path)
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: {})
    monkeypatch.setattr(daemon, "request_shutdown", lambda *a: False)
    monkeypatch.setattr(oscompat, "pid_alive", lambda pid: True)
    effects: list[str] = []
    monkeypatch.setattr(oscompat, "send_terminate", lambda pid: effects.append("term") or True)
    monkeypatch.setattr(oscompat, "hard_kill", lambda pid: effects.append("kill"))
    return path, effects


def _answers(monkeypatch, *values):
    it = iter(values)
    monkeypatch.setattr(oscompat, "same_process", lambda *a: next(it))


def test_an_unidentifiable_process_is_never_signalled_and_its_record_kept(record, monkeypatch):
    path, effects = record
    _answers(monkeypatch, None)
    assert daemon.stop(argparse.Namespace(timeout=0)) == 1
    assert effects == [] and path.exists()


def test_a_pid_that_changes_while_waiting_is_not_killed(record, monkeypatch):
    path, effects = record
    _answers(monkeypatch, True, None)
    assert daemon.stop(argparse.Namespace(timeout=0)) == 1
    assert effects == ["term"] and path.exists()


def test_the_verified_agent_is_killed_after_the_timeout(record, monkeypatch):
    path, effects = record
    _answers(monkeypatch, True, True)
    assert daemon.stop(argparse.Namespace(timeout=0)) == 1
    assert effects == ["term", "kill"] and not path.exists()


def test_another_program_under_the_pid_is_left_alone(record, monkeypatch):
    path, effects = record
    _answers(monkeypatch, False)
    assert daemon.stop(argparse.Namespace(timeout=0)) == 0
    assert effects == [] and not path.exists()


def test_restart_does_not_start_while_the_old_agent_may_run(monkeypatch):
    monkeypatch.setattr(daemon, "stop", lambda args: 1)
    monkeypatch.setattr(daemon, "start", lambda args: pytest.fail("started"))
    assert daemon.restart(argparse.Namespace()) == 1


@pytest.mark.parametrize("port", ["0", "65536", "-1", "x"])
def test_command_line_ports_are_checked(port, capsys):
    with pytest.raises(SystemExit):
        _parser().parse_args(["start", "--device", "mock", "--port", port])


def test_a_yaml_boolean_is_not_a_port():
    from pydantic import ValidationError

    from armlab.config import ServerConfig

    with pytest.raises(ValidationError):
        ServerConfig(port=True)


def test_a_browser_that_just_opened_a_tab_is_not_evicted(monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(panel_sessions, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    obj = panel_sessions.PanelSessions()

    def pair():
        return obj.pair(obj.issue("localhost"), "localhost", "")

    first, second = pair(), pair()
    for _ in range(30):
        pair()
    fresh = obj.new_tab(obj.browsers[first])
    third = pair()
    assert fresh in obj.tabs and first in obj.browsers
    assert second not in obj.browsers and third in obj.browsers


def test_live_tabs_and_the_operator_are_never_evicted(monkeypatch):
    monkeypatch.setattr(panel_sessions, "MAX_BROWSERS", 2)
    monkeypatch.setattr(panel_sessions, "MAX_TABS", 2)
    obj = panel_sessions.PanelSessions()
    for i in range(2):
        cookie = obj.pair(obj.issue("localhost"), "localhost", "")  # pair() rebuilds the dict
        browser = obj.browsers[cookie]
        token = obj.new_tab(browser)
        tab = obj.tabs[token]
        tab.sockets = 1
        if i == 0:
            assert obj.take(tab)
    assert obj.new_tab(browser) is None
    assert obj.pair(obj.issue("localhost"), "localhost", "") is None
    assert obj.operator in obj.tabs.values() and tab in obj.tabs.values()


def test_a_repo_id_with_a_trailing_line_break_is_refused():
    with pytest.raises(ValueError):
        hub.check_request("me/demo\n", True, "mit")


@pytest.mark.parametrize("case", ["declared", "gone", "exact", "over"])
def test_body_limit_counts_chunks_and_passes_the_disconnect_through(case):
    messages = [
        {"type": "http.request", "body": b"a" * 2048, "more_body": True},
        {"type": "http.disconnect"}
        if case == "gone"
        else {"type": "http.request", "body": b"b" * (2048 + (case == "over"))},
        {"type": "http.disconnect"},
    ]
    events: list[int] = []

    async def receive():
        assert case != "declared", "a declared oversize body must not be read"
        return messages.pop(0)

    async def send(message):
        if "status" in message:
            events.append(message["status"])

    async def downstream(scope, recv, send):
        assert (await recv())["body"] == b"a" * 2048 + b"b" * 2048
        assert (await recv())["type"] == "http.disconnect"
        events.append(200)

    headers = [(b"content-length", b"4097")] if case == "declared" else []
    scope = {"type": "http", "path": "/api/session", "headers": headers}
    asyncio.run(webapp.BodyLimit(downstream)(scope, receive, send))
    assert events == {"declared": [413], "gone": [], "exact": [200], "over": [413]}[case]


def test_without_the_resource_module_nothing_is_lifted(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "resource", None)
    assert oscompat.raise_open_file_limit() is None


def test_dataset_names_that_differ_only_in_case_share_one_lock(tmp_path):
    from armlab.jobs import Store

    store = Store(tmp_path)
    with store.foreground_lock("DEMO") as first:
        assert first
        with store.foreground_lock("demo") as second:
            assert not second


def test_a_job_on_demo_makes_DEMO_busy(tmp_path, monkeypatch):
    from armlab import jobs

    store = jobs.Store(tmp_path)
    record = store.new("validate", "demo", {})
    record["state"] = "queued"
    store.write(record)
    assert jobs.busy_dataset("DEMO", store)


def test_repair_refuses_a_dataset_whose_folders_are_links(tmp_path):
    from armlab.datasets_tools import repair

    outside = tmp_path / "outside"
    (outside / "x").mkdir(parents=True)
    ds = tmp_path / "ds"
    (ds / "meta").mkdir(parents=True)
    try:
        (ds / "videos").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available here")
    report = repair(ds)
    assert report.status == "manual"
    assert "symbolic link" in " ".join(report.notes)
    assert (outside / "x").is_dir()


def test_a_link_deeper_in_the_dataset_is_not_followed(tmp_path):
    from armlab.datasets_tools import _behind_link

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.mp4").write_bytes(b"x")
    ds = tmp_path / "ds"
    (ds / "videos" / "cam").mkdir(parents=True)
    try:
        (ds / "videos" / "cam" / "chunk-000").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available here")
    assert _behind_link(ds, ds / "videos" / "cam" / "chunk-000" / "a.mp4")
    assert not _behind_link(ds, ds / "videos" / "cam" / "plain.mp4")

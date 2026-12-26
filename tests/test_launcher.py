"""``armlab open``: what it lists, and that it never stops or replaces a running agent."""

from __future__ import annotations

import argparse
import io
import json
import os
import signal
import subprocess
import sys

import pytest

from armlab import oscompat, paths
from armlab.cli import daemon, launcher, main, panel, remote

MOCK = str(paths.BUILTIN_DEVICES / "mock.yaml")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(oscompat, "port_free", lambda port: True)
    return tmp_path


def args(**kw):
    base = dict(
        demo=False, local=None, remote=None, list=False, json=False, port=None,
        local_port=None, no_browser=False, choose=False, web=False, web_port=None, mock_setup=False,
    )  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


def _fake_started_agent(monkeypatch, on_start=lambda args: None):
    record = None

    def start(args):
        nonlocal record
        on_start(args)
        entry, port = daemon._resolve(args)
        record = {"pid": 1, "port": port, "device": entry.name, "device_path": str(entry.path)}
        record["copy"] = daemon.this_copy()
        return 0

    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "start", start)


def test_ssh_aliases_read_text_only_and_skip_patterns_comments_and_negations(tmp_path):
    config = tmp_path / "ssh_config"
    config.write_text(
        "Host jetson jetson.lab\n  User x\nHost *\nHost -oProxyCommand=evil dev-?\n"
        "  host Jetson\nHost !bad ok_1\nHost lab # test rack\nHost=eq-host\n"
        'Host named !named\nHost \'quoted\' "also"\nMatch exec "touch /tmp/x"\n'
        "Include other_config\n"
    )
    assert launcher.ssh_aliases(config) == [
        "jetson", "jetson.lab", "Jetson", "ok_1", "lab", "eq-host"
    ]  # fmt: skip
    assert launcher.ssh_aliases(tmp_path / "missing") == []
    assert not (tmp_path / "x").exists()


def test_choices_show_devices_remotes_ssh_aliases_and_the_demo(cfg):
    (cfg / "config" / "devices").mkdir()
    (cfg / "config" / "devices" / "so101.yaml").write_text("name: so101\n")
    (cfg / "config" / "remotes.yaml").write_text("jetson:\n  ssh: me@jetson.local\n")
    ssh = cfg / "ssh_config"
    ssh.write_text("Host jetson\nHost gpu-box\n")
    items = launcher.choices(ssh)
    got = [(c.kind, c.name, c.source) for c in items]
    assert ("local", "so101", "") in got
    assert ("remote", "jetson", "remotes.yaml") in got
    assert ("remote", "gpu-box", "ssh config") in got
    assert got.count(("remote", "jetson", "ssh config")) == 0  # a saved name hides its alias
    assert got[-1] == ("demo", "mock", "")
    assert all(c.name != "mock" for c in items if c.kind == "local")
    # targets.yaml is where datasets go, not a device to open
    (cfg / "config" / "targets.yaml").write_text("gpu:\n  ssh: me@gpu\n  datasets_dir: ~/in\n")
    assert "gpu" not in [c.name for c in launcher.choices(ssh) if c.source == "remotes.yaml"]


def test_list_json_is_data_only(cfg, capsys):
    assert launcher.run(args(list=True, json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[-1]["kind"] == "demo" and set(data[0]) == {
        "kind", "name", "label", "detail", "source"
    }  # fmt: skip


def test_demo_starts_the_mock_agent_and_opens_the_panel(cfg, monkeypatch):
    calls = []
    _fake_started_agent(monkeypatch, lambda a: calls.append(("start", a.device, a.port)))
    monkeypatch.setattr(panel, "run", lambda a: calls.append(("panel", a.port)) or 0)
    assert launcher.run(args(demo=True)) == 0
    assert calls[0] == ("start", MOCK, None)
    assert calls[1][0] == "panel"


def test_a_running_agent_for_another_device_is_refused_and_left_alone(cfg, monkeypatch, capsys):
    record = {"pid": 1, "port": 8000, "device": "so101", "device_path": "/d/so101.yaml"}
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=2.0: {"state": "IDLE"})
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("a second agent was started"))
    monkeypatch.setattr(daemon, "stop", lambda a: pytest.fail("the running agent was stopped"))
    monkeypatch.setattr(panel, "run", lambda a: pytest.fail("opened the wrong agent"))
    assert launcher.run(args(demo=True)) == 1
    err = capsys.readouterr().err
    assert "so101" in err and "armlab stop" in err and "recording" not in err


def test_a_running_agent_for_the_same_device_is_reused(cfg, monkeypatch):
    opened = []
    monkeypatch.setattr(
        daemon,
        "_read_pid",
        lambda: {"pid": 1, "port": 8123, "device_path": MOCK, "copy": daemon.this_copy()},
    )
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("a second agent was started"))
    monkeypatch.setattr(panel, "run", lambda a: opened.append(a.port) or 0)
    assert launcher.run(args(demo=True)) == 0 and opened == [8123]


def test_remote_hands_over_to_connect_with_the_chosen_name(cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(remote, "run", lambda a: seen.append(a) or 0)
    assert launcher.run(args(remote="jetson", port=8001, local_port=8002)) == 0
    a = seen[0]
    assert (a.host, a.port, a.local_port, a.no_start, a.stop_on_exit) == (
        "jetson", 8001, 8002, False, False
    )  # fmt: skip


def test_the_menu_picks_by_number_and_cancels_on_empty(cfg, monkeypatch):
    opened = []
    _fake_started_agent(monkeypatch)
    monkeypatch.setattr(panel, "run", lambda a: opened.append(a.port) or 0)
    demo_number = len(launcher.choices())
    assert launcher.run(args(), ask=lambda _q: str(demo_number)) == 0 and opened
    assert launcher.run(args(), ask=lambda _q: "") == 1
    assert launcher.run(args(), ask=lambda _q: "99") == 1


def test_without_a_terminal_a_choice_flag_is_required(cfg, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert launcher.run(args()) == 2
    assert "--demo" in capsys.readouterr().err


def test_open_is_a_command(cfg, capsys):
    assert main(["open", "--list"]) == 0
    assert "Try Demo" in capsys.readouterr().out


def test_unreadable_remotes_file_is_reported(cfg, capsys):
    (cfg / "config" / "remotes.yaml").write_text("- not\n- a mapping\n")
    assert launcher.run(args(list=True)) == 2
    assert "remotes.yaml" in capsys.readouterr().err
    assert paths.config_dir() == cfg / "config"


def test_the_demo_is_the_built_in_file_even_when_a_user_file_has_the_same_name(cfg, monkeypatch):
    (cfg / "config" / "devices").mkdir()
    (cfg / "config" / "devices" / "mock.yaml").write_text("name: impostor\n")
    started = []
    _fake_started_agent(monkeypatch, lambda a: started.append(a.device))
    monkeypatch.setattr(panel, "run", lambda a: 0)
    assert launcher.run(args(demo=True)) == 0
    assert started == [MOCK]
    # a running agent of the user's mock.yaml is not the demo
    monkeypatch.setattr(
        daemon,
        "_read_pid",
        lambda: {"pid": 1, "port": 8000, "device": "mock", "device_path": str(cfg / "x.yaml")},
    )
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=2.0: {})
    monkeypatch.setattr(panel, "run", lambda a: pytest.fail("opened a different agent"))
    assert launcher.run(args(demo=True)) == 1


def test_an_agent_that_is_recording_is_never_touched_and_stop_is_not_suggested(
    cfg, monkeypatch, capsys
):
    record = {"pid": 1, "port": 8000, "device": "so101", "device_path": "/d"}
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=2.0: {"state": "RECORDING"})
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("started"))
    monkeypatch.setattr(daemon, "stop", lambda a: pytest.fail("stopped"))
    assert launcher.run(args(demo=True)) == 1
    err = capsys.readouterr().err
    assert "recording" in err and "armlab stop" not in err


def test_a_busy_port_without_an_agent_record_starts_nothing(cfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    monkeypatch.setattr(oscompat, "port_free", lambda port: False)
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("a second agent was started"))
    monkeypatch.setattr(panel, "run", lambda a: pytest.fail("opened an unknown agent"))
    assert launcher.run(args(demo=True)) == 1
    assert "armlab status" in capsys.readouterr().err


@pytest.mark.parametrize("port", [None, "8000", 0, 70000, True])
def test_a_damaged_agent_record_is_reported_not_followed(cfg, monkeypatch, capsys, port):
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"pid": 1, "port": port, "device": "mock"})
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("started"))
    assert launcher.run(args(demo=True)) == 2
    assert "damaged" in capsys.readouterr().err


def test_a_computer_without_a_browser_is_no_failure(cfg, monkeypatch, capsys):
    """A Raspberry Pi over SSH, or the CI: the agent runs, which is all that can be done there."""
    _fake_started_agent(monkeypatch)
    monkeypatch.setattr(panel, "panel_url", lambda port, local_port=None: "http://127.0.0.1/#x")
    monkeypatch.setattr("webbrowser.open", lambda url: False)
    assert launcher.run(args(demo=True, port=8765)) == 0
    said = capsys.readouterr()
    assert "The agent runs" in said.out
    assert "armlab panel --port 8765 --url" in said.out
    assert "armlab connect" in said.out
    assert "#x" not in said.out + said.err  # the one-time link is printed only when asked for


def test_a_failed_panel_open_says_how_to_retry(cfg, monkeypatch, capsys):
    _fake_started_agent(monkeypatch)
    monkeypatch.setattr(panel, "run", lambda a: 1)
    assert launcher.run(args(demo=True, port=8765)) == 1
    assert "armlab panel --port 8765" in capsys.readouterr().out


def test_remote_only_options_are_refused_for_local_choices(cfg, capsys):
    assert launcher.run(args(demo=True, no_browser=True)) == 2
    assert "--remote" in capsys.readouterr().err


def test_a_computer_without_a_device_offers_the_simulated_arm_and_setup(cfg, monkeypatch):
    items = launcher.choices(cfg / "none")
    assert [c.kind for c in items][:2] == ["local", "setup"]
    from armlab.cli import setup as setup_cmd

    ran = []
    monkeypatch.setattr(setup_cmd, "run", lambda a: ran.append(a) or 0)
    assert launcher.run(args(), ask=lambda _q: "2") == 0 and ran


@pytest.mark.parametrize(
    "yaml_text",
    [
        "jetson:\n  ssh: [a, b]\n",
        "jetson:\n  device: [x]\n",
        "jetson:\n  port: nope\n",
        "jetson:\n  port: 70000\n",
        "jetson:\n  activate: [a]\n",
        "jetson: 5\n",
        "jetson:\n  ssh: -oProxyCommand=x\n",
        "jetson:\n  ssh: a b\n",
        "42: {ssh: a}\n'42': {ssh: b}\n",
    ],
)
def test_bad_remote_profiles_are_errors_in_both_the_menu_and_connect(cfg, capsys, yaml_text):
    (cfg / "config" / "remotes.yaml").write_text(yaml_text)
    assert launcher.run(args(list=True)) == 2
    assert "remotes.yaml" in capsys.readouterr().err
    connect = argparse.Namespace(
        host="jetson", remote_env=None, device=None, port=None, local_port=None,
        no_start=False, stop_on_exit=False, no_browser=True,
    )  # fmt: skip
    assert remote.run(connect) == 2


def test_a_numeric_profile_name_means_the_same_in_the_menu_and_in_connect(cfg):
    (cfg / "config" / "remotes.yaml").write_text("42:\n  ssh: lab-box\n  port: 8100\n")
    shown = [c for c in launcher.choices(cfg / "none") if c.kind == "remote"]
    assert [(c.name, c.detail) for c in shown] == [("42", "lab-box")]
    settings = remote._settings(
        argparse.Namespace(host="42", remote_env=None, device=None, port=None)
    )
    assert settings["ssh"] == "lab-box" and settings["port"] == 8100


def test_connect_refuses_a_remote_agent_that_runs_another_device(cfg, monkeypatch, capsys):
    (cfg / "config" / "remotes.yaml").write_text("jetson:\n  device: so101\n")
    calls = []
    monkeypatch.setattr(remote.shutil, "which", lambda name: "/usr/bin/ssh")
    monkeypatch.setattr(remote, "_port_free", lambda port: True)
    monkeypatch.setattr(remote.subprocess, "call", lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": True,
            "device": "mock",
            "device_matches": False,
            "port": spec.port,
        },
    )
    monkeypatch.setattr(remote.subprocess, "Popen", lambda argv: pytest.fail("a tunnel was opened"))
    connect = argparse.Namespace(
        host="jetson", remote_env=None, device=None, port=None, local_port=None,
        no_start=False, stop_on_exit=False, no_browser=True,
    )  # fmt: skip
    assert remote.run(connect) == 1
    err = capsys.readouterr().err
    assert "'mock'" in err and "'so101'" in err
    assert not any("stop" in str(c) and "start" not in str(c) for c in calls)  # nothing stopped


def _items(n=3):
    return [launcher.Choice("remote", f"r{i}", f"Remote Device · r{i}", f"r{i}") for i in range(n)]


def _keys(*names):
    queue = iter(names)
    return lambda: next(queue)


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        (("down", "down", "enter"), 2),
        (("down", "up", "up", "enter"), 2),  # wraps around
        (("up", "enter"), 2),
        (("2", "enter"), 1),  # a number jumps to that row
        (("9", "enter"), 0),  # out of range: ignored
        (("x", None, "enter"), 0),  # unknown keys change nothing
    ],
)
def test_arrow_menu_moves_and_chooses(typed, expected):
    items = _items()
    out = io.StringIO()
    chosen = launcher._arrow_pick(items, _keys(*typed), out)
    assert chosen is items[expected]
    text = out.getvalue()
    assert text.startswith("\x1b[?25l") and text.endswith("\x1b[?25h")  # cursor hidden, then back


def test_arrow_menu_cancel_restores_the_cursor():
    out = io.StringIO()
    assert launcher._arrow_pick(_items(), _keys("down", "cancel"), out) is None
    assert out.getvalue().endswith("\x1b[?25h")


def test_arrow_menu_redraws_in_place_with_one_row_highlighted():
    out = io.StringIO()
    launcher._arrow_pick(_items(), _keys("down", "enter"), out)
    text = out.getvalue()
    assert text.count("\x1b[4A") == 1  # up over the 3 rows and the hint line, once
    assert text.count("\x1b[7m") == 2  # one highlighted row per draw


@pytest.mark.parametrize(
    ("ch", "rest", "name"),
    [
        ("\x1b", "[A", "up"), ("\x1b", "[B", "down"), ("\x1b", "OA", "up"),
        ("\x1b", "", "cancel"), ("\x1b", "[C", None), ("\r", "", "enter"), ("\n", "", "enter"),
        ("k", "", "up"), ("j", "", "down"), ("q", "", "cancel"), ("\x03", "", "cancel"),
        ("5", "", "5"), ("x", "", None),
    ],
)  # fmt: skip
def test_key_names(ch, rest, name):
    assert launcher._name(ch, rest) == name


def test_without_a_terminal_the_numbered_list_is_used(cfg, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "_arrow_menu_available", lambda: False)
    monkeypatch.setattr("builtins.input", lambda _q: "1")
    chosen = launcher._pick(_items(), None)
    assert chosen is not None and chosen.name == "r0"
    assert "1. Remote Device" in capsys.readouterr().out


def test_a_terminal_that_refuses_raw_keys_falls_back_to_numbers(cfg, monkeypatch):
    monkeypatch.setattr(launcher, "_arrow_menu_available", lambda: True)

    def refuse():
        raise OSError("not a tty")

    monkeypatch.setattr(launcher, "_keys", refuse)
    monkeypatch.setattr("builtins.input", lambda _q: "2")
    assert launcher._pick(_items(), None).name == "r1"


def test_ctrl_c_in_the_menu_cancels_quietly(cfg, monkeypatch):
    monkeypatch.setattr(launcher, "_arrow_menu_available", lambda: True)

    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr(launcher, "_keys", interrupted)
    assert launcher._pick(_items(), None) is None


def test_local_open_rechecks_identity_if_direct_start_wins_the_race(cfg, monkeypatch, capsys):
    records = iter([None, {"pid": 1, "port": 8000, "device_path": "/other.yaml"}])
    monkeypatch.setattr(daemon, "_read_pid", lambda: next(records))
    monkeypatch.setattr(daemon, "start", lambda a: 0)
    monkeypatch.setattr(
        daemon, "status_json", lambda *a, **kw: {"state": "ERROR", "job": {"dataset": "take"}}
    )
    monkeypatch.setattr(panel, "run", lambda a: pytest.fail("wrong agent paired"))
    assert launcher.run(args(demo=True)) == 1
    error = capsys.readouterr().err
    assert "recording" in error and "armlab stop" not in error


def test_shared_startup_lock_refuses_second_open_and_releases(cfg, monkeypatch, capsys):
    from armlab.cli.launch_common import startup_lock

    _fake_started_agent(monkeypatch)
    opened = []
    monkeypatch.setattr(panel, "run", lambda a: opened.append(a.port) or 0)
    with startup_lock():
        assert launcher.run(args(demo=True)) == 1
        assert opened == [] and "Another open or connect" in capsys.readouterr().err
    assert launcher.run(args(demo=True)) == 0 and len(opened) == 1


def test_tunnel_lifetime_locks_exclude_same_target_and_same_local_port(cfg):
    from armlab.cli.launch_common import LaunchError, tunnel_locks

    with tunnel_locks("jet", 8000, 8123):
        with pytest.raises(LaunchError, match="remote agent"):
            with tunnel_locks("JET", 8000, 8124):
                pytest.fail("duplicate remote tunnel")
        with pytest.raises(LaunchError, match="local port"):
            with tunnel_locks("other", 8000, 8123):
                pytest.fail("duplicate local port")
        with tunnel_locks("other", 8000, 8124):
            pass
    with tunnel_locks("jet", 8000, 8123):
        pass


def test_last_choice_is_a_kind_and_a_name_checked_again(cfg):
    file = paths.state_dir() / "last-open.json"
    assert launcher.last_choice() is None
    launcher.remember("demo", "mock")
    assert json.loads(file.read_text()) == {"kind": "demo", "name": "mock"}  # no path
    assert launcher.last_choice().kind == "demo"
    for bad in ("{", "[]", "{}", '{"kind": "local", "name": "gone"}', '{"kind": [], "name": 5}'):
        file.write_text(bad)
        assert launcher.last_choice() is None, bad


@pytest.mark.parametrize("before", [("setup", "setup"), ("local", None)])
def test_what_was_opened_before_the_arms_were_set_up_is_their_device_later(cfg, before):
    """`setup`: remembered by an earlier version."""
    for old in paths.devices_dir().glob("*.yaml"):
        old.unlink()
    practice = paths.practice_device().name
    launcher.remember(before[0], before[1] or practice)
    last = launcher.last_choice()
    assert (last.kind, last.name) == ("local", practice)
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
    (paths.devices_dir() / "bench.yaml").write_text(mock, encoding="utf-8")
    last = launcher.last_choice()
    assert (last.kind, last.name) == ("local", "bench")


def test_plain_open_uses_the_page_on_a_desktop_and_the_menu_over_ssh(cfg, monkeypatch):
    from armlab.agent import __main__ as agent
    from armlab.web import launcher as web

    served, menus = [], []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(web, "serve", lambda a: served.append(a) or 0)
    monkeypatch.setattr(launcher, "_pick", lambda items, ask: menus.append(1))
    monkeypatch.setattr(agent, "_want_browser", lambda choice: True)
    assert launcher.run(args()) == 0 and launcher.run(args(choose=True)) == 0
    assert len(served) == 2 and not menus
    monkeypatch.setattr(agent, "_want_browser", lambda choice: False)
    assert launcher.run(args()) == 1 and launcher.run(args(choose=True)) == 1
    assert len(served) == 2 and len(menus) == 2
    assert launcher.run(args(web=True)) == 0 and len(served) == 3


OTHER = {"pid": 1, "port": 8000, "device": "x", "device_path": "/elsewhere/x.yaml"}


@pytest.mark.parametrize(
    "record, status, stopped",
    [
        ({"stop_token": "t"}, {"state": "DISCONNECTED"}, True),
        ({"stop_token": "t"}, {"state": "IDLE"}, False),  # connected: the arm would park
        ({"stop_token": "t"}, {"state": "DISCONNECTED", "job": {"dataset": "d"}}, False),
        ({"stop_token": "t"}, {"state": "DISCONNECTED", "transitioning": True}, False),
        ({"stop_token": "t"}, {"state": "DISCONNECTED", "worker_stale": True}, False),
        ({"stop_token": "t"}, None, False),
        ({"stop_token": "t", "verified": False}, {"state": "DISCONNECTED"}, False),
        ({}, {"state": "DISCONNECTED"}, False),
    ],
)
def test_only_an_idle_identified_agent_is_stopped_for_another_device(
    cfg, monkeypatch, record, status, stopped
):
    running = {**OTHER, **record}
    stops = []

    def stop(_args):
        nonlocal running
        stops.append(1)
        running = None
        return 0

    def start(a):
        nonlocal running
        running = {**OTHER, "device_path": a.device, "port": 8000}
        return 0

    monkeypatch.setattr(daemon, "_read_pid", lambda: running)
    monkeypatch.setattr(daemon, "status_json", lambda port, timeout=1: status)
    now = [0.0]  # one that says nothing is waited for, but only once in all
    monkeypatch.setattr(launcher.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(launcher.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(daemon, "stop", stop)
    monkeypatch.setattr(daemon, "start", start)
    monkeypatch.setattr("armlab.oscompat.port_free", lambda port: True)
    demo = str(paths.BUILTIN_DEVICES / "mock.yaml")
    with pytest.raises(launcher.LaunchError), launcher.local_launch(demo, None):
        pass
    assert not stops  # never without the user's choice on the list
    if stopped:
        with launcher.local_launch(demo, None, switch=True) as ready:
            assert ready.port == 8000 and not ready.reused
    else:
        with pytest.raises(launcher.LaunchError), launcher.local_launch(demo, None, switch=True):
            pass
    assert bool(stops) is stopped
    assert now[0] < 2 * (launcher.BUSY_TIMEOUT_S + 1)  # two openings


@pytest.fixture
def nothing_set_up(cfg):
    for old in paths.devices_dir().glob("*.yaml"):
        old.unlink()
    return paths.practice_device()


class Recorded:
    """The agent of this computer, as its record and its status describe it."""

    def __init__(self, monkeypatch, record=None, state="DISCONNECTED"):
        self.record, self.state = record, state
        self.started, self.stopped = [], 0
        monkeypatch.setattr(daemon, "_read_pid", lambda: self.record)
        monkeypatch.setattr(daemon, "start", self.start)
        monkeypatch.setattr(daemon, "stop", self.stop)
        monkeypatch.setattr(daemon, "status_json", self.status)

    def status(self, _port, timeout=1):
        return {"state": self.state, "sim": self.record["sim"]}

    def start(self, a):
        self.started.append((a.device, a.sim, a.mock_setup))
        self.record = {
            "pid": 1, "port": 8000, "device_path": a.device, "sim": a.sim, "mode": "run",
            "copy": daemon.this_copy(), "stop_token": "t",
        }  # fmt: skip
        return 0

    def stop(self, _args):
        self.stopped += 1
        self.record = None
        return 0


def test_without_a_device_the_simulated_arm_opens_and_is_used_again(nothing_set_up, monkeypatch):
    agent = Recorded(monkeypatch)
    for reused in (False, True):
        with launcher.local_launch(None, None, mock_setup=True) as ready:
            assert (ready.entry, ready.reused) == (nothing_set_up, reused)
    sim = nothing_set_up.name == "sim"
    assert agent.started == [(str(nothing_set_up.path), sim, True)]


@pytest.mark.parametrize("switch", [False, True], ids=["the same device", "another device"])
def test_an_agent_too_busy_to_answer_at_once_is_waited_for(nothing_set_up, monkeypatch, switch):
    """In the first minute after an installation the agent still loads its libraries."""
    agent = Recorded(monkeypatch)
    with launcher.local_launch(None, None):
        pass
    if switch:
        paths.devices_dir().mkdir(parents=True, exist_ok=True)
        mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
        (paths.devices_dir() / "bench.yaml").write_text(mock, encoding="utf-8")
    silent = [None, None]
    monkeypatch.setattr(
        daemon,
        "status_json",
        lambda port, timeout=1: silent.pop() if silent else agent.status(port),
    )
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)
    with launcher.local_launch("bench" if switch else None, None, switch=switch) as ready:
        assert ready.reused is not switch
    assert not silent and agent.stopped == int(switch)


def test_an_agent_that_never_answers_is_left_alone_after_a_while(nothing_set_up, monkeypatch):
    agent = Recorded(monkeypatch)
    with launcher.local_launch(None, None):
        pass
    now = [0.0]
    monkeypatch.setattr(daemon, "status_json", lambda _port, timeout=1: None)
    monkeypatch.setattr(launcher.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(launcher.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    with pytest.raises(launcher.LaunchError, match="Cannot verify"):
        with launcher.local_launch(None, None):
            pass
    assert launcher.BUSY_TIMEOUT_S <= now[0] < launcher.BUSY_TIMEOUT_S + 2 and not agent.stopped


def test_a_first_setup_that_is_open_is_found_again(nothing_set_up, monkeypatch):
    agent = Recorded(monkeypatch)
    with launcher.local_launch(None, None):
        agent.record["mode"] = "setup"
    with launcher.local_launch(None, None) as ready:
        assert ready.reused


@pytest.mark.parametrize("copy", [None, "/elsewhere/armlab 0.1.0"], ids=["older", "another"])
def test_an_agent_of_another_arm_lab_is_replaced_when_no_arm_is_connected(cfg, monkeypatch, copy):
    """It would show the panel of that other one: a new start page, then the old panel."""
    demo = str(paths.BUILTIN_DEVICES / "mock.yaml")
    agent = Recorded(monkeypatch)
    with launcher.local_launch(demo, None):
        pass
    agent.record["copy"] = copy
    with launcher.local_launch(demo, None) as ready:
        assert not ready.reused
    assert agent.stopped == 1 and len(agent.started) == 2


def test_an_agent_of_another_arm_lab_keeps_a_connected_arm(cfg, monkeypatch):
    demo = str(paths.BUILTIN_DEVICES / "mock.yaml")
    agent = Recorded(monkeypatch, state="IDLE")
    with launcher.local_launch(demo, None):
        pass
    agent.record["copy"] = "/elsewhere/armlab 0.1.0"
    with (
        pytest.raises(launcher.LaunchError, match="another copy of arm-lab.*[Dd]isconnect"),
        launcher.local_launch(demo, None, switch=True),
    ):
        pass
    assert agent.stopped == 0


@pytest.mark.parametrize("same", [True, False], ids=["another copy", "another device"])
def test_an_agent_in_setup_is_never_stopped_by_itself(nothing_set_up, monkeypatch, same):
    """An arm that is being calibrated is limp, and a person holds it. The state does not tell."""
    agent = Recorded(monkeypatch)
    sim = nothing_set_up.name == "sim"
    status = {"state": "DISCONNECTED", "mode": "setup"}
    monkeypatch.setattr(
        daemon, "status_json", lambda _port, timeout=1: {**status, "sim": agent.record["sim"]}
    )
    agent.start(argparse.Namespace(device=str(nothing_set_up.path), sim=sim, mock_setup=False))
    if same:
        agent.record["copy"] = "/elsewhere/armlab 0.1.0"
    else:
        paths.devices_dir().mkdir(parents=True, exist_ok=True)
        mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
        (paths.devices_dir() / "bench.yaml").write_text(mock, encoding="utf-8")
    wanted = None if same else "bench"
    with pytest.raises(launcher.LaunchError), launcher.local_launch(wanted, None, switch=True):
        pass
    assert agent.stopped == 0
    status["mode"] = "run"  # the same agent when its setup is over
    with launcher.local_launch(wanted, None, switch=True):
        assert agent.stopped == 1


def test_an_agent_that_changes_its_arm_is_never_stopped_by_itself(nothing_set_up, monkeypatch):
    """On the way from the real arm to the simulated one it is disconnected for a moment."""
    agent = Recorded(monkeypatch)
    agent.start(argparse.Namespace(device=str(nothing_set_up.path), sim=False, mock_setup=False))
    status = {"state": "DISCONNECTED", "sim": False, "switch": {"step": "starting"}}
    monkeypatch.setattr(daemon, "status_json", lambda _port, timeout=1: status)
    assert launcher._stop_for_switch(agent.record, 0) is False and agent.stopped == 0
    status["switch"] = {"step": "done"}
    assert launcher._stop_for_switch(agent.record, 0) is True and agent.stopped == 1


def test_an_agent_of_an_unknown_device_is_left_alone(nothing_set_up, monkeypatch):
    sim = nothing_set_up.name == "sim"  # the made-up arm where MuJoCo is not installed
    record = {"pid": 1, "port": 8000, "device": None, "device_path": None, "sim": sim}
    agent = Recorded(monkeypatch, record, state="IDLE")
    with (
        pytest.raises(launcher.LaunchError, match="left alone|not changed"),
        launcher.local_launch(None, None),
    ):
        pass
    assert agent.stopped == 0


def test_the_first_open_needs_no_choice(cfg, nothing_set_up, monkeypatch):
    """Home comes at once. The list is for a computer where more than one device could be meant."""
    first = launcher.first_choice()
    assert (first.kind, first.name) == ("local", nothing_set_up.name)
    mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    (paths.devices_dir() / "bench.yaml").write_text(mock, encoding="utf-8")
    assert launcher.first_choice().name == "bench"
    (paths.devices_dir() / "other.yaml").write_text(mock, encoding="utf-8")
    assert launcher.first_choice() is None
    launcher.remember("local", "other")
    assert launcher.first_choice().name == "other"


def test_a_device_whose_simulation_is_on_is_opened_as_it_is(cfg, monkeypatch):
    """The panel changes between the two; opening it again is no reason to refuse."""
    mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    file = paths.devices_dir() / "bench.yaml"
    file.write_text(mock, encoding="utf-8")
    agent = Recorded(monkeypatch, state="IDLE")
    with launcher.local_launch(str(file), None):
        agent.record["sim"] = True
    with launcher.local_launch(str(file), None) as ready:
        assert ready.reused
    agent.record["sim"] = False  # asked for the simulation, while the real arm is on
    with pytest.raises(launcher.LaunchError), launcher.local_launch(str(file), None, sim=True):
        pass
    assert agent.stopped == 0


@pytest.mark.parametrize("state, replaced", [("DISCONNECTED", True), ("IDLE", False)])
def test_the_simulated_arm_makes_room_for_arms_set_up_since(
    nothing_set_up, monkeypatch, state, replaced
):
    """`armlab setup` in a terminal, while the panel was open on the simulated arm."""
    agent = Recorded(monkeypatch, state=state)
    with launcher.local_launch(None, None):
        pass
    mock = (paths.BUILTIN_DEVICES / "mock.yaml").read_text(encoding="utf-8")
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    (paths.devices_dir() / "bench.yaml").write_text(mock, encoding="utf-8")
    if replaced:
        with launcher.local_launch(None, None) as ready:
            assert ready.entry.name == "bench" and not ready.reused
    else:
        with pytest.raises(launcher.LaunchError), launcher.local_launch(None, None):
            pass
    assert agent.stopped == replaced


def test_the_same_version_installed_again_is_another_copy(tmp_path, monkeypatch):
    package = tmp_path / "armlab"
    (package / "cli").mkdir(parents=True)
    init = package / "__init__.py"
    init.write_text("")
    monkeypatch.setattr(daemon, "__file__", str(package / "cli" / "daemon.py"))
    os.utime(init, (1_000, 1_000))
    before = daemon.this_copy()
    assert daemon.this_copy() == before
    os.utime(init, (2_000, 2_000))
    assert daemon.this_copy() != before


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX keeps an ended child for its parent")
def test_stop_sees_that_the_agent_ended_while_armlab_open_is_still_there(cfg, monkeypatch, capsys):
    """`armlab open` started the agent and stays in its terminal: the ended agent is kept for it."""
    parent = subprocess.Popen(
        [sys.executable, "-c",
         "import subprocess, sys; c = subprocess.Popen(['sleep', '60']); print(c.pid, flush=True);"
         "sys.stdin.read()"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        pid = int(parent.stdout.readline())
        monkeypatch.setattr(daemon, "AGENT_COMMAND", " sleep ")
        record = {"pid": pid, "port": 8123, "stop_token": "t"}
        record["identity"] = oscompat.process_identity(pid, " sleep ")
        daemon.pid_file().parent.mkdir(parents=True, exist_ok=True)
        daemon.pid_file().write_text(json.dumps(record))
        monkeypatch.setattr(daemon, "status_json", lambda *a, **k: None)
        monkeypatch.setattr(
            daemon, "request_shutdown", lambda *a: os.kill(pid, signal.SIGTERM) is None
        )
        assert daemon.stop(argparse.Namespace(timeout=5)) == 0
        assert "Stopped." in capsys.readouterr().out and not daemon.pid_file().exists()
    finally:
        parent.communicate()

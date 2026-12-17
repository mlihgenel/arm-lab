"""``armlab open``: what it lists, and that it never stops or replaces a running agent."""

from __future__ import annotations

import argparse
import io
import json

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
        local_port=None, no_browser=False,
    )  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


def _fake_started_agent(monkeypatch, on_start=lambda args: None):
    record = None

    def start(args):
        nonlocal record
        on_start(args)
        entry, port = daemon._resolve(args)
        record = {"pid": 1, "port": port, "device": entry.name, "device_path": str(entry.path)}
        return 0

    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "start", start)


def test_ssh_aliases_read_text_only_and_skip_patterns_comments_and_negations(tmp_path):
    config = tmp_path / "ssh_config"
    config.write_text(
        "Host orin jetson.lab\n  User x\nHost *\nHost -oProxyCommand=evil dev-?\n"
        "  host Orin\nHost !bad ok_1\nHost lab # test rack\nHost=eq-host\n"
        'Host named !named\nHost \'quoted\' "also"\nMatch exec "touch /tmp/x"\n'
        "Include other_config\n"
    )
    assert launcher.ssh_aliases(config) == [
        "orin", "jetson.lab", "Orin", "ok_1", "lab", "eq-host"
    ]  # fmt: skip
    assert launcher.ssh_aliases(tmp_path / "missing") == []
    assert not (tmp_path / "x").exists()


def test_choices_show_devices_remotes_ssh_aliases_and_the_demo(cfg):
    (cfg / "config" / "devices").mkdir()
    (cfg / "config" / "devices" / "so101.yaml").write_text("name: so101\n")
    (cfg / "config" / "remotes.yaml").write_text("orin:\n  ssh: me@orin.local\n")
    ssh = cfg / "ssh_config"
    ssh.write_text("Host orin\nHost gpu-box\n")
    items = launcher.choices(ssh)
    got = [(c.kind, c.name, c.source) for c in items]
    assert ("local", "so101", "") in got
    assert ("remote", "orin", "remotes.yaml") in got
    assert ("remote", "gpu-box", "ssh config") in got
    assert got.count(("remote", "orin", "ssh config")) == 0  # a saved name hides its alias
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
        daemon, "_read_pid", lambda: {"pid": 1, "port": 8123, "device": "mock", "device_path": MOCK}
    )
    monkeypatch.setattr(daemon, "start", lambda a: pytest.fail("a second agent was started"))
    monkeypatch.setattr(panel, "run", lambda a: opened.append(a.port) or 0)
    assert launcher.run(args(demo=True)) == 0 and opened == [8123]


def test_remote_hands_over_to_connect_with_the_chosen_name(cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(remote, "run", lambda a: seen.append(a) or 0)
    assert launcher.run(args(remote="orin", port=8001, local_port=8002)) == 0
    a = seen[0]
    assert (a.host, a.port, a.local_port, a.no_start, a.stop_on_exit) == (
        "orin", 8001, 8002, False, False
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


def test_a_failed_panel_open_says_how_to_retry(cfg, monkeypatch, capsys):
    _fake_started_agent(monkeypatch)
    monkeypatch.setattr(panel, "run", lambda a: 1)
    assert launcher.run(args(demo=True, port=8765)) == 1
    assert "armlab panel --port 8765" in capsys.readouterr().out


def test_remote_only_options_are_refused_for_local_choices(cfg, capsys):
    assert launcher.run(args(demo=True, no_browser=True)) == 2
    assert "--remote" in capsys.readouterr().err


def test_a_computer_without_a_device_offers_setup(cfg, monkeypatch):
    items = launcher.choices(cfg / "none")
    assert [c.kind for c in items][:1] == ["setup"]
    from armlab.cli import setup as setup_cmd

    ran = []
    monkeypatch.setattr(setup_cmd, "run", lambda a: ran.append(a) or 0)
    assert launcher.run(args(), ask=lambda _q: "1") == 0 and ran


@pytest.mark.parametrize(
    "yaml_text",
    [
        "orin:\n  ssh: [a, b]\n",
        "orin:\n  device: [x]\n",
        "orin:\n  port: nope\n",
        "orin:\n  port: 70000\n",
        "orin:\n  activate: [a]\n",
        "orin: 5\n",
        "orin:\n  ssh: -oProxyCommand=x\n",
        "orin:\n  ssh: a b\n",
        "42: {ssh: a}\n'42': {ssh: b}\n",
    ],
)
def test_bad_remote_profiles_are_errors_in_both_the_menu_and_connect(cfg, capsys, yaml_text):
    (cfg / "config" / "remotes.yaml").write_text(yaml_text)
    assert launcher.run(args(list=True)) == 2
    assert "remotes.yaml" in capsys.readouterr().err
    connect = argparse.Namespace(
        host="orin", remote_env=None, device=None, port=None, local_port=None,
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
    (cfg / "config" / "remotes.yaml").write_text("orin:\n  device: so101\n")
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
        host="orin", remote_env=None, device=None, port=None, local_port=None,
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

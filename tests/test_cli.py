"""The `armlab` command: setup, doctor, devices, remote helpers, service unit, start/stop."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
from pathlib import Path

import pytest
import yaml

from armlab import paths
from armlab.cli import doctor, main, remote, service
from armlab.cli import setup as setup_cmd
from armlab.config import load_device


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    return tmp_path


def _setup_args(**kw) -> argparse.Namespace:
    base = dict(
        name=None, follower_port=None, leader_port=None, follower_id=None, leader_id=None,
        calibration_dir=None, camera=None, force=False, yes=False,
    )  # fmt: skip
    base.update(kw)
    return argparse.Namespace(**base)


def test_setup_non_interactive_writes_a_valid_device_and_default(cfg):
    calib = cfg / "calib"
    (calib / "robots/so_follower").mkdir(parents=True)
    (calib / "robots/so_follower/arm_f.json").write_text("{}")
    args = _setup_args(
        name="bench", yes=True, camera="0", calibration_dir=str(calib),
        follower_port="/dev/serial/by-id/usb-F-if00", leader_port="/dev/serial/by-id/usb-L-if00",
    )  # fmt: skip
    assert setup_cmd.run(args) == 0
    dev = load_device(paths.devices_dir() / "bench.yaml")
    assert dev.robot.id == "arm_f"  # the only calibration file found
    assert dev.teleop.id == "leader_arm"  # none found: placeholder
    assert dev.cameras["front"].path == "0"
    assert paths.resolve_device(None).name == "bench"
    assert setup_cmd.run(args) == 1  # exists, no --force
    assert setup_cmd.run(_setup_args(yes=True)) == 1  # ports are required with --yes


def test_setup_finds_ports_by_unplugging(cfg, monkeypatch):
    fol, lea = "/dev/serial/by-id/usb-AAA-if00", "/dev/serial/by-id/usb-BBB-if00"
    present = [[fol, lea], [lea], [fol, lea]]  # before, follower unplugged, plugged back

    def ports():
        return present[0] if len(present) == 1 else present.pop(0)

    monkeypatch.setattr(setup_cmd, "serial_ports", ports)
    monkeypatch.setattr(setup_cmd, "usb_serial", {fol: "AAA", lea: "BBB"}.get)
    monkeypatch.setattr(setup_cmd, "cameras", lambda: [])
    answers = iter(["", "", "", "", "", "none"])  # name, 2x Enter, 2 ids, camera
    args = _setup_args(calibration_dir=str(cfg / "nocalib"))
    assert setup_cmd.run(args, ask=lambda _q: next(answers)) == 0
    dev = load_device(paths.devices_dir() / "so101.yaml")
    assert (dev.robot.port, dev.teleop.port) == (fol, lea)
    assert (dev.robot.usb_serial, dev.teleop.usb_serial) == ("AAA", "BBB")
    assert dev.cameras == {}


def test_doctor_mock_passes_and_missing_device_fails(cfg, capsys):
    assert doctor.run(argparse.Namespace(device="mock")) == 0
    assert doctor.run(argparse.Namespace(device=None)) == 1
    assert "armlab setup" in capsys.readouterr().out


def test_doctor_json_is_structured_and_matches_the_exit_code(cfg, capsys):
    assert doctor.run(argparse.Namespace(device="mock", json=True)) == 0
    data = json.loads(capsys.readouterr().out)  # nothing else is printed
    assert data["ok"] is True and data["failed"] == 0
    ids = [c["id"] for c in data["checks"]]
    assert {"python", "armlab", "config_folder", "state_folder", "dataset_folder"} <= set(ids)
    assert len(ids) == len(set(ids))
    assert all(set(c) == {"id", "status", "name", "detail", "fix"} for c in data["checks"])
    assert doctor.run(argparse.Namespace(device=None, json=True)) == 1
    data = json.loads(capsys.readouterr().out)
    missing = next(c for c in data["checks"] if c["id"] == "device_file")
    assert data["ok"] is False and missing["status"] == "fail" and "armlab setup" in missing["fix"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_doctor_reports_an_unwritable_state_folder(cfg, monkeypatch, tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root ignores permission bits")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(locked / "state"))
    try:
        checks = {c.id: c for c in doctor.collect("mock")}
    finally:
        locked.chmod(0o700)
    state = checks["state_folder"]
    assert state.status == doctor.FAIL and "writable" in state.fix
    assert checks["config_folder"].status == doctor.OK


def test_doctor_reports_missing_ports_with_a_fix(cfg):
    checks = {c.name: c for c in doctor.collect("examples/devices/so101.yaml")}
    port = checks["follower port"]
    assert port.status == doctor.FAIL and "setup" in port.fix


def test_doctor_points_to_a_calibration_left_in_lerobot_0_3s_folder(cfg, tmp_path):
    import yaml

    from armlab import paths

    data = yaml.safe_load(open("examples/devices/so101.yaml"))
    data["calibration_dir"] = str(tmp_path / "calib")
    old = tmp_path / "calib" / "teleoperators" / "so101_leader" / "leader_arm.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    (paths.devices_dir() / "old.yaml").write_text(yaml.safe_dump(data))
    checks = {c.name: c for c in doctor.collect("old")}
    leader = checks["leader calibration"]
    assert leader.status == doctor.FAIL and str(old) in leader.fix and "copies it" in leader.fix
    assert "lerobot-calibrate" in checks["follower calibration"].fix  # nothing anywhere: calibrate


@pytest.mark.parametrize(
    ("installed", "sdk_found", "status", "text"),
    [
        (None, False, doctor.FAIL, "not installed"),
        ("0.6.1", False, doctor.FAIL, "not supported"),
        ("0.7.0", True, doctor.OK, "0.7 line"),
    ],
)
def test_doctor_checks_the_lerobot_line(cfg, monkeypatch, installed, sdk_found, status, text):
    monkeypatch.setattr(doctor, "_version", lambda dist: installed if dist == "lerobot" else None)
    monkeypatch.setattr(doctor, "_has_module", lambda name: sdk_found)
    monkeypatch.setattr(sys, "version_info", (3, 12, 0))
    checks = {c.name: c for c in doctor.collect("examples/devices/so101.yaml")}
    assert checks["LeRobot"].status == status and text in checks["LeRobot"].detail
    if status == doctor.OK:
        assert checks["Motor driver"].detail == "rustypot: found"


def test_doctor_reports_swapped_arms(cfg, monkeypatch, tmp_path):
    from armlab import serialports

    d = yaml.safe_load(Path("examples/devices/so101.yaml").read_text(encoding="utf-8"))
    d["robot"].update(port="COM4", usb_serial="FOLLOW1")
    d["teleop"].update(port="COM5", usb_serial="LEADER1")
    path = tmp_path / "win.yaml"
    path.write_text(yaml.safe_dump(d))
    listed = [
        serialports.SerialPort("COM4", "LEADER1", ""),  # cables swapped
        serialports.SerialPort("COM5", "FOLLOW1", ""),
    ]
    monkeypatch.setattr(serialports, "list_ports", lambda: listed)
    checks = {c.name: c for c in doctor.collect(str(path))}
    assert checks["follower port"].status == doctor.FAIL
    assert "swapped" in checks["follower port"].detail


def test_doctor_python_check():
    assert doctor._python_check((3, 9)).status == doctor.FAIL
    assert "0.4 line" in doctor._python_check((3, 10)).detail
    assert doctor._python_check((3, 12)).status == doctor.OK
    assert doctor._python_check((3, 14)).status == doctor.WARN


def test_devices_lists_builtin_mock(cfg, capsys):
    assert main(["devices"]) == 0
    assert "mock" in capsys.readouterr().out


def test_remote_command_quotes_and_activates():
    cmd = remote.remote_command(None, "start", "--device", "my arm")
    assert cmd == "armlab start --device 'my arm'"
    assert remote.remote_command("conda activate lerobot", "stop") == (
        "conda activate lerobot && armlab stop"
    )


def test_remote_settings_come_from_remotes_yaml(cfg):
    paths.config_dir().mkdir(parents=True)
    (paths.config_dir() / "remotes.yaml").write_text(
        yaml.safe_dump(
            {"jet": {"ssh": "me@jet.local", "activate": "conda activate x", "port": 8100}}
        )
    )
    args = argparse.Namespace(host="jet", remote_env=None, device=None, port=None)
    assert remote._settings(args) == {
        "ssh": "me@jet.local", "activate": "conda activate x", "device": None, "port": 8100,
    }  # fmt: skip
    args = argparse.Namespace(host="other", remote_env=None, device="d", port=None)
    assert remote._settings(args)["ssh"] == "other"


def _remote_args(host="jet", **kw):
    base = dict(
        host=host, remote_env=None, device=None, port=None, local_port=None,
        no_start=False, stop_on_exit=False, no_browser=True, setup=False,
    )  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


@pytest.fixture
def fake_ssh(monkeypatch):
    calls = {"ssh": [], "popen": [], "tunnels": []}
    monkeypatch.setattr(remote.shutil, "which", lambda name: "/usr/bin/ssh")
    monkeypatch.setattr(remote, "_port_free", lambda port: True)
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda tunnel, port: True)
    monkeypatch.setattr(
        remote,
        "_panel_link",
        lambda host, activate, port, local: f"http://127.0.0.1:{local}/#pair=test",
    )
    monkeypatch.setattr(remote.subprocess, "call", lambda argv: calls["ssh"].append(argv) or 0)

    class Tunnel:
        def __init__(self, argv):
            calls["popen"].append(argv)
            calls["tunnels"].append(self)
            self.killed = False
            self.interrupted = False

        def poll(self):
            return None

        def wait(self, timeout=None):
            if timeout is None and not self.killed and not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt  # the user pressed Ctrl-C while the tunnel runs
            if timeout is not None and not self.killed:
                raise remote.subprocess.TimeoutExpired("ssh", timeout)
            return 0

        def terminate(self):
            pass

        def kill(self):
            self.killed = True

    monkeypatch.setattr(remote.subprocess, "Popen", lambda argv: Tunnel(argv))
    calls["tunnel_class"] = Tunnel
    return calls


def test_connect_checks_the_local_port_before_starting_the_agent(cfg, fake_ssh, monkeypatch):
    monkeypatch.setattr(remote, "_port_free", lambda port: False)
    assert remote.run(_remote_args()) == 1
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_rejects_a_host_that_looks_like_an_option(cfg, fake_ssh):
    assert remote.run(_remote_args(host="-oProxyCommand=x")) == 2
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_ctrl_c_closes_the_tunnel_and_kills_a_stuck_one(cfg, fake_ssh, capsys):
    # Ctrl-C arrives in tunnel.wait(); terminate() is not enough, so wait(5) times out -> kill()
    assert remote.run(_remote_args()) == 0
    (start,) = fake_ssh["ssh"]
    assert start[-3] == "--" and start[-2] == "jet"
    assert fake_ssh["popen"][0][-2:] == ["--", "jet"]
    assert fake_ssh["tunnels"][0].killed
    assert "Traceback" not in capsys.readouterr().err


def test_connect_ctrl_c_while_starting_the_agent_exits_cleanly(cfg, fake_ssh, monkeypatch):
    def interrupted(argv):
        raise KeyboardInterrupt

    monkeypatch.setattr(remote.subprocess, "call", interrupted)
    assert remote.run(_remote_args()) == 130
    assert fake_ssh["popen"] == []


@pytest.mark.skipif(sys.platform == "win32", reason="systemd unit: POSIX paths and quoting")
def test_service_unit_runs_this_python_and_stops_gently():
    unit = service.render("so101", 8001)
    assert f"ExecStart={sys.executable} -m armlab.agent --device so101 --port 8001" in unit
    assert "KillSignal=SIGTERM" in unit and "TimeoutStopSec=330" in unit


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_start_status_stop_in_the_background(cfg, capsys):
    port = str(_free_port())
    try:
        assert main(["start", "--device", "mock", "--port", port]) == 0
        assert main(["start", "--device", "mock", "--port", port]) == 0  # already running
        assert main(["status"]) == 0
        assert "state DISCONNECTED" in capsys.readouterr().out
    finally:
        assert main(["stop", "--timeout", "20"]) == 0
    assert main(["status"]) == 3
    # stopped over the API (the path that also works on Windows), not by a signal
    log = (paths.default_log_dir() / "agent.log").read_text(encoding="utf-8")
    assert "shutdown requested by `armlab stop`" in log


def test_stop_waits_longer_than_the_agent_waits_for_a_save():
    from armlab import worker
    from armlab.cli import daemon

    assert daemon.STOP_TIMEOUT_S > worker.BG_SHUTDOWN_TIMEOUT_S + 15
    assert f"TimeoutStopSec={daemon.STOP_TIMEOUT_S:.0f}" in service.render("so101", None)


def test_dataset_command(cfg, capsys, monkeypatch):
    from armlab import datasets_tools
    from armlab.cli import dataset
    from armlab.jobs import busy_dataset

    root = cfg / "data" / "datasets"
    assert main(["dataset", "list", "--device", "mock"]) == 0
    assert "No datasets" in capsys.readouterr().out
    assert main(["dataset", "repair", "missing", "--device", "mock"]) == 2
    assert "no dataset at" in capsys.readouterr().err

    (root / "demo" / "meta").mkdir(parents=True)
    (root / "demo" / "meta" / "info.json").write_text(
        '{"total_episodes": 2, "total_frames": 60, "fps": 30, "features": {}}'
    )
    assert main(["dataset", "list", "--device", "mock"]) == 0
    assert "2 episodes" in capsys.readouterr().out

    (root / "odd" / "meta").mkdir(parents=True)
    (root / "odd" / "meta" / "info.json").write_text('{"fps": 30}')  # no totals
    assert main(["dataset", "list", "--device", "mock"]) == 0
    assert "?" in capsys.readouterr().out
    shutil.rmtree(root / "odd")

    seen = []

    def fake_repair(path, *, dry_run=False):
        assert busy_dataset(path.name)
        seen.append((path, dry_run))
        return datasets_tools.RepairReport(path, "repaired", kept=2, moved=["images"])

    monkeypatch.setattr(datasets_tools, "repair", fake_repair)
    assert main(["dataset", "repair", "demo", "--dry-run", "--device", "mock"]) == 0
    assert seen == [(root / "demo", True)]
    assert "Can be repaired: 2 episode(s) kept" in capsys.readouterr().out

    def fake_validate(path):
        assert busy_dataset(path.name)
        return datasets_tools.ValidationReport(path, episodes=2, problems=["bad video"])

    monkeypatch.setattr(datasets_tools, "validate", fake_validate)
    assert main(["dataset", "validate", "demo", "--device", "mock"]) == 1
    assert "problems found\n  bad video" in capsys.readouterr().out
    assert not busy_dataset("demo")

    # never touch the dataset a running agent is recording
    monkeypatch.setattr(dataset, "_recording_path", lambda args: (root / "demo").resolve())
    assert main(["dataset", "repair", "demo", "--device", "mock"]) == 2
    assert len(seen) == 1 and "recording this dataset" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["validate", "repair"])
@pytest.mark.parametrize("owner", ["command", "job"])
def test_dataset_command_reports_a_busy_dataset(cfg, capsys, monkeypatch, action, owner):
    from armlab import datasets_tools
    from armlab.jobs import Store, lock_dataset

    path = cfg / "data" / "datasets" / "demo"
    (path / "meta").mkdir(parents=True)
    monkeypatch.setattr("armlab.cli.dataset._recording_path", lambda args: None)

    def unexpected_call(*args, **kwargs):
        pytest.fail("a busy dataset reached the operation")

    monkeypatch.setattr(datasets_tools, action, unexpected_call)
    args = ["dataset", action, "demo", "--device", "mock"]
    if owner == "command":
        with lock_dataset(path):
            assert main(args) == 2
    else:
        Store().new("ssh_send", "demo", {})
        assert main(args) == 2
    assert "another job or command is working on 'demo'" in capsys.readouterr().err


def test_dataset_delete_restore_and_empty_trash(cfg, capsys, monkeypatch):
    root = cfg / "data" / "datasets"
    (root / "demo" / "meta").mkdir(parents=True)
    (root / "demo" / "meta" / "info.json").write_text('{"total_episodes": 1, "total_frames": 3}')
    assert main(["dataset", "delete", "other", "--device", "mock"]) == 2
    assert main(["dataset", "delete", "demo", "--device", "mock"]) == 0
    assert not (root / "demo").exists()
    capsys.readouterr()
    assert main(["dataset", "restore", "--device", "mock"]) == 0
    entry = capsys.readouterr().out.strip()
    assert main(["dataset", "restore", entry, "--device", "mock"]) == 0
    assert (root / "demo").is_dir()
    assert main(["dataset", "delete", "demo", "--device", "mock"]) == 0
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert main(["dataset", "empty-trash", "--device", "mock"]) == 1
    assert list((root / ".trash").iterdir())
    assert main(["dataset", "empty-trash", "--yes", "--device", "mock"]) == 0
    assert not list((root / ".trash").iterdir())


def test_doctor_prints_ascii_where_the_console_cannot_show_marks(cfg, capsys, monkeypatch):
    monkeypatch.setattr(doctor.oscompat, "can_print", lambda text, stream=None: False)
    doctor.run(argparse.Namespace(device="examples/devices/so101.yaml"))
    out = capsys.readouterr().out
    assert "✓" not in out and "✗" not in out and "→" not in out
    assert "\nX " in out and "-> " in out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is a hard kill on Windows")
def test_sigterm_still_parks_the_arm(cfg):
    """uvicorn re-raises SIGTERM after shutting down, which killed the agent before the worker
    parked the arm (the follower stayed locked). A systemd stop and `kill` must park it."""
    import json
    import os
    import signal
    import time
    import urllib.request
    from http.cookiejar import CookieJar

    from websockets.sync.client import connect

    from armlab import oscompat
    from armlab.cli import daemon, panel
    from armlab.web.sessions import SUBPROTOCOL, TAB_HEADER

    port = _free_port()
    assert main(["start", "--device", "mock", "--port", str(port)]) == 0
    pid = json.loads(daemon.pid_file().read_text(encoding="utf-8"))["pid"]
    try:
        origin = f"http://127.0.0.1:{port}"
        ticket = panel.panel_url(port).partition("#pair=")[2]
        jar = CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        headers = {"Origin": origin, "Content-Type": "application/json"}

        def post(path, body):
            req = urllib.request.Request(
                origin + path, data=json.dumps(body).encode(), headers=headers
            )
            with opener.open(req, timeout=5) as response:
                return json.load(response)

        headers[TAB_HEADER] = post("/api/session", {"ticket": ticket})["tab"]
        cookie = next(c for c in jar if c.path == "/ws")
        with connect(
            origin.replace("http:", "ws:") + "/ws",
            origin=origin,
            subprotocols=[SUBPROTOCOL, headers[TAB_HEADER]],
            additional_headers={"Cookie": f"{cookie.name}={cookie.value}"},
        ) as socket:
            assert not json.loads(socket.recv(timeout=5))["operator"]
            assert post("/api/session/take", {})["ok"]
            for kind in ("connect", "rest_save"):
                assert post("/api/cmd", {"type": kind})["type"] == "ack"
                time.sleep(0.5)
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 20
        while oscompat.pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not oscompat.pid_alive(pid)
    finally:
        if oscompat.pid_alive(pid):
            oscompat.hard_kill(pid)
        daemon.pid_file().unlink(missing_ok=True)
    log = (paths.default_log_dir() / "agent.log").read_text(encoding="utf-8")
    assert "exit: parking to rest pose" in log and "worker stopped" in log


def test_connect_refuses_an_incompatible_agent_and_closes_tunnel(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args: False)

    def unexpected_pairing(*args):
        pytest.fail("requested pairing before verifying the forwarded agent")

    monkeypatch.setattr(remote, "_panel_link", unexpected_pairing)
    assert remote.run(_remote_args(port=8123, local_port=8124, no_start=True)) == 1
    assert fake_ssh["ssh"] == []
    assert "127.0.0.1:8124:127.0.0.1:8123" in fake_ssh["popen"][0]
    assert fake_ssh["tunnels"][0].killed
    assert "check the SSH host" in capsys.readouterr().err


def test_connect_setup_runs_the_setup_page_as_the_tunnels_terminal_and_never_starts_an_agent(
    cfg, fake_ssh, monkeypatch
):
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args, **kw: kw.get("setup") is True)
    monkeypatch.setattr(remote, "_remote_device", lambda target, activate: None)
    assert remote.run(_remote_args(setup=True, port=8123, local_port=8124)) == 0
    assert fake_ssh["ssh"] == []  # no `armlab start`, no `armlab stop`: an arm is never parked
    argv = fake_ssh["popen"][0]
    assert argv[:2] == ["ssh", "-tt"] and "-N" not in argv
    assert "127.0.0.1:8124:127.0.0.1:8123" in argv
    assert argv[-3:-1] == ["--", "jet"]
    assert argv[-1] == "armlab setup --web --no-open --exit-when-closed --port 8123"


def test_connect_setup_refuses_while_an_agent_runs_there_before_opening_a_tunnel(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(remote, "_remote_device", lambda target, activate: "orin-so101")
    assert remote.run(_remote_args(setup=True)) == 1
    assert fake_ssh["popen"] == [] and fake_ssh["ssh"] == []  # no tunnel, no stop
    assert "armlab stop" in capsys.readouterr().err


def test_waiting_for_the_setup_page_never_accepts_an_agent(monkeypatch):
    import io
    import json

    answers = {"setup": False}

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def open(self, url, timeout):
            return Reply(json.dumps({"panel_protocol": remote.PANEL_PROTOCOL, **answers}).encode())

    class Live:
        def poll(self):
            return None

    monkeypatch.setattr(remote, "local_opener", lambda: Opener())
    assert remote._wait_for_tunnel(Live(), 8000) is True  # a normal connect takes an agent
    assert remote._wait_for_tunnel(Live(), 8000, 1, setup=True) is False
    answers["setup"] = True
    assert remote._wait_for_tunnel(Live(), 8000, 1, setup=True) is True
    assert remote._wait_for_tunnel(Live(), 8000) is False  # and never the setup page
    answers.clear()  # an older remote (before 16 December) does not say which it is
    assert remote._wait_for_tunnel(Live(), 8000, 1, setup=True) is True
    assert remote._wait_for_tunnel(Live(), 8000) is True


def test_connect_setup_refuses_to_be_combined_with_start_or_stop_options(cfg, fake_ssh):
    for extra in ({"no_start": True}, {"stop_on_exit": True}):
        assert remote.run(_remote_args(setup=True, **extra)) == 2
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_setup_says_what_to_do_when_the_setup_page_does_not_come_up(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args, **kw: False)
    monkeypatch.setattr(remote, "_remote_device", lambda target, activate: None)
    assert remote.run(_remote_args(setup=True)) == 1
    assert "already running" in capsys.readouterr().err
    assert fake_ssh["tunnels"][0].killed


def test_connect_setup_explains_a_missing_armlab_on_the_remote(cfg, fake_ssh, monkeypatch, capsys):
    # The remote shell answered 127: no `activate` reached it (e.g. ARMLAB_CONFIG_DIR pointed at
    # another config folder, so remotes.yaml was not read).
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args, **kw: False)
    monkeypatch.setattr(remote, "_remote_device", lambda target, activate: None)
    monkeypatch.setattr(fake_ssh["tunnel_class"], "poll", lambda self: 127)
    assert remote.run(_remote_args(setup=True)) == 127
    err = capsys.readouterr().err
    assert "was not found on the remote" in err and "remotes.yaml" in err
    assert "ARMLAB_CONFIG_DIR" in err


def test_connect_requests_pairing_for_forwarded_port(monkeypatch):
    calls = []
    key = "x" * 43
    expected = f"http://127.0.0.1:8124/#pair={key}"
    reply = remote.subprocess.CompletedProcess([], 0, expected + "\n", "")

    def fake_run(command, **kwargs):
        calls.append(command)
        return reply

    monkeypatch.setattr(remote.subprocess, "run", fake_run)
    assert remote._panel_link("jet", None, 8123, 8124) == expected
    assert "StrictHostKeyChecking=yes" in calls[0]
    assert calls[0][-3:] == ["--", "jet", "armlab panel --url --port 8123 --local-port 8124"]
    reply.stdout = expected.replace(":8124", ":8123")
    assert remote._panel_link("jet", None, 8123, 8124) is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process table")
def test_a_stale_pid_file_never_stops_an_unrelated_process(cfg, capsys):
    """After a power cut agent.json can name a PID that now belongs to another program."""
    import subprocess

    from armlab.cli import daemon

    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        daemon.pid_file().parent.mkdir(parents=True, exist_ok=True)
        daemon.pid_file().write_text(
            json.dumps({"pid": other.pid, "port": 8999, "stop_token": "x"}), encoding="utf-8"
        )
        assert daemon._read_pid() is None
        assert daemon.stop(argparse.Namespace(timeout=1)) == 0
        assert "not running" in capsys.readouterr().out
        assert other.poll() is None  # still alive: it was never signalled
    finally:
        other.kill()
        other.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process table")
def test_a_pid_file_whose_process_identity_changed_is_stale(cfg, monkeypatch):
    from armlab.cli import daemon

    daemon.pid_file().parent.mkdir(parents=True, exist_ok=True)
    daemon.pid_file().write_text(
        json.dumps({"pid": os.getpid(), "port": 8999, "identity": "an earlier process"}),
        encoding="utf-8",
    )
    agent = ("now", f"{sys.executable} -m armlab.agent --port 8999")
    monkeypatch.setattr(daemon.oscompat, "_process_record", lambda pid: agent)
    assert daemon._read_pid() is None  # same command, other start time: a reused PID
    monkeypatch.setattr(daemon.oscompat, "_process_record", lambda pid: True)
    kept = daemon._read_pid()  # unreadable process table: keep the record, but unverified
    assert kept is not None and kept["verified"] is False

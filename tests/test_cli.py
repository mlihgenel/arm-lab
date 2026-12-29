"""The `armlab` command: setup, doctor, devices, remote helpers, service unit, start/stop."""

from __future__ import annotations

import argparse
import inspect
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


def test_doctor_checks_the_simulated_arm_of_a_computer_without_arms(cfg, monkeypatch):
    """`armlab start --sim` runs there too, without a device file."""
    monkeypatch.setattr("armlab.config.sim_available", lambda: True)
    checks = {c.id: c for c in doctor.collect(None, sim=True)}
    assert checks["device_file"].status == "ok" and "sim" in checks["device_file"].detail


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
        ("0.4.4", False, doctor.FAIL, "not supported"),
        ("0.7.1", True, doctor.OK, "0.7.1"),
    ],
)
def test_doctor_checks_the_lerobot_version(cfg, monkeypatch, installed, sdk_found, status, text):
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
    assert doctor._python_check((3, 11)).status == doctor.FAIL
    assert doctor._python_check((3, 12)).status == doctor.OK
    assert doctor._python_check((3, 14)).status == doctor.WARN


def test_an_older_python_is_told_what_to_do(monkeypatch, capsys):
    """After `git pull` in an environment of arm-lab 0.2: pip checks the Python only when it
    installs, so the command itself must say it, whatever it was asked to do."""
    monkeypatch.setattr(sys, "version_info", (3, 10, 12))
    for words in (["restart"], ["--help"], []):
        assert main(words) == 1
        text = capsys.readouterr().err
        assert "needs Python 3.12" in text and "3.10" in text
        assert "make arms" in text and "git checkout v0.2.0" in text


def test_an_older_python_can_read_the_file_that_says_so():
    import ast

    import armlab
    import armlab.cli

    for module in (armlab, armlab.cli):
        source = Path(module.__file__).read_text(encoding="utf-8")
        ast.parse(source, feature_version=(3, 10))
        outside = [n for n in ast.parse(source).body if isinstance(n, ast.Import | ast.ImportFrom)]
        names = {a.name for n in outside if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module for n in outside if isinstance(n, ast.ImportFrom)}
        assert names <= {"__future__", "argparse", "sys", "armlab", "importlib.metadata"}


def test_devices_lists_builtin_mock(cfg, capsys):
    assert main(["devices"]) == 0
    assert "mock" in capsys.readouterr().out


def test_remote_command_quotes_and_activates():
    cmd = remote.remote_command(None, "start", "--device", "my arm")
    assert cmd.endswith(" armlab start --device 'my arm'")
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
    # Never run a real SSH status probe in these tunnel simulations.
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": False if spec.setup else True if calls["ssh"] else None,
            "port": spec.port,
            "device": "mock" if calls["ssh"] else None,
        },
    )
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda tunnel, port: True)
    monkeypatch.setattr(
        remote,
        "_panel_link",
        lambda host, activate, port, local, **kw: f"http://127.0.0.1:{local}/#pair=test",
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
@pytest.mark.parametrize("end", ["parks", "estop on the way", "ctrl-c on the way"])
def test_sigterm_still_parks_the_arm(cfg, end):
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
            if end != "parks":
                assert post("/api/cmd", {"type": "teleop_start"})["type"] == "ack"
                time.sleep(1.5)
            os.kill(pid, signal.SIGTERM)
            if end != "parks":  # the arm is on its way for seconds: the panel must still reach it
                while (daemon.status_json(port) or {}).get("state") != "PARKING":
                    time.sleep(0.02)
                if end == "ctrl-c on the way":
                    os.kill(pid, signal.SIGINT)
                else:
                    assert post("/api/estop", {})["type"] == "ack"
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
    assert ("exit park aborted" in log) is (end != "parks")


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
    monkeypatch.setattr(remote, "probe_remote", lambda spec, **kw: {"running": False})
    assert remote.run(_remote_args(setup=True, port=8123, local_port=8124)) == 0
    assert fake_ssh["ssh"] == []  # no `armlab start`, no `armlab stop`: an arm is never parked
    argv = fake_ssh["popen"][0]
    assert argv[:2] == ["ssh", "-tt"] and "-N" not in argv
    assert "127.0.0.1:8124:127.0.0.1:8123" in argv
    assert argv[-3:-1] == ["--", "jet"]
    assert argv[-1].endswith(" armlab setup --web --no-open --exit-when-closed --port 8123")


def test_connect_setup_refuses_while_an_agent_runs_there_before_opening_a_tunnel(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {"running": True, "device": "bench-so101", "recording": False},
    )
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
    monkeypatch.setattr(remote, "probe_remote", lambda spec, **kw: {"running": False})
    assert remote.run(_remote_args(setup=True)) == 1
    assert "already running" in capsys.readouterr().err
    assert fake_ssh["tunnels"][0].killed


def test_connect_setup_explains_a_missing_armlab_on_the_remote(cfg, fake_ssh, monkeypatch, capsys):
    # The remote shell answered 127: no `activate` reached it (e.g. ARMLAB_CONFIG_DIR pointed at
    # another config folder, so remotes.yaml was not read).
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args, **kw: False)
    monkeypatch.setattr(remote, "probe_remote", lambda spec, **kw: {"running": False})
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
    assert calls[0][-3:-1] == ["--", "jet"]
    assert calls[0][-1].endswith(" armlab panel --url --port 8123 --local-port 8124")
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


def test_doctor_panel_port_is_the_running_agents_actual_port(cfg, monkeypatch):
    monkeypatch.setattr(doctor, "_port_in_use", lambda port: True)
    raw = doctor.report("mock")
    masked = doctor.report("mock", serving_port=8123, redact=True)
    assert raw.keys() == masked.keys()
    raw_rows = {row["id"]: row for row in raw["checks"]}
    panel_rows = {row["id"]: row for row in masked["checks"]}
    assert raw_rows.keys() == panel_rows.keys()
    assert all(row.keys() == raw_rows[key].keys() for key, row in panel_rows.items())
    assert raw_rows["server_port"]["status"] == "warn"
    assert panel_rows["server_port"]["status"] == "ok"
    assert "8123" in panel_rows["server_port"]["detail"]
    assert not panel_rows["server_port"]["fix"]
    assert str(cfg) not in json.dumps(masked)
    assert str(paths.BUILTIN_DEVICES / "mock.yaml") not in json.dumps(masked)


def test_doctor_panel_report_masks_paths_and_credentials_not_check_shape(cfg, monkeypatch):
    path = r"C:\Agent\private\profile.yaml"
    secret = "hf_AbCdEfGhIjKlMnOp12345"
    check = doctor.Check(
        doctor.FAIL,
        "Device file",
        f"{path}: token={secret}",
        f"check {path.lower().replace(chr(92), '/')} then retry",
        (path,),
    )
    monkeypatch.setattr(doctor, "collect", lambda *a, **kw: [check])
    raw = doctor.report("mock")["checks"][0]
    masked = doctor.report("mock", redact=True)["checks"][0]
    assert raw.keys() == masked.keys()
    assert raw["id"] == masked["id"] == "device_file"
    assert secret in raw["detail"] and path in raw["detail"]
    assert secret not in masked["detail"] and path not in masked["detail"]
    assert "[local path]" in masked["detail"] and "[local path]" in masked["fix"]


def test_doctor_panel_report_names_the_folder_to_fix(cfg, monkeypatch):
    data = paths.data_dir()
    check = doctor.Check(
        doctor.FAIL, "Data folder", f"{data}: no write permission", f"make {data} writable"
    )
    monkeypatch.setattr(doctor, "collect", lambda *a, **kw: [check])
    row = doctor.report("mock", redact=True)["checks"][0]
    assert str(data) not in json.dumps(row)
    assert row["detail"] == "[data folder]: no write permission"
    assert row["fix"] == "make [data folder] writable"


def test_mask_paths_labels_keep_job_masking_unchanged(tmp_path):
    from armlab.jobs import mask_paths

    folder = tmp_path / "data"
    text = f"{folder}/x and {Path.home()}/y"
    assert mask_paths(text, folder) == "[local path]/x and [local path]/y"
    assert mask_paths(text, labels={folder: "[data folder]", Path.home(): "~"}) == (
        "[data folder]/x and ~/y"
    )


def test_running_mock_agent_serves_masked_doctor_report_at_its_override_port(cfg):
    import http.cookiejar
    import urllib.request

    from armlab.cli import panel
    from armlab.web.sessions import TAB_HEADER

    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    try:
        assert main(["start", "--device", "mock", "--port", str(port)]) == 0
        ticket = panel.panel_url(port).split("#pair=", 1)[1]
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )
        pairing = urllib.request.Request(
            origin + "/api/session",
            data=json.dumps({"ticket": ticket}).encode(),
            headers={"Origin": origin, "Content-Type": "application/json"},
        )
        with opener.open(pairing, timeout=5) as response:
            tab = json.load(response)["tab"]
        request = urllib.request.Request(
            origin + "/api/doctor", data=b"", headers={"Origin": origin, TAB_HEADER: tab}
        )
        with opener.open(request, timeout=5) as response:
            report = json.load(response)["report"]
        row = next(c for c in report["checks"] if c["id"] == "server_port")
        assert row["status"] == "ok" and str(port) in row["detail"]
        assert str(cfg) not in json.dumps(report)
        assert report["ok"]
    finally:
        assert main(["stop", "--timeout", "20"]) == 0


def test_status_json_uses_daemon_record_device_and_reports_finalizing_recording(
    cfg, monkeypatch, capsys
):
    from armlab.cli import daemon

    entry = paths.resolve_device("mock")
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"port": 8123, "device_path": str(entry.path)})
    monkeypatch.setattr(
        daemon,
        "status_json",
        lambda *a, **kw: {
            "type": "status",
            "state": "ERROR",
            "job": {"dataset": "take"},
            "versions": {"agent": "test"},
        },
    )
    monkeypatch.setattr(daemon, "_health_json", lambda p: {"panel_protocol": 1, "setup": False})
    assert main(["status", "--json", "--device", "mock"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["running"] and result["recording"] and result["device_matches"]
    assert (
        result["device"] == "mock" and result["port"] == 8123 and result["agent_version"] == "test"
    )
    assert "device_path" not in result and "stop_token" not in result


def test_status_json_service_agent_identity_is_unknown_and_empty_profile_needs_setup(
    cfg, monkeypatch
):
    from armlab.cli import daemon

    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    monkeypatch.setattr(daemon, "status_json", lambda *a, **kw: {"type": "status", "state": "IDLE"})
    monkeypatch.setattr(daemon, "_health_json", lambda p: {"panel_protocol": 1, "setup": False})
    result = daemon.status_report("mock", 8123)
    assert result["running"] and result["device"] is None and result["device_matches"] is None
    assert result["recording"] is False
    monkeypatch.setattr(daemon, "status_json", lambda *a, **kw: None)
    monkeypatch.setattr(daemon, "_health_json", lambda p: None)
    monkeypatch.setattr(daemon.oscompat, "port_free", lambda p: True)
    result = daemon.status_report(None, 8123)
    assert not result["running"] and result["setup_required"] and not result["profile_available"]
    paths.config_dir().mkdir()
    (paths.config_dir() / "config.yaml").write_text("- malformed\n")
    assert not daemon.status_report(None, 8123)["setup_required"]


def test_remote_probe_reads_structured_status_and_uses_batch_mode_for_web(cfg, monkeypatch):
    calls = []
    spec = remote.RemoteSpec("jet", "conda activate lerobot", "so101", 8000, 8123, False)
    summary = {"running": True, "port": 8000, "device": "so101", "device_matches": True}

    def run(argv, **kwargs):
        calls.append(argv)
        return remote.subprocess.CompletedProcess(argv, 0, json.dumps(summary), "")

    monkeypatch.setattr(remote.subprocess, "run", run)
    assert remote.probe_remote(spec, web=True) == summary
    assert "BatchMode=yes" in calls[0] and "StrictHostKeyChecking=yes" in calls[0]
    assert (
        calls[0][-1] == "conda activate lerobot && armlab status --json --port 8000 --device so101"
    )


def test_remote_probe_falls_back_to_old_status_text(cfg, monkeypatch):
    spec = remote.RemoteSpec("jet", None, None, 8000, 8123, False)
    replies = iter(
        [
            remote.subprocess.CompletedProcess([], 2, "", "unrecognized arguments: --json"),
            remote.subprocess.CompletedProcess(
                [], 0, "Agent running: pid 101, device bench, port 8000, state IDLE", ""
            ),
        ]
    )
    monkeypatch.setattr(remote.subprocess, "run", lambda *a, **kw: next(replies))
    summary = remote.probe_remote(spec)
    assert summary["legacy"] and summary["device"] == "bench" and summary["recording"] is False


def test_connect_reports_running_device_without_remotes_device_setting(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": True,
            "port": spec.port,
            "device": "actual-arm",
            "agent_version": "1.2.3",
        },
    )
    assert remote.run(_remote_args()) == 0
    assert "actual-arm" in capsys.readouterr().out
    assert fake_ssh["ssh"] == []  # reuse even though remotes.yaml has no device
    assert len(fake_ssh["popen"]) == 1


def test_connect_refuses_unknown_service_identity_for_requested_device(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": True,
            "port": spec.port,
            "device": None,
            "device_matches": None,
        },
    )
    assert remote.run(_remote_args(device="so101")) == 1
    assert "Device unknown" in capsys.readouterr().err
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_refuses_incompatible_protocol_before_opening_tunnel(
    cfg, fake_ssh, monkeypatch, capsys
):
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": False,
            "port": spec.port,
            "panel_protocol": 999,
            "profile_available": True,
        },
    )
    assert remote.run(_remote_args()) == 1
    assert "incompatible" in capsys.readouterr().err
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_refuses_access_denied_without_start_or_tunnel(cfg, fake_ssh, monkeypatch, capsys):
    from armlab.cli.launch_common import LaunchError

    def refused(*args, **kwargs):
        raise LaunchError(
            "SSH access failed. Check login, key and host verification in a terminal.", 255
        )

    monkeypatch.setattr(remote, "probe_remote", refused)
    assert remote.run(_remote_args()) == 255
    assert "SSH access failed" in capsys.readouterr().err
    assert fake_ssh["ssh"] == [] and fake_ssh["popen"] == []


def test_connect_rechecks_device_after_start_before_tunnel(cfg, fake_ssh, monkeypatch, capsys):
    replies = iter(
        [
            {"running": False, "port": 8000, "profile_available": True},
            {"running": True, "port": 8000, "device": "other", "device_matches": False},
        ]
    )
    monkeypatch.setattr(remote, "probe_remote", lambda *a, **kw: next(replies))
    assert remote.run(_remote_args(device="so101")) == 1
    assert "other" in capsys.readouterr().err
    assert len(fake_ssh["ssh"]) == 1 and fake_ssh["popen"] == []


def test_connect_lifetime_lock_blocks_duplicate_tunnel_and_can_retry(cfg, fake_ssh, monkeypatch):
    monkeypatch.setattr(
        remote,
        "probe_remote",
        lambda spec, **kw: {
            "running": True,
            "port": spec.port,
            "device": "mock",
        },
    )
    with remote.open_connection(_remote_args(local_port=8123)) as opened:
        assert remote.run(_remote_args(local_port=8124)) == 1
        assert len(fake_ssh["popen"]) == 1 and not opened.tunnel.killed
    assert opened.tunnel.killed
    assert remote.run(_remote_args(local_port=8124)) == 0
    assert len(fake_ssh["popen"]) == 2


def test_only_a_genuinely_empty_profile_starts_the_simulated_arm(cfg):
    from armlab.cli import daemon
    from armlab.config import DEFAULT_PORT

    first = paths.practice_device()
    assert daemon._resolve(argparse.Namespace(device=None, port=None)) == (first, DEFAULT_PORT)
    assert daemon._resolve(argparse.Namespace(device=None, port=8123)) == (first, 8123)
    with pytest.raises(paths.DeviceNotFound):
        daemon._resolve(argparse.Namespace(device="missing", port=None))
    paths.config_dir().mkdir()
    (paths.config_dir() / "config.yaml").write_text("default_device: missing\n")
    with pytest.raises(paths.DeviceNotFound):
        daemon._resolve(argparse.Namespace(device=None, port=None))


def test_profileless_start_with_mock_sets_daemon_identity(cfg, monkeypatch, capsys):
    import http.cookiejar
    import urllib.request

    from websockets.sync.client import ClientConnection, connect

    from armlab.cli import daemon, panel
    from armlab.web.sessions import SUBPROTOCOL, TAB_HEADER

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")

    port = _free_port()
    try:
        assert main(["start", "--mock-setup", "--port", str(port)]) == 0
        report = daemon.status_report(None, port)
        first = paths.practice_device()
        assert report["running"] and not report["setup"] and report["setup_required"]
        assert report["mode"] == "run" and report["device"] == first.name
        info = json.loads(daemon.pid_file().read_text())
        assert info["mode"] == "run" and info["device_path"] == str(first.path)
        assert info["copy"] == daemon.this_copy()
        assert daemon.status_json(port)["mode"] == "run"

        origin = f"http://127.0.0.1:{port}"
        ticket = panel.panel_url(port).split("#pair=", 1)[1]
        cookies = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies)
        )

        def post(path, body, tab_token=None):
            headers = {"Origin": origin, "Content-Type": "application/json"}
            if tab_token is not None:
                headers[TAB_HEADER] = tab_token
            request = urllib.request.Request(
                origin + path, data=json.dumps(body).encode(), headers=headers
            )
            with opener.open(request, timeout=5) as response:
                return json.load(response)

        tab_token = post("/api/session", {"ticket": ticket})["tab"]
        cookie = "; ".join(f"{c.name}={c.value}" for c in cookies if c.path == "/ws")
        # With a full queue it does not see the answer to its close for 10 s. websockets before 14
        # does not take the argument.
        takes = inspect.signature(ClientConnection.__init__).parameters
        no_limit = {"max_queue": None} if "max_queue" in takes else {}
        with connect(
            f"ws://127.0.0.1:{port}/ws",
            origin=origin,
            subprotocols=[SUBPROTOCOL, tab_token],
            additional_headers={"Cookie": cookie},
            open_timeout=5,
            **no_limit,
        ) as ws:
            assert json.loads(ws.recv(timeout=5))["mode"] == "run"
            assert post("/api/session/take", {}, tab_token)["ok"]
            assert post("/api/setup/begin", {}, tab_token)["mode"] == "setup"
            assert daemon.status_report(None, port)["setup"]
            assert post(
                "/api/setup/ports/choose",
                {
                    "follower": "/dev/mock-follower",
                    "leader": "/dev/mock-leader",
                },
                tab_token,
            )["ok"]
            assert (
                post(
                    "/api/setup/save",
                    {
                        "name": "bench",
                        "follower_id": "f",
                        "leader_id": "l",
                    },
                    tab_token,
                )["mode"]
                == "run"
            )
            for _ in range(30):
                ws.send("ping")
                if json.loads(ws.recv(timeout=5))["mode"] == "run":
                    break
            else:
                pytest.fail("original websocket did not see run mode")
            assert main(["status", "--json", "--device", "bench", "--port", str(port)]) == 0
            result = json.loads(capsys.readouterr().out.splitlines()[-1])
            assert result["device_matches"] and result["device"] == "bench"
            assert result["state"] == "DISCONNECTED" and not result["setup"]
            updated = json.loads(daemon.pid_file().read_text())
            assert updated["device_path"] == str(paths.resolve_device("bench").path)
            assert updated["mode"] == "run" and updated["generation"] == 2
            assert updated["pid"] == info["pid"] and updated["stop_token"] == info["stop_token"]
            assert post("/api/setup/begin", {}, tab_token)["mode"] == "setup"
            assert daemon.status_report("bench", port)["setup"]
            assert post("/api/setup/cancel", {}, tab_token)["mode"] == "run"
            assert daemon.status_report("bench", port)["device_matches"]
    finally:
        assert main(["stop", "--timeout", "20"]) == 0


def test_daemon_mode_update_keeps_process_identity(cfg, monkeypatch):
    from armlab.cli import daemon

    monkeypatch.setattr(daemon.oscompat, "process_identity", lambda *args: "birth")
    info = {
        "pid": os.getpid(),
        "port": 8123,
        "stop_token": "private",
        "identity": "birth",
        "mode": "setup",
        "generation": 0,
        "device": None,
        "device_path": None,
    }
    daemon.pid_file().parent.mkdir(parents=True)
    daemon.pid_file().write_text(json.dumps(info))
    entry = paths.resolve_device("mock")
    daemon.update_agent_record(entry, "run", 1, port=8123, token="private", sim=False)
    updated = json.loads(daemon.pid_file().read_text())
    assert updated == {
        **info,
        "mode": "run",
        "generation": 1,
        "device": "mock",
        "device_path": str(entry.path),
    }
    with pytest.raises(OSError):
        daemon.update_agent_record(None, "setup", 2, port=8123, token="wrong", sim=False)
    assert json.loads(daemon.pid_file().read_text()) == updated


def test_status_declines_identity_during_handoff(cfg, monkeypatch):
    from armlab.cli import daemon

    entry = paths.resolve_device("mock")
    monkeypatch.setattr(
        daemon,
        "_read_pid",
        lambda: {"port": 8123, "device_path": str(entry.path), "mode": "run", "generation": 2},
    )
    monkeypatch.setattr(
        daemon,
        "status_json",
        lambda *args, **kw: {
            "type": "status",
            "state": "DISCONNECTED",
            "mode": "setup",
            "generation": 1,
            "transitioning": True,
        },
    )
    monkeypatch.setattr(
        daemon,
        "_health_json",
        lambda port: {
            "panel_protocol": 1,
            "setup": True,
            "mode": "setup",
            "generation": 1,
            "transitioning": True,
        },
    )
    report = daemon.status_report("mock", 8123)
    assert report["mode"] == "setup" and report["transitioning"]
    assert report["device_matches"] is None and report["device"] is None


def test_normal_remote_connect_accepts_new_profilesless_setup(cfg, fake_ssh, monkeypatch):
    initial = {
        "running": False,
        "port": 8000,
        "panel_protocol": remote.PANEL_PROTOCOL,
        "profile_available": False,
        "setup_required": True,
        "mode": None,
    }
    started = {
        **initial,
        "running": True,
        "setup": True,
        "mode": "setup",
        "agent_protocol": remote.PANEL_PROTOCOL,
    }
    monkeypatch.setattr(
        remote, "probe_remote", lambda *args, **kw: started if fake_ssh["ssh"] else initial
    )
    seen = []
    monkeypatch.setattr(remote, "_wait_for_tunnel", lambda *args, **kw: seen.append(kw) or True)
    assert main(["connect", "jet", "--no-browser"]) == 0
    assert len(fake_ssh["ssh"]) == 1 and "start" in fake_ssh["ssh"][0][-1]
    assert seen and seen[0].get("setup") is None


def test_explicit_unknown_remote_device_is_still_rejected():
    spec = remote.RemoteSpec("jet", None, "wanted", 8000, 8000, False)
    with pytest.raises(remote.LaunchError):
        remote.check_probe(
            spec,
            {
                "running": False,
                "port": 8000,
                "profile_available": False,
                "setup_required": True,
                "mode": None,
            },
        )


def test_serve_without_a_device_starts_the_simulated_arm_and_no_hardware(cfg, monkeypatch):
    from armlab.agent import __main__ as agent

    seen = []

    def fake_server(runtime, **kwargs):
        seen.append((runtime.mode_info()["mode"], runtime.entry.name, kwargs["port"]))
        runtime.shutdown()
        return 0

    monkeypatch.setattr(agent, "serve_runtime", fake_server)
    assert main(["serve", "--no-open", "--log-dir", "", "--port", "8123"]) == 0
    assert seen == [("run", paths.practice_device().name, 8123)]
    with pytest.raises(SystemExit) as exc:
        main(["serve", "--device", "missing", "--no-open", "--log-dir", ""])
    assert exc.value.code == 2

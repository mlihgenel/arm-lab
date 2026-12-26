"""Simulation selection never creates or connects a real follower."""

from __future__ import annotations

import argparse
import sys
from types import SimpleNamespace

import pytest
import yaml

from armlab import paths, serialports
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.cli import daemon, doctor, launcher, main, panel
from armlab.config import DeviceConfig, SafetyConfig, load_device
from armlab.hw import factory, lerobot_backend
from armlab.hw.mock import MockArm, MockCamera
from armlab.protocol import Command, CommandType


@pytest.fixture
def source(tmp_path, monkeypatch):
    for area in ("config", "data", "state"):
        monkeypatch.setenv(f"ARMLAB_{area.upper()}_DIR", str(tmp_path / area))
    data = load_device(paths.BUILTIN_DEVICES / "mock.yaml").model_dump()
    data["name"] = "bench"
    data["robot"].update(type="so101_follower", port="COM1", id="actual", usb_serial="F")
    data["teleop"].update(type="so101_leader", port="COM2", id="leader", usb_serial="L")
    data["cameras"]["front"].update(type="opencv", path="0")
    data["cameras"]["side"] = dict(data["cameras"]["front"], path="1")
    path = paths.devices_dir() / "bench.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_variant_preserves_source_and_uses_its_cameras(source):
    from armlab.config import sim_variant

    before = load_device(source)
    sim = sim_variant(before)
    assert sim.is_sim and not sim.is_mock
    assert sim.name == "bench-sim" and sim.robot.port == "sim://follower"
    assert sim.robot.id != before.robot.id and sim.robot.usb_serial is None
    assert (
        sim.teleop == before.teleop and sim.loop == before.loop and sim.datasets == before.datasets
    )
    assert {name: camera.path for name, camera in sim.cameras.items()} == {
        "front": "sim://gripper",
        "side": "sim://scene",
    }
    assert {camera.type for camera in sim.cameras.values()} == {"sim"}
    assert sim.cameras["front"].width == before.cameras["front"].width
    assert load_device(source) == before and before.robot.type == "so101_follower"
    assert sim_variant(sim) == sim


@pytest.mark.parametrize(
    "names, views",
    [
        (["front"], ["gripper"]),  # as before there was a second one, whatever its name
        (["wrist"], ["gripper"]),
        (["wrist", "front"], ["gripper", "scene"]),
        (["front", "wrist"], ["scene", "gripper"]),
        (["top", "Gripper_cam"], ["scene", "gripper"]),
        (["wrist_left", "wrist_right"], ["gripper", "scene"]),
        (["front", "side", "wrist"], ["gripper", "scene"]),  # the third is left out
    ],
)
def test_a_camera_named_after_the_wrist_is_the_one_on_the_gripper(source, names, views, caplog):
    from armlab.config import sim_variant

    device = load_device(source)
    camera = device.cameras["front"]
    device.cameras = {n: camera.model_copy(update={"path": str(i)}) for i, n in enumerate(names)}
    sim = sim_variant(device)
    assert [camera.path for camera in sim.cameras.values()] == [f"sim://{view}" for view in views]
    assert list(sim.cameras) == names[:2]
    assert ("'wrist'" in caplog.text) == (len(names) == 3)


def test_a_simulation_profile_can_have_both_cameras_once(source):
    from armlab.config import sim_variant

    data = sim_variant(load_device(source)).model_dump()
    assert len(DeviceConfig.model_validate(data).cameras) == 2
    for path in ("sim://gripper", "sim://side"):
        data["cameras"]["side"]["path"] = path
        with pytest.raises(ValueError, match="cameras"):
            DeviceConfig.model_validate(data)


def test_every_camera_of_a_profile_can_be_drawn():
    from armlab.config import SIM_CAMERAS
    from armlab.sim import scene

    assert set(SIM_CAMERAS) == set(scene.RECORDED_CAMERAS)


@pytest.mark.parametrize("bad", ["leader", "sim_camera", "real_camera", "mock_camera", "path"])
def test_invalid_sim_combinations(source, bad):
    data = load_device(source).model_dump()
    if bad == "leader":
        data["teleop"]["type"] = "sim"
    elif bad == "sim_camera":
        data["cameras"]["front"]["type"] = "sim"
    else:
        data["robot"].update(type="sim", id="sim", port="sim://follower", usb_serial=None)
        data["cameras"] = {"front": data["cameras"]["front"]}
        data["cameras"]["front"].update(type="sim" if bad == "path" else bad.split("_")[0])
    with pytest.raises(ValueError, match="teleop|cameras"):
        DeviceConfig.model_validate(data)


@pytest.mark.parametrize("change", [{"port": "COM1"}, {"usb_serial": "F"}, {"usb_serial": None}])
def test_variant_refuses_unverified_or_shared_leader(source, change):
    from armlab.config import sim_variant

    dev = load_device(source)
    for key, value in change.items():
        setattr(dev.teleop, key, value)
    with pytest.raises(ValueError, match="teleop"):
        sim_variant(dev)


def test_sim_port_and_rest_are_separate(source):
    assert serialports.present("sim://follower", [])
    assert serialports.serial_mismatch("sim://follower", "anything", []) is None
    entry = paths.resolve_device(str(source))
    assert paths.rest_pose_file(entry, sim=True) != paths.rest_pose_file(entry)


@pytest.fixture
def fake_backends(monkeypatch):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: True)
    calls = []

    def real(role, cfg, calibration_dir, cameras=None):
        assert role == "leader", "real follower created"
        assert cfg.port == "COM2"
        calls.append(role)
        arm = MockArm(role, cfg)
        original = arm.connect

        def connect():
            calls.append("leader connected")
            original()

        arm.connect = connect
        return arm

    def build_sim(robot, cameras):
        assert robot.port == "sim://follower"
        follower = MockArm("follower", robot)
        camera = MockCamera(next(iter(cameras.values()))) if cameras else None
        if camera:
            follower.camera = (next(iter(cameras)), camera)
            follower.extra_cameras = {n: MockCamera(c) for n, c in list(cameras.items())[1:]}
        return follower, camera

    monkeypatch.setattr(serialports, "list_ports", lambda: [])
    monkeypatch.setattr(lerobot_backend, "LeRobotArm", real)
    monkeypatch.setitem(sys.modules, "armlab.hw.sim", SimpleNamespace(build_sim=build_sim))
    return calls


@pytest.mark.parametrize("mock_leader", [False, True])
def test_factory_only_builds_real_leader(source, fake_backends, mock_leader):
    from armlab.config import sim_variant

    dev = load_device(source)
    if mock_leader:
        dev.teleop = load_device(paths.BUILTIN_DEVICES / "mock.yaml").teleop
    follower, leader, _ = factory.build_backends(sim_variant(dev))
    assert isinstance(follower, MockArm) and isinstance(leader, MockArm)
    assert fake_backends == ([] if mock_leader else ["leader"])


def test_runtime_keeps_sim_and_blocks_profile_mutation(source, fake_backends, monkeypatch):
    plugged = serialports.SerialPort(device="COM2", description="", serial_number="L")
    monkeypatch.setattr(serialports, "list_ports", lambda: [plugged])
    entry = paths.resolve_device(str(source))
    before = source.read_bytes()
    runtime = AgentRuntime.running(entry, SafetyConfig(), sim=True)
    try:
        runtime.start()
        assert runtime.public_config()["sim"] is True
        assert runtime.snapshot().sim is True
        assert runtime._build_worker(entry).device.is_sim
        with pytest.raises(RuntimeConflict, match="Simulation"):
            runtime.begin_setup()
        with pytest.raises(RuntimeConflict, match="Simulation"):
            runtime.save_settings({}, "ignored")
        # The first connection waits until torch and LeRobot were read from the disk.
        reply = runtime.submit(Command(type=CommandType.CONNECT)).result(30)
        assert reply.type == "ack"
        assert "leader connected" in fake_backends
        assert source.read_bytes() == before
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("sim", [False, True])
def test_open_refuses_opposite_mode_even_after_start_race(source, monkeypatch, sim):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: True)
    record = {"pid": 1, "port": 8123, "device_path": str(source), "sim": not sim}
    record["copy"] = daemon.this_copy()
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: {"state": "IDLE", "sim": not sim})
    monkeypatch.setattr(panel, "run", lambda a: pytest.fail("wrong agent opened"))
    if sim:  # not asked for, the simulation that runs is opened: the panel changes between the two
        with pytest.raises(launcher.LaunchError, match="[Ss]im"):
            with launcher.local_launch(str(source), 8123, sim=sim):
                pytest.fail("opened opposite agent")
    records = iter([None, record])
    monkeypatch.setattr(daemon, "_read_pid", lambda: next(records))
    monkeypatch.setattr(daemon, "start", lambda args: 0)
    monkeypatch.setattr(launcher, "_running_agent", lambda: next(records))
    monkeypatch.setattr("armlab.oscompat.port_free", lambda port: True)
    with pytest.raises(launcher.LaunchError, match="[Ss]im"):
        with launcher.local_launch(str(source), 8123, sim=sim):
            pytest.fail("opened race winner")


@pytest.mark.parametrize("sim", [False, True])
def test_daemon_refuses_opposite_mode(source, monkeypatch, sim):
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"pid": 1, "port": 8123, "sim": not sim})
    args = argparse.Namespace(device=str(source), port=8123, safety=None, sim=sim)
    assert daemon._start(args) != 0


def test_restart_keeps_sim_and_source(source, monkeypatch):
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"sim": True, "device_path": str(source)})
    monkeypatch.setattr(daemon, "stop", lambda args: 0)
    calls = []
    monkeypatch.setattr(daemon, "start", lambda args: calls.append(args) or 0)
    assert daemon.restart(argparse.Namespace(device=None, port=None, safety=None, sim=False)) == 0
    assert calls[0].sim and calls[0].device == str(source)


def test_missing_mujoco_refuses_before_spawning(source, monkeypatch, capsys):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: False)
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: None)
    monkeypatch.setattr("armlab.oscompat.detached_popen", lambda *a, **k: pytest.fail("spawned"))
    assert main(["start", "--device", str(source), "--sim"]) != 0
    assert config.SIM_INSTALL in capsys.readouterr().err


def test_sim_doctor_checks_only_real_leader(source, monkeypatch):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: True)
    monkeypatch.setattr(serialports, "list_ports", lambda: [])
    checks = {c.name for c in doctor.collect(str(source), sim=True, serving_port=8123)}
    assert "MuJoCo" in checks and "leader port" in checks and "leader calibration" in checks
    assert (
        not {"follower port", "follower calibration", "camera front", "calibration span"} & checks
    )


def test_restart_sim_does_not_park_running_real_agent(source, monkeypatch):
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"sim": False, "device_path": str(source)})
    monkeypatch.setattr(daemon, "stop", lambda args: pytest.fail("real agent stopped"))
    args = argparse.Namespace(device=str(source), port=8123, safety=None, sim=True)
    assert daemon.restart(args) != 0


def test_start_does_not_reuse_other_sim_profile(source, monkeypatch):
    monkeypatch.setattr(
        daemon,
        "_read_pid",
        lambda: {
            "pid": 1,
            "port": 8123,
            "sim": True,
            "device_path": str(source.with_name("other.yaml")),
        },
    )
    args = argparse.Namespace(device=str(source), port=8123, safety=None, sim=True)
    assert daemon._start(args) != 0


def test_sim_start_spawns_with_flag_and_records_mode(source, monkeypatch):
    import json

    from armlab import config, oscompat

    monkeypatch.setattr(config, "sim_available", lambda: True)
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    replies = iter([None, {"type": "status", "sim": True}])
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: next(replies))
    commands = []
    monkeypatch.setattr(
        oscompat,
        "detached_popen",
        lambda cmd, **kw: commands.append(cmd) or SimpleNamespace(pid=1, poll=lambda: None),
    )
    monkeypatch.setattr(oscompat, "process_identity", lambda *a: "birth")
    assert main(["start", "--device", str(source), "--sim", "--port", "8123"]) == 0
    assert "--sim" in commands[0]
    assert json.loads(daemon.pid_file().read_text())["sim"] is True


def test_status_compares_simulation_mode(source, monkeypatch):
    monkeypatch.setattr(
        daemon, "_read_pid", lambda: {"port": 8123, "sim": True, "device_path": str(source)}
    )
    monkeypatch.setattr(
        daemon, "status_json", lambda *a, **k: {"type": "status", "sim": True, "state": "IDLE"}
    )
    monkeypatch.setattr(daemon, "_health_json", lambda p: {"sim": True, "mode": "run"})
    assert daemon.status_report(str(source), 8123, sim=True)["device_matches"] is True
    assert daemon.status_report(str(source), 8123)["device_matches"] is False


def test_sim_without_profile_opens_the_simulated_arm_and_no_setup(tmp_path, monkeypatch):
    from armlab import config
    from armlab.agent import __main__ as agent

    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(config, "sim_available", lambda: True)
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    served = []
    monkeypatch.setattr(agent, "serve_runtime", lambda runtime, *a, **k: served.append(runtime))
    main(["serve", "--sim", "--no-open", "--log-dir", ""])
    (runtime,) = served
    assert (runtime.entry.name, runtime.sim, runtime.mode_info()["mode"]) == ("sim", True, "run")


def test_builtin_sim_has_writable_rest_location(source):
    entry = paths.resolve_device(str(paths.BUILTIN_DEVICES / "sim.yaml"))
    assert paths.rest_pose_file(entry, sim=True).parent == paths.devices_dir()


def test_restart_native_sim_freezes_mode_before_stopping(source, monkeypatch):
    from armlab import config

    monkeypatch.setattr(config, "sim_available", lambda: True)
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    monkeypatch.setattr(daemon, "stop", lambda args: 0)
    launched = []
    monkeypatch.setattr(daemon, "start", lambda args: launched.append(args) or 0)
    assert daemon.restart(argparse.Namespace(device="sim", port=None, safety=None, sim=False)) == 0
    assert launched[0].sim is True


def test_sim_stop_refuses_inconsistent_live_mode(monkeypatch):
    monkeypatch.setattr(daemon, "_read_pid", lambda: {"pid": 1, "port": 8123, "sim": True})
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: {"type": "status", "sim": False})
    monkeypatch.setattr(
        daemon.oscompat, "send_terminate", lambda *a: pytest.fail("real agent stopped")
    )
    assert daemon.stop(argparse.Namespace(sim_only=True, timeout=0)) != 0


def test_serve_uses_sim_runtime(source, fake_backends, monkeypatch):
    from armlab.agent import __main__ as agent

    def serve(runtime, **kwargs):
        try:
            assert runtime.public_config()["sim"]
            assert runtime._worker.device.robot.port == "sim://follower"
            assert runtime._worker.device.teleop.port == "COM2"
            return 0
        finally:
            runtime.shutdown()

    monkeypatch.setattr(agent, "serve_runtime", serve)
    assert main(["serve", "--device", str(source), "--sim", "--log-dir", "", "--no-open"]) == 0
    assert fake_backends == ["leader"]


def test_open_passes_sim_to_start_and_pairs_only_matching_agent(source, monkeypatch):
    record = None
    calls = []

    def start(args):
        nonlocal record
        assert args.sim is True
        record = {"pid": 1, "port": 8123, "device_path": args.device, "sim": True}
        return 0

    monkeypatch.setattr(daemon, "start", start)
    monkeypatch.setattr(daemon, "_read_pid", lambda: record)
    monkeypatch.setattr(daemon, "status_json", lambda *a, **k: {"type": "status", "sim": True})
    monkeypatch.setattr(daemon.oscompat, "port_free", lambda p: True)
    monkeypatch.setattr(panel, "run", lambda args: calls.append(args.port) or 0)
    assert main(["open", "--local", str(source), "--sim", "--port", "8123"]) == 0
    assert calls == [8123]


@pytest.mark.parametrize("command", [["service", "show"], ["connect", "host"]])
def test_unsupported_sim_launch_is_explicitly_refused(command, monkeypatch, capsys):
    from armlab.cli import remote, service

    monkeypatch.setattr(remote, "run", lambda args: pytest.fail("remote launched"))
    monkeypatch.setattr(service, "run", lambda args: pytest.fail("service launched"))
    assert main([*command, "--sim"]) == 2
    assert "simulation" in capsys.readouterr().err.lower()


def test_started_sim_keeps_its_identity_and_restarts_in_sim(source, tmp_path, monkeypatch, capsys):
    import json
    import os
    import socket

    from armlab import config

    # The real daemon starts a real child, with only the simulation dependency substituted.
    fake = tmp_path / "fake_backend"
    fake.mkdir()
    (fake / "sitecustomize.py").write_text(
        """import sys
from types import SimpleNamespace
from armlab import config
from armlab.hw.mock import MockArm, MockCamera
config.sim_available = lambda: True

def build_sim(robot, cameras):
    follower = MockArm('follower', robot)
    camera = MockCamera(next(iter(cameras.values()))) if cameras else None
    if camera:
        follower.camera = (next(iter(cameras)), camera)
    return follower, camera

sys.modules['armlab.hw.sim'] = SimpleNamespace(build_sim=build_sim)
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(fake), os.getcwd())))
    monkeypatch.setattr(config, "sim_available", lambda: True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    try:
        assert main(["start", "--device", "sim", "--port", port]) == 0
        assert daemon._health_json(int(port))["sim"] is True
        assert json.loads(daemon.pid_file().read_text())["sim"] is True
        assert main(["status"]) == 0
        assert "(Simulation)" in capsys.readouterr().out
        assert main(["start", "--device", "mock", "--port", port]) == 1
        with launcher.local_launch("sim", int(port)) as ready:
            assert ready.reused
        assert main(["restart", "--port", port]) == 0
        assert daemon._health_json(int(port))["sim"] is True
        assert json.loads(daemon.pid_file().read_text())["sim"] is True
        assert main(["status"]) == 0
        assert "(Simulation)" in capsys.readouterr().out
    finally:
        assert main(["stop", "--timeout", "20"]) == 0


def test_real_restart_leaves_profile_resolution_to_start(monkeypatch):
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    events = []
    monkeypatch.setattr(
        daemon, "_resolve", lambda args: pytest.fail("profile resolved before stop")
    )
    monkeypatch.setattr(daemon, "stop", lambda args: events.append(("stop", vars(args))) or 0)
    monkeypatch.setattr(daemon, "start", lambda args: events.append(("start", args)) or 3)
    args = argparse.Namespace(device=None, port=None, sim=False)
    assert daemon.restart(args) == 3
    assert events == [("stop", {"timeout": daemon.STOP_TIMEOUT_S}), ("start", args)]


def test_unresolved_device_restart_still_stops_then_starts(source, monkeypatch):
    monkeypatch.setattr(daemon, "_read_pid", lambda: None)
    events = []
    monkeypatch.setattr(daemon, "stop", lambda args: events.append("stop") or 0)
    monkeypatch.setattr(daemon, "start", lambda args: events.append("start") or 2)
    args = argparse.Namespace(device=str(source.with_name("missing.yaml")), port=None, sim=False)
    assert daemon.restart(args) == 2
    assert events == ["stop", "start"]

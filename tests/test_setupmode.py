"""The panel's setup wizard: ports by unplugging, camera preview, saving a device file.

Nothing here touches a real serial port or camera: the wizard gets a pretend bench.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from armlab import paths
from armlab.protocol import CommandType
from armlab.setupmode import MockBench, SetupWorker, Wizard, WizardError
from armlab.web import app as webapp


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("HF_LEROBOT_CALIBRATION", str(tmp_path / "calib"))
    return tmp_path


@pytest.fixture
def bench():
    return MockBench()


@pytest.fixture
def wizard(bench):
    return bench.wizard()


@pytest.fixture
def client(wizard, dirs):
    app = webapp.create_app(SetupWorker(wizard), sessions=None, setup=wizard)
    with TestClient(app, base_url="http://localhost") as c:
        yield c


def find_both(wizard):
    for role in ("follower", "leader"):
        wizard.identify(role, "start")
        wizard.identify(role, "removed")
        wizard.identify(role, "returned")


def test_cable_pull_finds_the_right_port_for_each_arm(wizard):
    wizard.identify("follower", "start")
    removed = wizard.identify("follower", "removed")
    assert removed["removed"]["follower"]["device"] == "/dev/mock-follower"
    state = wizard.identify("follower", "returned")
    assert state["roles"]["follower"]["device"] == "/dev/mock-follower"
    find_both(wizard)
    roles = wizard.state()["roles"]
    assert roles["follower"]["device"] == "/dev/mock-follower"
    assert roles["leader"]["device"] == "/dev/mock-leader"


def test_a_cable_that_does_not_come_back_is_refused(wizard, bench):
    wizard.identify("follower", "start")
    wizard.identify("follower", "removed")
    wizard._on_step = lambda *_: None  # the cable stays out
    with pytest.raises(WizardError, match="did not come back"):
        wizard.identify("follower", "returned")
    assert "follower" not in wizard.state()["roles"]


def test_identify_waits_for_slow_usb_enumeration_on_return():
    """Real USB-serial adapters often take 0.5-2 s to re-enumerate after replugging."""
    from armlab.serialports import SerialPort

    follower = SerialPort("/dev/tty.usbmodemF1", "SER-F", "Follower")
    leader = SerialPort("/dev/tty.usbmodemL2", "SER-L", "Leader")
    both = (follower, leader)
    scans = iter(
        [
            both,  # leader start
            both,  # leader start _state_locked
            both,  # leader removed (1st scan: OS hasn't dropped port yet)
            (follower,),  # leader removed (2nd scan: dropped!)
            (follower,),  # leader removed _state_locked
            (follower,),  # leader returned (1st scan: OS still enumerating)
            (follower,),  # leader returned (2nd scan: still enumerating)
            both,  # leader returned (3rd scan: port is back!)
            both,  # leader returned _state_locked
        ]
    )
    slept: list[float] = []
    wizard = Wizard(
        scan=lambda: next(scans),
        port_wait_s=1.0,
        port_poll_s=0.05,
        sleep=slept.append,
    )
    wizard.identify("leader", "start")
    removed = wizard.identify("leader", "removed")
    assert removed["removed"]["leader"]["device"] == leader.device
    state = wizard.identify("leader", "returned")
    assert state["roles"]["leader"]["device"] == leader.device
    assert len(slept) == 3  # 1 poll for removed + 2 polls for returned


def test_identify_waits_briefly_for_linux_by_id_symlink():
    """On Linux, /dev/ttyACM* can appear before udev recreates /dev/serial/by-id/*."""
    from armlab.serialports import SerialPort

    follower = SerialPort("/dev/serial/by-id/usb-follower", "SER-F", "Follower")
    leader_by_id = SerialPort("/dev/serial/by-id/usb-leader", "SER-L", "Leader")
    leader_raw = SerialPort("/dev/ttyACM1", "SER-L", "Leader")
    scans = iter(
        [
            (follower, leader_by_id),  # start
            (follower, leader_by_id),  # start state
            (follower,),  # removed
            (follower,),  # removed state
            (follower, leader_raw),  # returned 1st scan: raw ttyACM1 before udev symlink
            (follower, leader_by_id),  # returned 2nd scan: stable by-id link ready
            (follower, leader_by_id),  # returned state
        ]
    )
    wizard = Wizard(
        scan=lambda: next(scans),
        port_wait_s=1.0,
        port_poll_s=0.05,
        sleep=lambda _: None,
    )
    wizard.identify("leader", "start")
    wizard.identify("leader", "removed")
    state = wizard.identify("leader", "returned")
    assert state["roles"]["leader"]["device"] == leader_by_id.device


def test_two_ports_missing_at_start_ask_to_plug_in(bench):
    bench.PORTS = bench.PORTS[:1]
    with pytest.raises(WizardError, match="found 1 serial port"):
        bench.wizard().identify("follower", "start")


def test_steps_out_of_order_are_refused(wizard):
    with pytest.raises(WizardError, match="start finding"):
        wizard.identify("follower", "removed")
    with pytest.raises(WizardError, match="unplug the cable first"):
        wizard.identify("follower", "returned")
    with pytest.raises(WizardError, match="unknown role"):
        wizard.identify("camera", "start")
    with pytest.raises(WizardError, match="unknown step"):
        wizard.identify("follower", "dance")


def test_one_adapter_cannot_be_both_arms(wizard):
    with pytest.raises(WizardError, match="same serial port"):
        wizard.choose("/dev/mock-follower", "/dev/mock-follower")
    with pytest.raises(WizardError, match="not listed"):
        wizard.choose("/dev/mock-follower", "/dev/not-there")


def test_choose_from_the_list(wizard):
    state = wizard.choose("/dev/mock-follower", "/dev/mock-leader")
    assert state["roles"]["leader"]["serial"] == "MOCK-L-0002"


def test_preview_returns_a_picture_and_what_the_camera_gave(wizard):
    out = wizard.preview({"path": "/dev/v4l/by-id/mock-front-video-index0", "fps": 30})
    assert out["image"].startswith("data:image/jpeg;base64,")
    assert out["requested"] == {"width": 640, "height": 480, "fps": 30}


def test_preview_refuses_bad_cameras_before_opening_anything(wizard):
    for body in (
        {"path": ""},
        {"path": "-x"},
        {"path": "0", "fps": 0},
        {"path": "0", "fps": True},
        {"path": "0", "width": "wide"},
        {"path": "0", "width": 6.5},
        {"path": 0},
        {"path": "0", "name": ["x"]},
        {"path": "none"},
    ):
        with pytest.raises(WizardError):
            wizard.preview(body)


def test_a_camera_that_hangs_keeps_the_slot_until_it_releases(bench, monkeypatch):
    import threading

    from armlab import setupmode

    monkeypatch.setattr(setupmode, "PROBE_TIMEOUT_S", 0.2)
    release = threading.Event()

    def hang(draft):
        release.wait(5)
        return b"", {}

    wizard = Wizard(scan=bench.scan, probe=hang, camera_list=bench.camera_list)
    with pytest.raises(WizardError, match="did not answer"):
        wizard.preview({"path": "0"})
    try:
        with pytest.raises(WizardError, match="still running"):
            wizard.preview({"path": "0"})
        with pytest.raises(WizardError, match="still running"):
            wizard.find_cameras()
    finally:
        release.set()
        thread = getattr(wizard, "_probe_thread", None)
        if thread is not None:
            thread.join(2)
    wizard._probe = bench.probe
    assert wizard.preview({"path": "/dev/v4l/by-id/mock-front-video-index0"})["image"]


def test_save_writes_the_same_file_the_terminal_would(wizard, dirs):
    find_both(wizard)
    out = wizard.save(
        {
            "name": "bench",
            "follower_id": "f1",
            "leader_id": "l1",
            "cameras": [
                {"name": "front", "path": "/dev/v4l/by-id/mock-front-video-index0"},
                {"name": "wrist", "path": "/dev/v4l/by-id/mock-wrist-video-index0", "fps": 15},
            ],
        }
    )
    assert out["next"] == "armlab open --local bench"
    text = (paths.devices_dir() / "bench.yaml").read_text()
    data = yaml.safe_load(text)
    assert data["robot"]["port"] == "/dev/mock-follower"
    assert data["robot"]["usb_serial"] == "MOCK-F-0001"
    assert data["teleop"]["id"] == "l1"
    assert list(data["cameras"]) == ["front", "wrist"] and data["cameras"]["wrist"]["fps"] == 15
    assert yaml.safe_load((paths.config_dir() / "config.yaml").read_text())["default_device"] == (
        "bench"
    )


def test_save_never_replaces_an_existing_device(wizard, dirs):
    find_both(wizard)
    body = {"name": "bench", "follower_id": "f", "leader_id": "l", "cameras": []}
    wizard.save(body)
    before = (paths.devices_dir() / "bench.yaml").read_text()
    with pytest.raises(WizardError, match="already exists"):
        wizard.save({**body, "follower_id": "other"})
    assert (paths.devices_dir() / "bench.yaml").read_text() == before


@pytest.mark.parametrize(
    "patch, message",
    [
        ({"name": "../evil"}, "not a device name"),
        ({"name": "x.yaml"}, "not a device name"),
        ({"follower_id": " "}, "calibration id"),
        ({"cameras": "front"}, "list of objects"),
        ({"cameras": [{"name": "a", "path": "0"}, {"name": "a", "path": "1"}]}, "two cameras"),
        ({"cameras": [{"name": "a", "path": "0"}, {"name": "b", "path": "00"}]}, "same camera"),
    ],
)
def test_save_refuses_bad_input_and_writes_nothing(wizard, dirs, patch, message):
    find_both(wizard)
    body = {"name": "bench", "follower_id": "f", "leader_id": "l", "cameras": []} | patch
    with pytest.raises(WizardError, match=message):
        wizard.save(body)
    assert not list(paths.devices_dir().glob("*.yaml"))
    assert not (paths.config_dir() / "config.yaml").exists()


def test_save_needs_both_ports_found_first(wizard, dirs):
    wizard.identify("follower", "start")
    wizard.identify("follower", "removed")
    wizard.identify("follower", "returned")
    with pytest.raises(WizardError, match="both arm ports"):
        wizard.save({"name": "bench", "follower_id": "f", "leader_id": "l"})


def test_save_notices_a_port_that_vanished_after_it_was_found(wizard, bench, dirs):
    find_both(wizard)
    bench.unplugged = "/dev/mock-leader"
    with pytest.raises(WizardError, match="leader port changed"):
        wizard.save({"name": "bench", "follower_id": "f", "leader_id": "l"})
    assert not list(paths.devices_dir().glob("*.yaml"))


def test_calibration_lists_the_ids_that_exist(wizard, dirs):
    folder = dirs / "calib"
    (folder / "robots" / "so_follower").mkdir(parents=True)
    (folder / "robots" / "so_follower" / "my_f.json").write_text("{}")
    out = wizard.calibration()
    assert out["follower"] == ["my_f"] and out["leader"] == []


# ------------------------------------------------------------------------------ the HTTP side


def test_the_wizard_is_reachable_over_http(client):
    assert client.get("/api/setup/ports").json()["ports"]
    r = client.post("/api/setup/ports/identify", json={"role": "follower", "step": "start"})
    assert r.status_code == 200 and r.json()["pending"] == "follower"
    r = client.post("/api/setup/ports/identify", json={"role": "follower", "step": "returned"})
    assert r.status_code == 400 and "unplug the cable first" in r.json()["error"]
    assert client.get("/api/setup/cameras").json()["listed"] is True
    assert client.get("/api/setup/calibration").json()["follower"] == []


def test_bad_bodies_are_400_not_500(client):
    for path in ("/api/setup/ports/identify", "/api/setup/camera/preview", "/api/setup/save"):
        assert client.post(path, content=b"not json").status_code == 400
        assert client.post(path, json=["a list"]).status_code == 400
    assert client.post("/api/setup/camera/preview", json={"path": []}).status_code == 400


def test_setup_routes_refuse_run_mode(dirs):
    class Plain(SetupWorker):
        pass

    app = webapp.create_app(Plain(), sessions=None)
    with TestClient(app, base_url="http://localhost") as c:
        assert c.get("/api/setup/ports").status_code == 409


def test_setup_mode_has_no_arm_to_command_but_estop_still_answers(client):
    refused = client.post("/api/cmd", json={"type": CommandType.TELEOP_START.value, "v": 1}).json()
    assert refused["code"] == "unsupported"
    assert client.post("/api/estop").json()["type"] == "ack"
    assert client.post("/api/stop").json()["type"] == "ack"
    assert client.get("/api/config").json()["setup"] is True
    assert client.get("/api/status").json()["state"] == "DISCONNECTED"


# ------------------------------------------------------------------------------ the child process


def _fake_run(monkeypatch, stdout="", stderr="", timeout=False):
    import subprocess

    from armlab import setupmode

    def run(cmd, **kw):
        assert cmd[1:4] == ["-m", "armlab.setupmode", "--probe"]
        # the child must die before the wizard gives up
        assert kw["timeout"] < setupmode.PROBE_TIMEOUT_S
        if timeout:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stdout, stderr)

    monkeypatch.setattr(subprocess, "run", run)


def _draft():
    from armlab.camerasetup import CameraDraft

    return CameraDraft("front", "0")


def test_the_real_probe_reads_the_childs_last_line_after_opencv_noise(monkeypatch):
    import base64
    import json

    from armlab import setupmode

    reply = {"jpeg": base64.b64encode(b"jpeg!").decode(), "facts": {"width": 1, "height": 2}}
    _fake_run(monkeypatch, stdout="OpenCV: some note\n" + json.dumps(reply) + "\n")
    assert setupmode.probe_camera(_draft()) == (b"jpeg!", {"width": 1, "height": 2})


def test_the_real_probe_passes_the_childs_error_on(monkeypatch):
    from armlab import setupmode

    _fake_run(monkeypatch, stdout='{"error": "camera \'0\' did not open."}\n')
    with pytest.raises(WizardError, match="did not open"):
        setupmode.probe_camera(_draft())


def test_the_real_probe_survives_a_child_that_crashes_or_hangs(monkeypatch):
    from armlab import setupmode

    _fake_run(monkeypatch, stdout="", stderr="Traceback...\nSegmentation fault")
    with pytest.raises(WizardError, match="Segmentation fault"):
        setupmode.probe_camera(_draft())
    _fake_run(monkeypatch, timeout=True)
    with pytest.raises(WizardError, match="did not answer"):
        setupmode.probe_camera(_draft())


def test_the_child_prints_one_json_line_even_when_the_camera_is_bad(capsys):
    import json

    from armlab import setupmode

    assert setupmode._probe_main(["not json"]) == 0
    assert "error" in json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert setupmode._probe_main(['{"path": "-x", "width": 1, "height": 1, "fps": 1}']) == 0
    assert "error" in json.loads(capsys.readouterr().out.strip().splitlines()[-1])


# ------------------------------------------------------------------------------ find cameras


def test_finding_cameras_measures_each_one_and_picks_a_mode_that_is_real(wizard):
    out = wizard.find_cameras()
    front, wrist = out["found"]
    assert (front["name"], front["width"], front["height"], front["fps"]) == ("front", 640, 480, 30)
    # the wrist camera drops frames at 30 in its own format: MJPG gives 30
    assert (wrist["name"], wrist["fps"], wrist["fourcc"]) == ("camera2", 30, "MJPG")
    assert front["fourcc"] is None and front["label"] == "Mock front camera"
    assert front["lerobot"] == {"ok": True, "error": None}
    assert front["image"].startswith("data:image/jpeg;base64,")
    assert out["errors"] == []


def test_a_camera_that_does_not_open_is_reported_and_does_not_stop_the_others(bench):
    bench.camera_list = lambda: ["/dev/missing-0", "/dev/v4l/by-id/mock-front-video-index0"]
    wizard = bench.wizard()
    wizard._camera_list = bench.camera_list
    out = wizard.find_cameras()
    assert [c["path"] for c in out["found"]] == ["/dev/v4l/by-id/mock-front-video-index0"]
    assert "did not open" in out["errors"][0]


def test_the_search_gives_up_after_a_few_failures_in_a_row(bench, monkeypatch):
    from armlab import setupmode

    seen = []

    def detect(path):
        seen.append(path)
        raise setupmode.cameradetect.DetectError("not authorized")

    wizard = Wizard(
        scan=bench.scan,
        probe=bench.probe,
        camera_list=lambda: [str(i) for i in range(10)],
        detect=detect,
    )
    out = wizard.find_cameras()
    assert out["found"] == [] and len(seen) == setupmode.MAX_MISSES
    assert out["errors"] == ["not authorized"] * setupmode.MAX_MISSES


def test_two_searches_at_once_are_refused(bench):
    import threading

    gate, started = threading.Event(), threading.Event()

    def slow(path):
        started.set()
        gate.wait(5)
        return bench.detect(path)

    wizard = Wizard(
        scan=bench.scan,
        probe=bench.probe,
        camera_list=lambda: ["/dev/v4l/by-id/mock-front"],
        detect=slow,
    )
    first = threading.Thread(target=wizard.find_cameras)
    first.start()
    started.wait(5)
    with pytest.raises(WizardError, match="already running"):
        wizard.find_cameras()
    gate.set()
    first.join(5)


def test_find_cameras_over_http(client):
    body = client.post("/api/setup/cameras/find").json()
    assert body["ok"] and len(body["found"]) == 2


def test_the_setup_server_exits_when_its_terminal_goes_away():
    import io

    from armlab.setupserver import exit_when_closed

    calls = []
    exit_when_closed(io.StringIO("typed text is ignored"), lambda: calls.append("exit"))
    assert calls == ["exit"]

    class Hung:
        def read(self, n):
            raise OSError(5, "Input/output error")  # a hung-up pty

    exit_when_closed(Hung(), lambda: calls.append("exit"))
    assert calls == ["exit", "exit"]


def test_calibration_offers_the_id_another_device_uses_then_the_newest(wizard, dirs):
    import os

    leaders = dirs / "calib" / "teleoperators" / "so_leader"
    leaders.mkdir(parents=True)
    for name, age in (("leader", 300), ("my_leader", 100), ("zz_newest", 0)):
        (leaders / f"{name}.json").write_text("{}")
        os.utime(leaders / f"{name}.json", (1_000_000 - age, 1_000_000 - age))
    # Without another device file: the newest first (not "leader", the alphabetical first).
    assert wizard.calibration()["leader"][0] == "zz_newest"
    # An existing device file of this computer uses my_leader: that one first.
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    (paths.devices_dir() / "old.yaml").write_text("teleop: {id: my_leader}\nrobot: {id: f}\n")
    out = wizard.calibration()
    assert out["leader"] == ["my_leader", "zz_newest", "leader"]
    assert out["leader_in_use"] == ["my_leader"]
    (paths.devices_dir() / "broken.yaml").write_text(": not yaml : [")
    assert wizard.calibration()["leader"][0] == "my_leader"  # a broken file is skipped


# ------------------------------------------------------------------------------ calibration check


def test_check_calibration_picks_the_file_the_motors_hold(wizard, bench, dirs):
    from tests.test_calibcheck import write

    find_both(wizard)
    leader_motors = bench.read_motors("leader", "/dev/mock-leader", None)
    stale = {j: {**v, "range_max": v["range_max"] - 50} for j, v in leader_motors.items()}
    write(dirs / "calib", "leader", "leader", stale)
    write(dirs / "calib", "leader", "my_leader", leader_motors)
    out = wizard.check_calibration("leader")
    assert out["matches"] == ["my_leader"]
    assert [f["id"] for f in out["files"]] == ["my_leader", "leader"]
    # the follower's motors hold other values: none of the leader's files is the follower's
    assert wizard.check_calibration("follower")["matches"] == []


def test_check_calibration_needs_the_port_and_a_live_arm(wizard, bench):
    with pytest.raises(WizardError, match="find the leader's port first"):
        wizard.check_calibration("leader")
    find_both(wizard)
    bench.unplugged = "/dev/mock-leader"
    with pytest.raises(WizardError, match="did not answer"):
        wizard.check_calibration("leader")
    with pytest.raises(WizardError, match="unknown arm"):
        wizard.check_calibration("camera")


def test_check_calibration_over_http_needs_a_role(client):
    r = client.post("/api/setup/calibration/check", json={"role": "leader"})
    assert r.status_code == 400 and "port first" in r.json()["error"]


# ------------------------------------------------------------------------------ update a device

HAND_WRITTEN = """# hand-written device file
name: bench-so101
robot: # follower
  type: so101_follower
  id: my_follower
  port: /dev/old-follower
  usb_serial: "OLD-F"
  expected_voltage: [11.0, 13.5]
  max_relative_target: 10
teleop:
  type: so101_leader
  id: leader
  port: /dev/old-leader
  usb_serial: "OLD-L"
  expected_voltage: [4.5, 6.0]
calibration_dir: ~/somewhere/calibration
cameras:
  front:
    type: opencv
    path: /dev/v4l/by-id/mock-front-video-index0
    width: 640
    height: 480
    fps: 30
    fourcc: YUYV
loop: {teleop_hz: 60, record_hz: 30, idle_hz: 10, health_every_n: 30}
record: {vcodec: h264, batch_encoding_size: 1, image_writer_threads_per_camera: 4}
datasets:
  write_root: ~/robots/datasets
  read_roots: [~/elsewhere/lerobot-data]
server: {host: 127.0.0.1, port: 8000}
"""


@pytest.fixture
def orin_like(dirs):
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    path = paths.devices_dir() / "bench-so101.yaml"
    path.write_text(HAND_WRITTEN)
    return path


def update(wizard, **extra):
    body = {"name": "bench-so101", "update": True, "follower_id": "my_follower",
            "leader_id": "my_leader", "cameras": []} | extra  # fmt: skip
    return wizard.save(body)


def test_updating_changes_ports_ids_and_keeps_every_other_setting(wizard, orin_like):
    find_both(wizard)
    out = update(wizard)
    data = yaml.safe_load(orin_like.read_text())
    assert data["robot"]["port"] == "/dev/mock-follower"
    assert data["robot"]["usb_serial"] == "MOCK-F-0001"
    assert data["teleop"]["id"] == "my_leader"
    # untouched: what setup does not know
    assert data["datasets"]["write_root"] == "~/robots/datasets"
    assert data["datasets"]["read_roots"] == ["~/elsewhere/lerobot-data"]
    assert data["loop"]["teleop_hz"] == 60 and data["record"]["vcodec"] == "h264"
    assert data["cameras"]["front"]["fourcc"] == "YUYV"  # no camera chosen: cameras untouched
    assert data["robot"]["max_relative_target"] == 10
    # a backup with the comments, and what changed
    backup = Path(out["backup"])
    assert backup.read_text() == HAND_WRITTEN and backup.name.startswith("bench-so101.yaml.bak-")
    assert "teleop.id" in out["changed"] and "loop.teleop_hz" not in out["changed"]
    from armlab.config import load_device

    load_device(orin_like)  # still a working device file


def test_a_camera_with_the_same_path_keeps_its_fourcc(wizard, orin_like):
    find_both(wizard)
    cams = [{"name": "front", "path": "/dev/v4l/by-id/mock-front-video-index0", "fps": 15},
            {"name": "wrist", "path": "/dev/v4l/by-id/mock-wrist-video-index0"}]  # fmt: skip
    update(wizard, cameras=cams)
    data = yaml.safe_load(orin_like.read_text())
    assert data["cameras"]["front"] == {
        "type": "opencv", "path": "/dev/v4l/by-id/mock-front-video-index0",
        "width": 640, "height": 480, "fps": 15, "fourcc": "YUYV",
    }  # fmt: skip
    assert "fourcc" not in data["cameras"]["wrist"]


def test_nothing_changed_writes_nothing(wizard, orin_like, monkeypatch):
    find_both(wizard)
    update(wizard)
    before = orin_like.read_text()
    backups = list(paths.devices_dir().glob("*.bak-*"))
    import datetime as dt

    from armlab.cli import setup as cli_setup

    class Later(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2030, 1, 1)

    monkeypatch.setattr(cli_setup.datetime, "datetime", Later)
    out = update(wizard)
    assert out["changed"] == [] and out["backup"] is None
    assert orin_like.read_text() == before
    assert list(paths.devices_dir().glob("*.bak-*")) == backups


def test_updating_refuses_a_missing_broken_or_mock_device(wizard, dirs):
    find_both(wizard)
    with pytest.raises(WizardError, match="no device called"):
        update(wizard, name="nope")
    paths.devices_dir().mkdir(parents=True, exist_ok=True)
    (paths.devices_dir() / "broken.yaml").write_text("robot: [not, a, mapping]\n")
    with pytest.raises(WizardError, match="not a valid device file"):
        update(wizard, name="broken")
    assert (paths.devices_dir() / "broken.yaml").read_text() == "robot: [not, a, mapping]\n"
    import shutil

    from armlab import paths as p

    shutil.copy(p.BUILTIN_DEVICES / "mock.yaml", paths.devices_dir() / "mymock.yaml")
    with pytest.raises(WizardError, match="mock device"):
        update(wizard, name="mymock")


def test_an_update_that_would_not_load_is_never_written(wizard, orin_like, monkeypatch):
    find_both(wizard)
    import armlab.config

    def broken(text, path):
        raise ValueError("pretend the new file does not load")

    monkeypatch.setattr(armlab.config, "parse_device", broken)
    with pytest.raises(WizardError, match="would not load"):
        update(wizard)
    assert orin_like.read_text() == HAND_WRITTEN


def test_devices_lists_the_device_of_these_arms_first(wizard, orin_like, dirs):
    find_both(wizard)
    (paths.devices_dir() / "other.yaml").write_text(
        HAND_WRITTEN.replace("bench-so101", "other")
        .replace("/dev/old-follower", "/dev/mock-follower")
        .replace("/dev/old-leader", "/dev/mock-leader")
    )
    out = wizard.devices()
    names = [(d["name"], d["same_arms"]) for d in out["devices"]]
    assert names == [("other", True), ("bench-so101", False)]
    # one arm in common (a replugged follower kept its serial) is enough
    orin_like.write_text(HAND_WRITTEN.replace('"OLD-F"', '"MOCK-F-0001"'))
    assert [d["same_arms"] for d in wizard.devices()["devices"]] == [True, True]
    assert out["devices"][1]["ids"] == ["my_follower", "leader"]


def test_updating_keeps_a_calibration_folder_that_holds_the_chosen_files(wizard, orin_like, dirs):
    from tests.test_calibcheck import MOTORS, write

    own = dirs / "somewhere" / "calibration"
    write(own, "follower", "my_follower", MOTORS)
    write(own, "leader", "my_leader", MOTORS)
    orin_like.write_text(HAND_WRITTEN.replace("~/somewhere/calibration", str(own)))
    find_both(wizard)
    out = update(wizard)
    assert "calibration_dir" not in out["changed"]
    assert yaml.safe_load(orin_like.read_text())["calibration_dir"] == str(own)
    # without the files there, the folder setup read from is written (Connect needs the file)
    (own / "teleoperators" / "so_leader" / "my_leader.json").unlink()
    out = update(wizard)
    assert "calibration_dir" in out["changed"]


def test_health_says_whether_this_is_the_setup_page(client, dirs):
    assert client.get("/api/health").json()["setup"] is True
    with TestClient(
        webapp.create_app(SetupWorker(), sessions=None), base_url="http://localhost"
    ) as c:
        assert c.get("/api/health").json()["setup"] is False


def test_a_measured_pixel_format_reaches_the_device_file(wizard, dirs):
    find_both(wizard)
    cams = [{"name": "wrist", "path": "/dev/v4l/by-id/mock-wrist-video-index0", "fourcc": "MJPG"}]
    wizard.save({"name": "bench", "follower_id": "f", "leader_id": "l", "cameras": cams})
    data = yaml.safe_load((paths.devices_dir() / "bench.yaml").read_text())
    assert data["cameras"]["wrist"]["fourcc"] == "MJPG"
    with pytest.raises(WizardError, match="pixel format"):
        wizard.save({"name": "b2", "follower_id": "f", "leader_id": "l",
                     "cameras": [{"name": "x", "path": "0", "fourcc": "../x"}]})  # fmt: skip


def test_updating_writes_a_measured_format_and_keeps_an_unmeasured_one(wizard, orin_like):
    find_both(wizard)
    front = {"name": "front", "path": "/dev/v4l/by-id/mock-front-video-index0"}
    update(wizard, cameras=[front])
    assert yaml.safe_load(orin_like.read_text())["cameras"]["front"]["fourcc"] == "YUYV"
    update(wizard, cameras=[front | {"fourcc": "MJPG"}])
    assert yaml.safe_load(orin_like.read_text())["cameras"]["front"]["fourcc"] == "MJPG"


# ---------------------------------------------------------------------- calibration anywhere


def legacy_write(root, role, name, values):
    from armlab import calibfiles
    from tests.test_calibcheck import write

    path = write(root, role, name, values)
    kind, sub = calibfiles.LEGACY[role]
    target = root / kind / sub / path.name
    target.parent.mkdir(parents=True, exist_ok=True)
    path.rename(target)
    return target


def test_a_match_in_an_old_lerobot_folder_is_copied_where_lerobot_reads_it(wizard, bench, dirs):
    from armlab import calibfiles

    find_both(wizard)
    motors = bench.read_motors("leader", "/dev/mock-leader", None)
    old = legacy_write(dirs / "calib", "leader", "my_leader", motors)
    out = wizard.check_calibration("leader")
    (entry,) = out["files"]
    assert entry["match"] and entry["legacy"] and not entry["in_place"]
    saved = wizard.save({"name": "bench", "follower_id": "f", "leader_id": "my_leader"})
    target = calibfiles.current_path(dirs / "calib", "leader", "my_leader")
    assert saved["copied"] == [str(target)]
    assert target.read_text() == old.read_text() and old.is_file()


def test_an_added_folder_is_searched_and_its_match_copied(wizard, bench, dirs):
    from tests.test_calibcheck import write

    find_both(wizard)
    usb = dirs / "usb-stick"
    write(usb, "leader", "travel", bench.read_motors("leader", "/dev/mock-leader", None))
    with pytest.raises(WizardError, match="not a folder"):
        wizard.add_calibration_dir(str(dirs / "nope"))
    # the folder holding the json files is accepted too: its calibration root is used
    out = wizard.add_calibration_dir(str(usb / "teleoperators" / "so_leader"))
    assert out["leader"] == ["travel"] and out["extra"] == [str(usb)]
    assert wizard.check_calibration("leader")["matches"] == ["travel"]
    saved = wizard.save({"name": "bench", "follower_id": "f", "leader_id": "travel"})
    assert (
        saved["copied"]
        and (dirs / "calib" / "teleoperators" / "so_leader" / "travel.json").is_file()
    )


def test_a_match_in_the_updated_devices_own_folder_is_not_copied(wizard, bench, orin_like, dirs):
    from tests.test_calibcheck import write

    own = dirs / "own"
    write(own, "follower", "my_follower", bench.read_motors("follower", "/dev/mock-follower", None))
    write(own, "leader", "my_leader", bench.read_motors("leader", "/dev/mock-leader", None))
    orin_like.write_text(HAND_WRITTEN.replace("~/somewhere/calibration", str(own)))
    find_both(wizard)
    for role in ("follower", "leader"):
        assert wizard.check_calibration(role)["files"][0]["source"] == "device bench-so101"
    out = update(wizard)
    assert out["copied"] == []
    assert yaml.safe_load(orin_like.read_text())["calibration_dir"] == str(own)
    assert not (dirs / "calib" / "teleoperators" / "so_leader" / "my_leader.json").exists()


# ---------------------------------------------------------------------- calibrate in the page


def test_a_calibration_in_the_page_ends_in_a_file_the_motors_match(wizard, dirs):
    import time

    find_both(wizard)
    wizard.calibrate_start("leader")
    with pytest.raises(WizardError, match="in use already"):
        wizard.check_calibration("leader")  # one owner of the bus at a time
    wizard.calibrate_home()
    time.sleep(0.4)
    wizard.calibrate_finish()
    out = wizard.calibrate_save("bench_leader")
    assert out["state"] == "saved"
    assert (dirs / "calib" / "teleoperators" / "so_leader" / "bench_leader.json").is_file()
    assert wizard.calibrate_status()["state"] == "saved"  # how the last one ended
    assert wizard.calibrate_cancel() == {"state": "idle"}
    # the bus is free again
    wizard.calibrate_start("follower")
    wizard.calibrate_cancel()


def test_an_emergency_stop_ends_a_calibration_and_frees_the_arm(client, wizard):
    find_both(wizard)
    wizard.calibrate_start("follower")
    wizard.calibrate_home()
    assert client.post("/api/estop").json()["type"] == "ack"
    status = wizard.calibrate_status()  # the page learns it was cancelled, and why
    assert status["state"] == "cancelled" and "Emergency stop" in status["message"]
    assert wizard._session is None
    assert "Emergency stop" in wizard._last_session.message
    wizard.calibrate_start("follower")  # not left locked
    wizard.calibrate_cancel()


def test_a_closed_panel_ends_a_calibration(wizard):
    worker = SetupWorker(wizard)
    find_both(wizard)
    wizard.calibrate_start("leader")
    worker.client_gone()
    assert wizard._session is None and wizard._last_session.state == "cancelled"


def test_calibrate_over_http(client, wizard):
    find_both(wizard)
    r = client.post("/api/setup/calibrate/start", json={"role": "leader"})
    assert r.status_code == 200 and r.json()["state"] == "ready"
    assert client.post("/api/setup/calibrate/finish").status_code == 400  # not recording yet
    assert client.post("/api/setup/calibrate/home").json()["state"] == "recording"
    assert client.get("/api/setup/calibrate/status").json()["state"] == "recording"
    assert client.post("/api/setup/calibrate/cancel").json()["state"] == "cancelled"
    assert client.post("/api/setup/calibrate/start", json={"role": "arm"}).status_code == 400


def test_a_cancelled_calibration_start_attempt_is_refused_if_it_arrives_late(
    wizard, bench, dirs, monkeypatch
):
    from armlab.agent.runtime import AgentRuntime

    find_both(wizard)
    opened = []
    plain = bench.calib_bus

    def spy_bus(*args):
        bus = plain(*args)
        real_open = bus.open

        def open_once():
            opened.append(args[0])
            return real_open()

        bus.open = open_once
        return bus

    monkeypatch.setattr(wizard, "_calib_bus", spy_bus)
    runtime = AgentRuntime(SetupWorker(wizard), wizard=wizard)
    app = webapp.create_app(runtime, sessions=None)
    with TestClient(app, base_url="http://localhost") as c:
        # Before start or cancel arrives, the server cannot promise this attempt will never run.
        before = c.get("/api/setup/calibrate/status", params={"attempt": "att-1"})
        assert before.status_code == 200
        assert before.json()["state"] == "idle"
        assert before.json()["attempt_done"] is False

        # Cancel arrives before the delayed start.
        cancelled = c.post("/api/setup/calibrate/cancel", json={"attempt": "att-1"})
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "idle"
        assert cancelled.json()["attempt_done"] is True

        # Status now confirms the attempt will never run.
        after_cancel = c.get("/api/setup/calibrate/status", params={"attempt": "att-1"})
        assert after_cancel.status_code == 200
        assert after_cancel.json()["attempt_done"] is True

        # Delayed start with the cancelled attempt id is refused without opening the bus.
        late = c.post("/api/setup/calibrate/start", json={"role": "follower", "attempt": "att-1"})
        assert late.status_code == 400
        assert "cancelled" in late.json()["error"].lower()
        assert opened == []
        assert wizard._session is None

        # A fresh attempt works, and an old panel without attempt still works too.
        ok = c.post("/api/setup/calibrate/start", json={"role": "follower", "attempt": "att-2"})
        assert ok.status_code == 200 and ok.json()["state"] == "ready"
        assert opened == ["follower"]
        assert c.post("/api/setup/calibrate/cancel").json()["state"] == "cancelled"
        old_panel = c.post("/api/setup/calibrate/start", json={"role": "leader"})
        assert old_panel.status_code == 200 and old_panel.json()["state"] == "ready"
        assert c.post("/api/setup/calibrate/cancel").json()["state"] == "cancelled"


def test_writing_a_file_to_the_motors_then_reading_it_back_matches(wizard, bench, dirs):
    from tests.test_calibcheck import write

    find_both(wizard)
    stale = {j: {**v, "range_max": v["range_max"] - 50} for j, v in bench.MOTORS.items()}
    write(dirs / "calib", "leader", "old_leader", stale)
    out = wizard.write_calibration_file("leader", "old_leader")
    assert out["written"] and out["matches"] == ["old_leader"]
    with pytest.raises(WizardError, match="no calibration file"):
        wizard.write_calibration_file("leader", "nope")


def two_files_of_one_name(bench, dirs, wizard):
    """`same` in LeRobot's folder and in a folder that was added, with other values in each."""
    from tests.test_calibcheck import write

    find_both(wizard)
    paths = {}
    for folder, less in ((dirs / "calib", 50), (dirs / "extra", 70)):
        values = {j: {**v, "range_max": v["range_max"] - less} for j, v in bench.MOTORS.items()}
        write(folder, "follower", "same", values)
    wizard.add_calibration_dir(str(dirs / "extra"))
    for file in wizard.check_calibration("follower")["files"]:
        less = 70 if str(dirs / "extra") in file["path"] else 50
        paths[less] = file["path"]
    return paths


def test_of_two_files_with_one_name_the_one_that_was_pressed_is_written(
    client, wizard, bench, dirs
):
    paths = two_files_of_one_name(bench, dirs, wizard)
    for less, path in paths.items():
        body = {"role": "follower", "id": "same", "path": path}
        assert client.post("/api/setup/calibration/write", json=body).status_code == 200
        held = bench.written["follower"]["shoulder_pan"]["range_max"]
        assert held == bench.MOTORS["shoulder_pan"]["range_max"] - less


def test_a_name_that_two_files_have_is_not_guessed(wizard, bench, dirs):
    paths = two_files_of_one_name(bench, dirs, wizard)
    with pytest.raises(WizardError, match="more than one"):
        wizard.write_calibration_file("follower", "same")
    with pytest.raises(WizardError, match="no calibration file"):  # only a file of the list
        wizard.write_calibration_file("follower", "same", str(dirs / "elsewhere" / "same.json"))
    with pytest.raises(WizardError, match="no calibration file"):
        wizard.write_calibration_file("follower", "other", paths[50])
    assert "follower" not in bench.written
    # Two copies of the same values: it does not matter which one.
    Path(paths[70]).write_text(Path(paths[50]).read_text("utf-8"), "utf-8")
    assert wizard.write_calibration_file("follower", "same")["written"]


def test_writing_a_file_that_changed_after_reading_is_refused(client, wizard, bench, dirs):
    from tests.test_calibcheck import write

    find_both(wizard)
    stale = {j: {**v, "range_max": v["range_max"] - 50} for j, v in bench.MOTORS.items()}
    write(dirs / "calib", "follower", "f1", stale)
    listed = client.post("/api/setup/calibration/check", json={"role": "follower"}).json()["files"]
    assert len(listed) == 1
    entry = listed[0]
    assert isinstance(entry.get("sha256"), str) and len(entry["sha256"]) == 64

    # File changes on disk after the user saw it and opened the confirmation dialog.
    tampered = {j: {**v, "range_max": v["range_max"] - 90} for j, v in bench.MOTORS.items()}
    write(dirs / "calib", "follower", "f1", tampered)

    refused = client.post(
        "/api/setup/calibration/write",
        json={"role": "follower", "id": "f1", "path": entry["path"], "sha256": entry["sha256"]},
    )
    assert refused.status_code == 400
    assert "changed" in refused.json()["error"].lower()
    assert "follower" not in bench.written

    # Re-reading gets the new digest, and writing with it succeeds.
    fresh = client.post("/api/setup/calibration/check", json={"role": "follower"}).json()["files"][
        0
    ]
    assert fresh["sha256"] != entry["sha256"]
    ok = client.post(
        "/api/setup/calibration/write",
        json={"role": "follower", "id": "f1", "path": fresh["path"], "sha256": fresh["sha256"]},
    )
    assert ok.status_code == 200 and ok.json()["written"]
    assert (
        bench.written["follower"]["shoulder_pan"]["range_max"]
        == bench.MOTORS["shoulder_pan"]["range_max"] - 90
    )

    # An older panel that sends no sha256 still works.
    old_panel = client.post(
        "/api/setup/calibration/write",
        json={"role": "follower", "id": "f1", "path": fresh["path"]},
    )
    assert old_panel.status_code == 200 and old_panel.json()["written"]


@pytest.mark.parametrize("step", ["open", "prepare"])
def test_an_emergency_stop_keeps_a_file_from_being_written(wizard, bench, dirs, monkeypatch, step):
    """The stop is answered only when nothing touches the arm any more, and nothing is written."""
    import threading

    paths = two_files_of_one_name(bench, dirs, wizard)
    reached, go_on, events = threading.Event(), threading.Event(), []
    plain = bench.calib_bus

    def watched(bus, name):
        real = getattr(bus, name)

        def call(*given):
            events.append(name)
            if name == step:
                reached.set()
                assert go_on.wait(5)
            return real(*given)

        setattr(bus, name, call)

    def bus_of(*args):
        bus = plain(*args)
        for name in ("open", "prepare", "write", "close"):
            watched(bus, name)
        return bus

    monkeypatch.setattr(wizard, "_calib_bus", bus_of)
    said = []

    def write():
        try:
            wizard.write_calibration_file("follower", "same", paths[50])
        except WizardError as exc:
            said.append(str(exc))

    writing = threading.Thread(target=write)
    writing.start()
    assert reached.wait(5)
    worker = SetupWorker(wizard)
    stop = threading.Thread(target=lambda: events.append(worker.request_estop("e").result().type))
    stop.start()
    stop.join(0.2)
    assert stop.is_alive()  # not answered while the arm is still being touched
    go_on.set()
    writing.join(5)
    stop.join(5)
    assert "write" not in events and "follower" not in bench.written
    assert events[-2:] == ["close", "ack"]
    assert ("prepare" in events) == (step == "prepare")
    assert "Emergency stop" in said[0] and "not written" in said[0]
    monkeypatch.setattr(wizard, "_calib_bus", plain)
    assert wizard.write_calibration_file("follower", "same", paths[50])["written"]  # tried again


def test_an_emergency_stop_before_bus_open_never_opens_the_bus(wizard, bench, dirs, monkeypatch):
    """If E-STOP arrives while looking up the file, E-STOP acks at once and bus.open never runs."""
    import threading

    paths = two_files_of_one_name(bench, dirs, wizard)
    reached, go_on, events = threading.Event(), threading.Event(), []
    real_find = wizard._file_to_write
    plain_bus = bench.calib_bus

    def slow_find(*args):
        found = real_find(*args)
        reached.set()
        assert go_on.wait(5)
        return found

    def spy_bus(*args):
        bus = plain_bus(*args)
        for name in ("open", "prepare", "write", "close"):
            real = getattr(bus, name)

            def call(*given, _real=real, _name=name):
                events.append(_name)
                return _real(*given)

            setattr(bus, name, call)
        return bus

    monkeypatch.setattr(wizard, "_file_to_write", slow_find)
    monkeypatch.setattr(wizard, "_calib_bus", spy_bus)
    said = []

    def write():
        try:
            wizard.write_calibration_file("follower", "same", paths[50])
        except WizardError as exc:
            said.append(str(exc))

    writing = threading.Thread(target=write)
    writing.start()
    assert reached.wait(5)
    worker = SetupWorker(wizard)
    # E-STOP does not wait on disk lookup and returns immediately.
    ack = worker.request_estop("e").result(timeout=1)
    events.append(ack.type)
    go_on.set()
    writing.join(5)
    assert events == ["ack"]
    assert "follower" not in bench.written
    assert said and "Emergency stop" in said[0] and "not written" in said[0]
    monkeypatch.setattr(wizard, "_file_to_write", real_find)
    monkeypatch.setattr(wizard, "_calib_bus", plain_bus)
    assert wizard.write_calibration_file("follower", "same", paths[50])["written"]


def test_an_emergency_stop_lets_a_started_motor_write_finish_before_ack(
    wizard, bench, dirs, monkeypatch
):
    """Once bus.write begins, E-STOP waits for write + close so registers are not half-written."""
    import threading

    paths = two_files_of_one_name(bench, dirs, wizard)
    reached, go_on, events = threading.Event(), threading.Event(), []
    plain_bus = bench.calib_bus

    def spy_bus(*args):
        bus = plain_bus(*args)
        for name in ("open", "prepare", "write", "close"):
            real = getattr(bus, name)

            def call(*given, _real=real, _name=name):
                events.append(_name)
                if _name == "write":
                    reached.set()
                    assert go_on.wait(5)
                return _real(*given)

            setattr(bus, name, call)
        return bus

    monkeypatch.setattr(wizard, "_calib_bus", spy_bus)
    result = []
    writing = threading.Thread(
        target=lambda: result.append(wizard.write_calibration_file("follower", "same", paths[50]))
    )
    writing.start()
    assert reached.wait(5)
    worker = SetupWorker(wizard)
    stop = threading.Thread(target=lambda: events.append(worker.request_estop("e").result().type))
    stop.start()
    stop.join(0.2)
    assert stop.is_alive()
    go_on.set()
    writing.join(5)
    stop.join(5)
    assert events == ["open", "prepare", "write", "close", "ack"]
    assert result and result[0]["written"] and "follower" in bench.written


def test_each_setup_has_an_id_of_its_own(bench):
    assert bench.wizard().id != bench.wizard().id


def test_after_a_calibration_reading_the_arm_matches_the_new_file(wizard, dirs):
    import time

    find_both(wizard)
    wizard.calibrate_start("follower")
    wizard.calibrate_home()
    time.sleep(0.4)
    wizard.calibrate_finish()
    wizard.calibrate_save("bench_follower")
    assert wizard.check_calibration("follower")["matches"] == ["bench_follower"]


def test_calibration_span_warns_when_both_files_exist_and_never_blocks_save(client, wizard, dirs):
    from tests.test_calibcheck import _cal_for_spans, write

    find_both(wizard)
    f_narrow = _cal_for_spans({"shoulder_pan": 150.0, "elbow_flex": 120.0, "gripper": 120.0})
    l_wide = _cal_for_spans({"shoulder_pan": 155.0, "elbow_flex": 193.0, "gripper": 120.0})
    write(dirs / "calib", "follower", "f1", f_narrow)

    # Single arm calibrated: no warning
    r = client.get("/api/setup/calibration/span", params={"follower_id": "f1", "leader_id": "l1"})
    assert r.status_code == 200 and r.json()["warnings"] == []

    # Second arm calibrated with wide difference: warning returned, save still works
    write(dirs / "calib", "leader", "l1", l_wide)
    r = client.get("/api/setup/calibration/span", params={"follower_id": "f1", "leader_id": "l1"})
    assert r.status_code == 200
    warnings = r.json()["warnings"]
    assert len(warnings) == 1
    assert warnings[0]["joint"] == "elbow_flex"
    assert warnings[0]["narrower"] == "follower"
    assert "Calibrate the follower again" in warnings[0]["message"]

    saved = client.post(
        "/api/setup/save",
        json={"name": "bench", "follower_id": "f1", "leader_id": "l1", "cameras": []},
    )
    assert saved.status_code == 200 and saved.json()["ok"] is True


@pytest.mark.parametrize("how", ["estop", "stop"])
def test_a_calibration_step_sent_before_a_stop_does_nothing_after_it(
    wizard, bench, dirs, monkeypatch, how
):
    """The stop was confirmed: a request that was still on its way must not make the arm limp."""
    from armlab.agent.runtime import AgentRuntime

    paths = two_files_of_one_name(bench, dirs, wizard)
    opened = []
    plain = bench.calib_bus
    monkeypatch.setattr(wizard, "_calib_bus", lambda *a: (opened.append(a[0]), plain(*a))[1])
    app = webapp.create_app(AgentRuntime(SetupWorker(wizard), wizard=wizard), sessions=None)
    with TestClient(app, base_url="http://localhost") as c:
        known = c.get("/api/status").json()["stops"]
        assert c.post(f"/api/{how}").json()["type"] == "ack"
        assert c.get("/api/status").json()["stops"] == known + 1

        start = {"role": "follower", "attempt": "a1", "stops": known}
        # The answer may be lost: the page can ask, and need not wait for ever.
        asked = {"attempt": "a1", "stops": known}
        assert c.get("/api/setup/calibrate/status", params=asked).json()["attempt_done"] is True
        late = c.post("/api/setup/calibrate/start", json=start)
        assert late.status_code == 400 and "stop" in late.json()["error"].lower()
        write = {"role": "follower", "id": "same", "path": paths[50], "stops": known}
        late = c.post("/api/setup/calibration/write", json=write)
        assert late.status_code == 400 and "not written" in late.json()["error"]
        assert opened == [] and wizard._session is None

        for bad in ("1", True, 1.5):
            r = c.post("/api/setup/calibrate/start", json={**start, "stops": bad})
            assert r.status_code == 400 and "stops" in r.json()["error"]
            r = c.post("/api/setup/calibration/write", json={**write, "stops": bad})
            assert r.status_code == 400 and "stops must be" in r.json()["error"]
        assert opened == []

        # Pressed again, after the stop was seen: that is a new decision.
        again = c.post(
            "/api/setup/calibrate/start",
            json={"role": "follower", "attempt": "a2", "stops": known + 1},
        )
        assert again.status_code == 200 and opened == ["follower"]
        c.post("/api/setup/calibrate/cancel")


def test_a_stop_while_the_bus_opens_keeps_the_arm_from_going_limp(wizard, bench, monkeypatch):
    find_both(wizard)
    done = []
    plain = bench.calib_bus

    def bus_of(*args):
        bus = plain(*args)
        real = bus.open

        def open_while_stopped():
            real()
            wizard._stops.append("Emergency stop")  # it counts first, then waits for this start

        bus.open = open_while_stopped
        for name in ("prepare", "close"):
            call = getattr(bus, name)
            setattr(bus, name, lambda call=call, name=name: (done.append(name), call())[1])
        return bus

    monkeypatch.setattr(wizard, "_calib_bus", bus_of)
    with pytest.raises(WizardError, match="top"):
        wizard.calibrate_start("follower", "a1")
    assert done == ["close"] and wizard._session is None
    assert wizard.calibrate_status("a1")["attempt_done"] is True


@pytest.mark.parametrize("step", ["home", "finish", "save"])
def test_a_late_step_of_a_stopped_calibration_does_not_reach_the_next_one(client, wizard, step):
    find_both(wizard)
    url = "/api/setup/calibrate/"
    client.post(url + "start", json={"role": "follower", "attempt": "first"})
    client.post("/api/estop")
    client.post(url + "start", json={"role": "follower", "attempt": "second"})
    late = client.post(url + step, json={"attempt": "first", "id": "x"})
    assert late.status_code == 400 and "another calibration" in late.json()["error"]
    assert client.get(url + "status").json()["state"] == "ready"
    going = client.post(url + "home", json={"attempt": "second"}).json()
    assert (going["state"], going["attempt"]) == ("recording", "second")
    client.post(url + "cancel")

"""A simulated arm works while the real leader arm of its device is not plugged in."""

from __future__ import annotations

import sys

import pytest

from armlab import serialports
from armlab.cli import doctor
from armlab.config import SafetyConfig, load_device
from armlab.hw.mock import REST_POSE, MockArm
from armlab.hw.sim import SimArm
from armlab.paths import BUILTIN_DEVICES
from armlab.policy import RunnableModel
from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, FailureHint, State
from armlab.protocol import CommandType as C
from armlab.worker import Worker
from tests.test_replay import go_to_start, load
from tests.test_worker import Rig
from tests.test_worker_policy import ScriptedModel

LEADER = "/dev/tty.armlab-test-leader"
FOLLOWER = "/dev/tty.armlab-test-follower"


class Usb:
    """Which of the two arms are plugged in."""

    def __init__(self, monkeypatch):
        self.plugged: set[str] = set()
        real = serialports.present
        monkeypatch.setattr(
            serialports,
            "present",
            lambda port, listed=None: (
                port in self.plugged if port in (LEADER, FOLLOWER) else real(port, listed)
            ),
        )


class Leader(MockArm):
    """A leader arm on a USB port: it cannot be opened while it is not plugged in."""

    usb: Usb
    opened = 0
    broken = False

    def connect(self) -> None:
        self.opened += 1
        if self.broken or self.cfg.port not in self.usb.plugged:
            raise ConnectionError(f"\nCould not connect on port '{self.cfg.port}'.\n")
        super().connect()

    def read_positions(self):
        assert self.connected, "a leader that is not there was asked where it is"
        return super().read_positions()

    def read_health(self):
        assert self.connected, "a leader that is not there was measured"
        return super().read_health()


def _real(arm, kind, port):
    return arm.model_copy(update={"type": kind, "port": port})


@pytest.fixture
def usb(monkeypatch):
    return Usb(monkeypatch)


class Sim:
    def __init__(self, usb, faults=(), kind="so101_leader"):
        device = load_device(BUILTIN_DEVICES / "sim.yaml")
        device.teleop = _real(device.teleop, kind, LEADER)
        command = [sys.executable, "-m", "tests.fake_sim", "--camera", "front:640x480"]
        follower = SimArm(device.robot, command=command, cameras=device.cameras)
        self.leader = Leader("leader", device.teleop, faults=frozenset(faults))
        self.leader.usb = usb
        safety = SafetyConfig(worker_tick_timeout_ms=5000)
        self.worker = Worker(device, safety, follower, self.leader, follower.camera[1])
        self.worker.start()

    def cmd(self, kind, **args):
        return self.worker.submit(Command(type=kind, args=args)).result(15)

    wait_for = Rig.wait_for
    state = Rig.state


@pytest.fixture
def sim(usb):
    made = []

    def make(**kw):
        made.append(Sim(usb, **kw))
        return made[-1]

    yield make
    for one in made:
        one.worker.shutdown()


def refused(reply, code, words):
    return isinstance(reply, ErrorMsg) and reply.code is code and words in reply.message


# ---------------------------------------------------------------- without the leader


def test_the_simulated_arm_connects_without_the_leader(sim):
    rig = sim()
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    snap = rig.worker.snapshot()
    assert (snap.state, snap.failure_hint, snap.message) == (State.IDLE, None, None)
    assert snap.leader_missing is True
    assert snap.movable, "the sliders are there"
    assert rig.leader.opened == 0


def test_nothing_is_made_up_about_a_missing_leader(sim):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: "follower" in s.joints and "follower" in s.voltage_v)
    first = rig.worker.snapshot().seq
    assert rig.wait_for(lambda s: s.seq > first + 5)
    snap = rig.worker.snapshot()
    for said in (snap.joints, snap.voltage_v, snap.temp_c, snap.calibration, snap.health_samples):
        assert "leader" not in said
    assert snap.state is State.IDLE


def test_whether_the_leader_is_plugged_in_is_still_said(sim, usb):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert rig.wait_for(lambda s: s.ports.get("leader") is False)
    usb.plugged.add(LEADER)
    assert rig.wait_for(lambda s: s.ports.get("leader") is True, timeout=10)
    assert rig.worker.snapshot().leader_missing is True, "it is not used by itself"


def test_the_sliders_move_the_arm_without_the_leader(sim):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert isinstance(rig.cmd(C.SIM_JOINTS, joints={"shoulder_pan": 20.0}), Ack)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=8)
    assert rig.worker.follower.goal_positions()["shoulder_pan"] == pytest.approx(20.0)


def test_an_episode_is_replayed_without_the_leader(sim, tmp_path):
    rig = sim()
    rig.worker.device.datasets.write_root = str(tmp_path / "sets")
    rig.worker.set_clients(1)
    rig.cmd(C.CONNECT)
    loaded = load(rig, source="real")
    go_to_start(rig, loaded)
    assert isinstance(rig.cmd(C.REPLAY_START, replay=loaded), Ack)
    assert rig.wait_for(lambda s: s.job.phase == "playing" and s.job.elapsed_s > 0.2)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=10)
    assert rig.worker.snapshot().leader_missing and rig.leader.opened == 0


def test_a_model_drives_the_arm_without_the_leader(sim):
    model = RunnableModel(
        id="0" * 12, name="m", fps=30.0, start=dict(REST_POSE), calibration=None,
        client=ScriptedModel(),
    )  # fmt: skip
    rig = sim()
    rig.worker.set_clients(1)
    rig.cmd(C.CONNECT)
    rig.worker.set_model(model)
    assert rig.wait_for(lambda s: s.policy.model == model.id)
    assert isinstance(rig.cmd(C.POLICY_HOME, model=model.id), Ack)
    assert rig.wait_for(lambda s: s.state is State.IDLE and s.policy.at_start, timeout=8)
    assert isinstance(rig.cmd(C.POLICY_START, model=model.id, seconds=1, look_every_s=1), Ack)
    assert rig.wait_for(lambda s: s.state is State.POLICY)
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=10)
    assert rig.worker.snapshot().leader_missing and rig.leader.opened == 0


@pytest.mark.parametrize("kind", [C.TELEOP_START, C.RECORD_START])
def test_what_the_leader_drives_is_refused_without_it(sim, kind):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert refused(rig.cmd(kind), ErrorCode.BUSY, "leader arm is not connected")
    assert rig.state is State.IDLE


def test_the_emergency_stop_works_without_the_leader(sim):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert isinstance(rig.worker.request_estop("test").result(5), Ack)
    assert rig.state is State.ESTOP
    assert isinstance(rig.cmd(C.ESTOP_RESET), Ack)
    assert (rig.state, rig.worker.snapshot().leader_missing) == (State.IDLE, True)


# ---------------------------------------------------------------- with it, and later


def test_a_leader_that_is_plugged_in_drives_the_simulated_arm_as_before(sim, usb):
    usb.plugged.add(LEADER)
    rig = sim()
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    assert rig.wait_for(lambda s: "leader" in s.joints)
    assert rig.worker.snapshot().leader_missing is False
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)


def test_a_leader_that_is_there_but_does_not_answer_is_a_problem(sim, usb):
    usb.plugged.add(LEADER)
    rig = sim()
    rig.leader.broken = True
    rig.cmd(C.CONNECT)
    snap = rig.worker.snapshot()
    assert (snap.state, snap.failure_hint) == (State.ERROR, FailureHint.LINK_LOST)
    assert snap.leader_missing is False


def test_the_leader_is_connected_later_and_the_simulation_goes_on(sim, usb):
    rig = sim()
    rig.cmd(C.CONNECT)
    rig.cmd(C.SIM_JOINTS, joints={"shoulder_pan": 20.0})
    assert rig.wait_for(lambda s: s.state is State.IDLE, timeout=8)
    process = rig.worker.follower._proc.pid
    usb.plugged.add(LEADER)
    assert isinstance(rig.cmd(C.SIM_LEADER), Ack)
    assert rig.wait_for(lambda s: "leader" in s.joints and not s.leader_missing)
    snap = rig.worker.snapshot()
    assert snap.state is State.IDLE
    assert snap.calibration["leader"].match and snap.voltage_v["leader"] > 4
    assert rig.worker.follower._proc.pid == process, "the objects stay where they are"
    assert rig.worker.follower.goal_positions()["shoulder_pan"] == pytest.approx(20.0)
    assert isinstance(rig.cmd(C.TELEOP_START), Ack)


def test_a_leader_that_is_still_not_there_changes_nothing(sim):
    rig = sim()
    rig.cmd(C.CONNECT)
    assert refused(rig.cmd(C.SIM_LEADER), ErrorCode.BUSY, "leader arm was not found")
    snap = rig.worker.snapshot()
    assert (snap.state, snap.leader_missing, snap.failure_hint) == (State.IDLE, True, None)


def test_a_leader_that_fails_later_leaves_the_sliders(sim, usb):
    rig = sim()
    rig.cmd(C.CONNECT)
    usb.plugged.add(LEADER)
    rig.leader.broken = True
    assert refused(rig.cmd(C.SIM_LEADER), ErrorCode.INTERNAL, "Could not connect the leader arm")
    snap = rig.worker.snapshot()
    assert (snap.state, snap.leader_missing) == (State.IDLE, True)
    assert not rig.leader.connected
    assert isinstance(rig.cmd(C.SIM_JOINTS, joints={"gripper": 50.0}), Ack)


def test_a_leader_with_another_calibration_is_checked_later_too(sim, usb):
    rig = sim(faults={"calib_mismatch"})
    rig.cmd(C.CONNECT)
    assert rig.state is State.IDLE
    usb.plugged.add(LEADER)
    rig.cmd(C.SIM_LEADER)
    snap = rig.worker.snapshot()
    assert (snap.state, snap.failure_hint) == (State.ERROR, FailureHint.CALIB_MISMATCH)


def test_only_a_missing_leader_can_be_connected_later(sim, usb):
    usb.plugged.add(LEADER)
    rig = sim()
    rig.cmd(C.CONNECT)
    assert refused(rig.cmd(C.SIM_LEADER), ErrorCode.UNSUPPORTED, "")
    assert rig.leader.opened == 1


def test_unplugged_while_it_drives_connect_goes_on_without_it(sim, usb):
    usb.plugged.add(LEADER)
    rig = sim()
    rig.cmd(C.CONNECT)
    usb.plugged.clear()

    def gone():
        raise ConnectionError("gone")

    rig.leader.read_positions = gone
    assert rig.wait_for(lambda s: s.state is State.ERROR, timeout=8)
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    snap = rig.worker.snapshot()
    assert (snap.state, snap.leader_missing) == (State.IDLE, True)


# ---------------------------------------------------------------- the real arm


@pytest.fixture
def real(usb):
    """Pretend arms with real ports: what the worker does with a device that is not simulated."""
    rig = Rig()
    rig.device.robot = _real(rig.device.robot, "so101_follower", FOLLOWER)
    rig.device.teleop = _real(rig.device.teleop, "so101_leader", LEADER)
    leader = Leader("leader", rig.device.teleop, call_log=rig.calls)
    leader.usb = usb
    rig.leader = rig.worker.leader = leader
    yield rig
    rig.close()


def test_a_real_arm_never_connects_without_its_leader(real, usb):
    usb.plugged.add(FOLLOWER)
    real.calls.clear()
    real.cmd(C.CONNECT)
    snap = real.worker.snapshot()
    assert (snap.state, snap.leader_missing) == (State.ERROR, False)
    assert snap.failure_hint is FailureHint.ARM_MISSING
    assert snap.message == (
        "The leader arm was not found. Plug in its USB cable, then press Connect again."
    )
    assert not real.follower.connected and "connect" not in [name for _, name in real.calls]


def test_both_arms_that_are_missing_are_named(real):
    real.cmd(C.CONNECT)
    assert real.worker.snapshot().message == (
        "The follower and the leader arm were not found. Plug in their USB cables, then press "
        "Connect again."
    )


def test_an_arm_that_is_plugged_in_but_silent_is_told_apart(real, usb):
    usb.plugged |= {FOLLOWER, LEADER}
    real.leader.broken = True
    real.cmd(C.CONNECT)
    snap = real.worker.snapshot()
    assert snap.failure_hint is FailureHint.LINK_LOST
    assert "Could not connect" in snap.message


def test_the_arm_that_failed_is_named_not_another_one(real, usb):
    usb.plugged.add(LEADER)
    real.leader.broken = True
    real.cmd(C.CONNECT)
    snap = real.worker.snapshot()
    assert snap.failure_hint is FailureHint.LINK_LOST
    assert LEADER in snap.message


def test_a_pretend_leader_is_never_missing(sim):
    rig = sim(kind="mock")
    rig.leader.connect = lambda: setattr(rig.leader, "connected", True)  # needs no port
    assert isinstance(rig.cmd(C.CONNECT), Ack)
    assert rig.worker.snapshot().leader_missing is False


def test_a_real_arm_has_no_leader_to_connect_later(rig_connected):
    assert refused(rig_connected.cmd(C.SIM_LEADER), ErrorCode.UNSUPPORTED, "simulated arm")


@pytest.fixture
def rig_connected():
    rig = Rig()
    rig.cmd(C.CONNECT)
    yield rig
    rig.close()


# ---------------------------------------------------------------- doctor


@pytest.mark.parametrize(("sim", "status"), [(True, doctor.WARN), (False, doctor.FAIL)])
def test_doctor_only_warns_of_a_missing_leader_in_the_simulation(usb, sim, status):
    device = load_device(BUILTIN_DEVICES / ("sim.yaml" if sim else "mock.yaml"))
    device.teleop = _real(device.teleop, "so101_leader", LEADER)
    if not sim:
        device.robot = _real(device.robot, "so101_follower", FOLLOWER)
    found = {check.name: check for check in doctor._hardware_checks(device)}
    assert found["leader port"].status == status
    assert ("sliders" in found["leader port"].fix) is sim

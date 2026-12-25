"""The simulated arm without a leader stays still, and it takes models of the real arm."""

import time

from armlab import paths
from armlab.config import load_device
from armlab.hw.factory import build_backends
from armlab.hw.mock import REST_POSE
from tests.test_worker import Rig
from tests.test_worker_policy import C, load


def test_nobody_holds_the_pretend_leader_of_a_simulated_arm(monkeypatch):
    monkeypatch.setattr("armlab.hw.sim.build_sim", lambda *_: (None, None))
    device = load_device(paths.BUILTIN_DEVICES / "sim.yaml")
    _, leader, _ = build_backends(device)
    first = leader.read_positions()
    time.sleep(0.05)
    assert leader.read_positions() == first == REST_POSE


def test_a_model_of_the_real_arm_can_be_tried_in_the_simulation(monkeypatch):
    rig = Rig()
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        load(rig, calibration="a" * 64)
        assert rig.wait_for(lambda s: s.policy.start_problem == "calibration")
        monkeypatch.setattr(type(rig.worker.device), "is_sim", property(lambda _: True))
        assert rig.wait_for(lambda s: s.policy.start_problem != "calibration")
    finally:
        rig.close()

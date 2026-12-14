"""A lost connection must not drop the follower (found on the real arm, 2026-12-15: the leader's
cable was pulled with the follower in the air, and it fell because releasing the hardware cut its
torque)."""

from __future__ import annotations

from armlab.protocol import State
from tests.test_worker import C, Rig


def _teleop(rig):
    rig.cmd(C.CONNECT)
    rig.cmd(C.TELEOP_START)
    assert rig.wait_for(lambda s: s.job.phase == "follow", timeout=5)


def _unplug_leader(rig):
    def gone():
        raise ConnectionError("Failed to sync read 'Present_Position' [TxRxResult] Port is in use!")

    rig.leader.read_positions = gone


def test_losing_the_leader_leaves_the_follower_holding_with_torque_on():
    r = Rig()
    try:
        _teleop(r)
        assert r.follower.torque_on
        _unplug_leader(r)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=3)
        assert r.follower.torque_on, "the follower was released and would fall"
        assert "keeps holding" in (r.worker.snapshot().message or "")
    finally:
        r.close()


def test_a_connect_that_fails_on_the_leader_does_not_release_a_holding_follower():
    r = Rig()
    try:
        _teleop(r)
        _unplug_leader(r)
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=3)

        def no_leader():
            raise ConnectionError("leader is not there")

        r.leader.connect = no_leader
        r.cmd(C.CONNECT)  # pressed before the cable is back
        assert r.wait_for(lambda s: s.state == State.ERROR, timeout=3)
        assert r.follower.torque_on
    finally:
        r.close()


def test_disconnecting_on_purpose_still_releases_the_follower():
    r = Rig()
    try:
        r.cmd(C.CONNECT)
        assert r.follower.torque_on
        r.cmd(C.DISCONNECT)
        assert r.wait_for(lambda s: s.state == State.DISCONNECTED, timeout=3)
        assert not r.follower.torque_on
    finally:
        r.close()


def test_with_the_leader_missing_connect_never_touches_the_follower():
    """Configuring a follower releases its torque for a moment: every press of Connect with the
    leader unplugged lowered a holding arm another step (seen on the real arm)."""
    r = Rig()
    try:

        def no_leader():
            raise ConnectionError("leader is not there")

        r.leader.connect = no_leader
        for _ in range(3):
            r.cmd(C.CONNECT)
            assert r.wait_for(lambda s: s.state == State.ERROR, timeout=3)
        assert ("armlab-worker", "connect") not in r.calls
    finally:
        r.close()

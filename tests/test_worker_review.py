"""A finished take waits for "keep" or "again" (record_start with ``review``).

A take that waits is complete: nothing but the person's decision may throw it away."""

from __future__ import annotations

import time

import pytest

from armlab.protocol import Ack, Command, CommandType, ErrorCode, ErrorMsg, State
from armlab.recording import read_sidecar, validate_request
from tests.test_recording import (  # noqa: F401
    FAST,
    Factory,
    encoding_rig,
    info,
    record_one,
    setup,
    short_episodes,
    wait_phase,
)
from tests.test_worker import Rig

C = CommandType


def begin(rig, episodes=2, episode_s=0.3, **more):
    args = {"dataset": "demo", "task": "pick the cube", "countdown_s": 0, "review": True, **more}
    got = rig.cmd(C.RECORD_START, episodes=episodes, episode_s=episode_s, **args)
    assert isinstance(got, Ack), got


def take(rig):
    """From "ready" to a finished take that waits."""
    assert wait_phase(rig, "ready")
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert wait_phase(rig, "review")


def closed(rig, state=State.IDLE):
    assert rig.wait_for(lambda s: s.state == state and s.job.dataset is None, timeout=5)


def job(rig):
    return rig.worker.snapshot().job


def test_review_is_off_unless_asked_for():
    base = {"dataset": "x", "task": "t", "episodes": 1, "episode_s": 1}
    assert validate_request(base)[0]["review"] is False
    assert validate_request({**base, "review": True})[0]["review"] is True
    assert validate_request({**base, "review": "yes"}) == (None, "review must be true or false")


def test_without_review_nothing_changes(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episodes=1, review=False)
    record_one(rig)  # fails on any phase between recording and saving that waits
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 1


def test_a_take_waits_and_is_saved_when_kept(setup):  # noqa: F811
    rig, factory, root = setup
    begin(rig)
    take(rig)
    time.sleep(0.3)
    snap = rig.worker.snapshot()
    assert snap.state is State.RESETTING and snap.job.phase == "review"
    assert snap.job.take.frames == snap.job.frame == factory.made[0].frames_in_buffer() > 0
    assert snap.job.take.index == 0 and snap.job.last_episode is None
    assert factory.made[0].episode_lengths == [] and info(root / "demo")["total_episodes"] == 0
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert wait_phase(rig, "ready")
    assert job(rig).episode == 1 and job(rig).take is None
    assert job(rig).last_episode.index == 0
    take(rig)
    rig.cmd(C.RECORD_NEXT)
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 2


def test_no_frames_are_added_while_the_arm_goes_on_following(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig)
    take(rig)
    frames, goal = factory.made[0].frames_in_buffer(), dict(rig.follower.goal)
    time.sleep(0.4)
    assert factory.made[0].frames_in_buffer() == frames
    assert rig.follower.goal != goal


def test_again_discards_the_take_and_keeps_its_number(setup):  # noqa: F811
    rig, factory, root = setup
    begin(rig, episodes=1)
    take(rig)
    assert isinstance(rig.cmd(C.RECORD_RERECORD), Ack)
    now = job(rig)
    assert (now.phase, now.episode, now.frame, now.take, now.redone) == ("ready", 0, 0, None, 1)
    assert factory.made[0].frames_in_buffer() == 0
    take(rig)
    rig.cmd(C.RECORD_NEXT)
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 1
    assert [row["index"] for row in read_sidecar(root / "demo")["episodes"]] == [0]


def test_an_old_token_cannot_decide(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episode_s=0.5)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "recording")
    old = job(rig).phase_token
    assert wait_phase(rig, "review")
    for kind in (C.RECORD_NEXT, C.RECORD_RERECORD, C.RECORD_STOP):
        got = rig.cmd(kind, expected_phase_token=old)
        assert isinstance(got, ErrorMsg) and got.code is ErrorCode.STALE_PHASE
    assert job(rig).phase == "review" and factory.made[0].frames_in_buffer() > 0


def test_enter_twice_keeps_one_take_and_starts_nothing(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig)
    take(rig)
    token = job(rig).phase_token
    both = [
        rig.worker.submit(Command(type=C.RECORD_NEXT, args={"expected_phase_token": token}))
        for _ in range(2)
    ]
    assert isinstance(both[0].result(3), Ack)
    assert both[1].result(3).code is ErrorCode.STALE_PHASE
    assert wait_phase(rig, "ready")
    time.sleep(0.3)
    assert job(rig).phase == "ready" and len(factory.made[0].episode_lengths) == 1


def test_again_is_refused_where_there_is_no_take(setup):  # noqa: F811
    rig, _, _ = setup
    begin(rig, countdown_s=5)
    assert wait_phase(rig, "ready")
    assert rig.cmd(C.RECORD_RERECORD).code is ErrorCode.BUSY
    rig.cmd(C.RECORD_NEXT)
    assert wait_phase(rig, "countdown")
    assert rig.cmd(C.RECORD_RERECORD).code is ErrorCode.BUSY


def test_finish_keeps_the_waiting_take_and_can_discard_it(setup):  # noqa: F811
    rig, factory, root = setup
    begin(rig, episodes=3)
    take(rig)
    assert rig.cmd(C.RECORD_STOP, keep="no").code is ErrorCode.RANGE
    assert job(rig).phase == "review"
    rig.cmd(C.RECORD_STOP)
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 1
    begin(rig, dataset="other")
    take(rig)
    rig.cmd(C.RECORD_STOP, keep=False)
    closed(rig)
    assert factory.made[1].episode_lengths == [] and not (root / "other").exists()


def test_finish_without_keeping_also_drops_an_episode_that_still_runs(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 35, timeout=4)
    rig.cmd(C.RECORD_STOP, keep=False)
    closed(rig)
    assert factory.made[0].episode_lengths == []


def test_finish_during_an_episode_asks_nothing_more(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episode_s=30)
    assert wait_phase(rig, "ready")
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: (s.job.frame or 0) >= 35, timeout=4)
    rig.cmd(C.RECORD_STOP)
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 1


def test_appending_then_discarding_leaves_the_old_episodes(setup):  # noqa: F811
    rig, factory, root = setup
    begin(rig, episodes=1, review=False)
    record_one(rig)
    closed(rig)
    before = info(root / "demo")
    begin(rig, append=True)
    take(rig)
    assert job(rig).take.index == 1
    rig.cmd(C.RECORD_STOP, keep=False)
    closed(rig)
    assert info(root / "demo") == before
    side = read_sidecar(root / "demo")
    assert side["episodes_saved"] == 1 and side["recording_status"] == "complete"
    assert [row["index"] for row in side["episodes"]] == [0]


# ------------------------------------------------- whatever goes wrong, the take is not lost


def test_stop_holds_and_saves_the_take(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episodes=3)
    take(rig)
    assert isinstance(rig.worker.request_stop("s").result(2), Ack)
    held = dict(rig.follower.goal)
    closed(rig)
    assert rig.follower.goal == held
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed


def test_estop_holds_first_and_then_saves_the_take(setup):  # noqa: F811
    rig, factory, root = setup
    begin(rig, episodes=3)
    take(rig)
    save = factory.made[0].save_episode

    def noted():
        rig.calls.append(("dataset", "save"))
        time.sleep(0.2)  # long enough for a second press
        save()

    factory.made[0].save_episode = noted
    mark = len(rig.calls)
    assert isinstance(rig.worker.request_estop("e").result(2), Ack)
    assert isinstance(rig.worker.request_estop("again").result(2), Ack)
    closed(rig, State.ESTOP)
    after = [name for _, name in rig.calls[mark:]]
    assert after.index("hold") < after.index("save")
    assert "write_goal" not in after[after.index("hold") :]
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed
    assert read_sidecar(root / "demo")["recording_status"] == "complete"
    assert rig.worker.snapshot().message == "Episode 1 was complete, so it was saved."


def test_only_a_take_that_a_stop_decided_about_is_reported(setup):  # noqa: F811
    rig, _, _ = setup
    begin(rig, episodes=1)
    take(rig)
    rig.cmd(C.RECORD_NEXT)
    closed(rig)
    assert rig.worker.snapshot().message is None


def test_a_fault_saves_the_take(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episodes=3)
    take(rig)

    def broken(*_):
        raise RuntimeError("the arm answers nonsense")

    rig.leader.read_positions = broken
    assert rig.wait_for(lambda s: s.job.dataset is None, timeout=6)
    assert rig.state is not State.RESETTING
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed


def test_a_closed_tab_saves_the_take(setup, monkeypatch):  # noqa: F811
    import armlab.worker as worker_mod

    monkeypatch.setattr(worker_mod, "CLIENT_GONE_GRACE_S", 0.2)
    rig, factory, _ = setup
    begin(rig, episodes=3)
    take(rig)
    rig.worker.set_clients(0)
    rig.worker.client_gone()
    closed(rig)
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed


@pytest.mark.parametrize("slow", [False, True], ids=["quick save", "slow save"])
def test_closing_the_agent_saves_the_take(tmp_path, slow):
    factory = Factory(slow=slow)
    rig = Rig(safety=FAST, dataset_factory=factory, write_root=tmp_path)
    rig.cmd(C.CONNECT)
    begin(rig, episodes=3)
    take(rig)
    rig.close()
    assert len(factory.made[0].episode_lengths) == 1 and factory.made[0].closed
    side = read_sidecar(tmp_path / "demo")
    assert side["recording_status"] == "complete" and side["episodes_saved"] == 1


def test_a_take_that_cannot_be_saved_is_reported(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig, episodes=3)
    take(rig)

    def full():
        raise OSError("No space left on device")

    factory.made[0].save_episode = full
    rig.cmd(C.RECORD_NEXT)
    assert rig.wait_for(lambda s: s.state is State.ERROR, timeout=4)
    assert "No space" in rig.worker.snapshot().message


def test_a_silent_camera_does_not_touch_the_waiting_take(setup):  # noqa: F811
    rig, factory, _ = setup
    begin(rig)
    take(rig)
    rig.worker._camera_ok = False
    assert rig.cmd(C.SIM_RESET).code in (ErrorCode.BUSY, ErrorCode.UNSUPPORTED)
    assert isinstance(rig.cmd(C.RECORD_NEXT), Ack)
    assert rig.wait_for(lambda s: s.job.last_episode is not None, timeout=4)
    assert len(factory.made[0].episode_lengths) == 1


def test_streaming_a_discarded_take_leaves_no_video_behind(encoding_rig):  # noqa: F811
    rig, made = encoding_rig
    begin(rig, episodes=1, episode_s=0.4)
    take(rig)
    assert isinstance(rig.cmd(C.RECORD_RERECORD), Ack)
    made[0].value = 220
    take(rig)
    time.sleep(0.3)  # the encoder waits with the person
    rig.cmd(C.RECORD_NEXT)
    closed(rig)
    assert len(made[0].videos) == 1 and len(made[0].episode_lengths) == 1
    assert not list(made[0].path.glob("tmp-armlab-stream-*"))

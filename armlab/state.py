"""State machine tables: which commands are allowed where, and which transitions are legal."""

from __future__ import annotations

from armlab.protocol import CommandType as C
from armlab.protocol import State as S

# stop / estop are accepted in every state (fast path, see docs/architecture.md). What a person
# allows AI apps can be taken back in every state too.
ALWAYS_ALLOWED: frozenset[C] = frozenset({C.STOP, C.ESTOP, C.ASSISTANT_ALLOW})

ALLOWED: dict[S, frozenset[C]] = {
    S.DISCONNECTED: frozenset({C.CONNECT, C.SIM_SCENE}),
    S.CONNECTING: frozenset(),
    S.IDLE: frozenset(
        {
            C.DISCONNECT,
            C.TELEOP_START,
            C.REST_SAVE,
            C.REST_GO,
            C.PARK,
            C.CALIB_WRITE,
            C.RECORD_START,
            C.POLICY_HOME,
            C.POLICY_START,
            C.REPLAY_HOME,
            C.REPLAY_START,
            C.PREVIEW_SET,
            C.SIM_GRIPPER,
            C.SIM_RESET,
            C.SIM_JOINTS,
            C.SIM_LEADER,
            C.SIM_PLAY,
            C.CAMERA_RECONNECT,
        }
    ),
    S.TELEOP: frozenset(
        {C.RECORD_START, C.PREVIEW_SET, C.SIM_GRIPPER, C.SIM_RESET, C.CAMERA_RECONNECT}
    ),
    S.RECORDING: frozenset({C.RECORD_NEXT, C.RECORD_RERECORD, C.RECORD_STOP, C.PREVIEW_SET}),
    # camera_reconnect, sim_reset: only between episodes (the worker checks the "ready" phase).
    # record_rerecord: only for a take that waits for a decision (the "review" phase).
    S.RESETTING: frozenset(
        {
            C.RECORD_NEXT,
            C.RECORD_RERECORD,
            C.RECORD_STOP,
            C.PREVIEW_SET,
            C.SIM_RESET,
            C.CAMERA_RECONNECT,
        }
    ),
    S.SAVING: frozenset({C.RECORD_NEXT, C.RECORD_STOP, C.PREVIEW_SET}),
    S.REPLAY: frozenset({C.PREVIEW_SET}),
    S.PARKING: frozenset({C.SIM_JOINTS}),  # only a move by hand (the worker checks the phase)
    S.POLICY: frozenset({C.PREVIEW_SET}),
    S.ERROR: frozenset({C.CONNECT, C.DISCONNECT, C.CALIB_WRITE, C.PREVIEW_SET}),
    S.ESTOP: frozenset({C.ESTOP_RESET, C.DISCONNECT}),
}

VALID_TRANSITIONS: dict[S, frozenset[S]] = {
    S.DISCONNECTED: frozenset({S.CONNECTING, S.ESTOP}),
    S.CONNECTING: frozenset({S.IDLE, S.ERROR, S.DISCONNECTED}),
    S.IDLE: frozenset(
        {
            S.TELEOP,
            S.RECORDING,
            S.REPLAY,
            S.PARKING,
            S.POLICY,
            S.DISCONNECTED,
            S.ESTOP,
            S.ERROR,
        }
    ),
    S.TELEOP: frozenset({S.IDLE, S.ESTOP, S.ERROR}),
    S.RECORDING: frozenset({S.RESETTING, S.SAVING, S.IDLE, S.ESTOP, S.ERROR}),
    S.RESETTING: frozenset({S.RECORDING, S.SAVING, S.IDLE, S.ESTOP, S.ERROR}),
    S.SAVING: frozenset({S.RESETTING, S.RECORDING, S.IDLE, S.ESTOP, S.ERROR}),
    S.REPLAY: frozenset({S.IDLE, S.ESTOP, S.ERROR}),
    S.PARKING: frozenset({S.IDLE, S.DISCONNECTED, S.ESTOP, S.ERROR}),
    S.POLICY: frozenset({S.IDLE, S.ESTOP, S.ERROR}),
    S.ERROR: frozenset({S.CONNECTING, S.DISCONNECTED}),
    S.ESTOP: frozenset({S.IDLE, S.DISCONNECTED}),
}


def is_allowed(state: S, cmd: C) -> bool:
    """True if ``cmd`` may be accepted while in ``state``."""
    return cmd in ALWAYS_ALLOWED or cmd in ALLOWED[state]


def is_valid_transition(src: S, dst: S) -> bool:
    return src == dst or dst in VALID_TRANSITIONS[src]


class InvalidTransition(RuntimeError):
    def __init__(self, src: S, dst: S):
        super().__init__(f"invalid transition {src.value} -> {dst.value}")
        self.src = src
        self.dst = dst


def check_transition(src: S, dst: S) -> None:
    if not is_valid_transition(src, dst):
        raise InvalidTransition(src, dst)

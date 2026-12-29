"""What an AI app may ask of the arm, and how what it asked for ends.

The control thread owns this and asks it while a command is carried out: whoever checked earlier
would not see that a person pressed Stop, took over, or changed to the real arm meanwhile. How the
arm moves, its speed, its limits and the emergency stop are not decided here."""

from __future__ import annotations

import itertools
from collections import deque
from typing import Any, Literal

from armlab.protocol import AssistantStatus, State
from armlab.protocol import CommandType as C

# Everything that an AI app can ask for. No joint goals, no real arms, no unlocking.
COMMANDS = frozenset(
    {
        C.CONNECT,
        C.DISCONNECT,
        C.SIM_SCENE,
        C.SIM_RESET,
        C.SIM_GRIPPER,
        C.REST_GO,
        C.SIM_PLAY,
        C.REPLAY_HOME,
        C.REPLAY_START,
        C.POLICY_HOME,
        C.POLICY_START,
    }
)
AFTER_STOP_S = 20.0  # a person who pressed Stop is asked before anything moves again

ONLY_SIM = "An AI app can only move the simulated arm."
UNKNOWN = "An AI app cannot do this. A person does it in the panel."
NOT_ALLOWED = (
    "No person has allowed this. Ask them to switch on "
    '"Let AI apps move the simulated arm" on the Operate page.'
)
OTHER_GRANT = (
    "The permission was taken back after you began, and given again. Ask the person before you go "
    "on."
)
STOPPED = "The arm was stopped after you looked. Ask the person before you go on."
ASK_FIRST = "A person pressed Stop just now. Ask them before the arm moves again."
BUSY = "The arm is busy, and a person goes first. Look at arm_status and try again later."
GONE = "Nobody waits for this call any more."
NO_ROUND = "An evaluation round is for a person to run, in the panel."
MOVED = "The arm or an object was moved meanwhile. Look again and repeat it."
CHANGED = "The arm or its scene was changed meanwhile. Look again."
NO_PANEL = "The panel that allowed it was closed or lost its connection."
WITHDRAWN = "The person took the permission back."

_grants = itertools.count(1)  # of the whole process: the guard of another arm goes on counting

Ended = Literal["done", "stop", "estop", "problem"]


class Assisted:
    def __init__(self) -> None:
        self.allowed = False  # other threads only take it back
        self.grant: int | None = None  # which permission it is: what began under another is over
        self.panel = 0  # how often the panel with control was gone; only its thread counts
        self._name: str | None = None  # who moves the arm now
        self._call: str | None = None  # the last call that moved it
        self._ended: Ended | None = None
        self._message: str | None = None
        self._stops = self._panel = 0  # as the movement began
        self.resets = 0  # of the objects, as the last movement ended
        self._end: tuple[Ended, str] | None = None  # decided, the arm is being stopped
        self._person_stopped = float("-inf")
        self._gone: deque[str] = deque(maxlen=64)  # calls that nobody waits for

    @property
    def moving(self) -> str | None:
        return self._name

    def refusal(
        self, cmd: C, args: dict[str, Any], *, state: State, stops: int, clients: int, now: float
    ) -> str | None:
        """Why the command must not be carried out now. The arm is the simulated one."""
        who = args["assistant"]
        if cmd not in COMMANDS or not isinstance(who, dict) or who.keys() != {"name", "call"}:
            return UNKNOWN
        if not all(isinstance(value, str) and value for value in who.values()):
            return UNKNOWN
        if not self.allowed or clients == 0:
            return NOT_ALLOWED
        if self.grant is None or args.get("grant") != self.grant:
            return OTHER_GRANT
        if type(args.get("stops")) is not int or args["stops"] != stops:
            return STOPPED
        if who["call"] in self._gone:
            return GONE
        if now - self._person_stopped < AFTER_STOP_S:
            return ASK_FIRST
        if cmd in (C.CONNECT, C.SIM_SCENE):
            if state is not State.DISCONNECTED:
                return BUSY
        elif cmd is C.DISCONNECT and args.get("restore") and state is State.ERROR:
            pass
        elif state is not State.IDLE:
            return BUSY
        if cmd is C.DISCONNECT and args.get("park"):
            return UNKNOWN
        return NO_ROUND if args.get("trial") is not None else None

    def allow(self) -> None:
        if not self.allowed:
            self.grant = next(_grants)
        self.allowed = True

    def person_stopped(self, now: float, *, emergency: bool) -> None:
        self._person_stopped = now
        if emergency:
            self.allowed = False

    def panel_gone(self) -> None:
        """Counted, not only seen: the next one can be there before the control thread looks."""
        self.panel += 1
        self.allowed = False

    def begin(self, who: dict[str, str], stops: int, panel: int) -> None:
        """``stops`` and ``panel``: as they were when it was allowed."""
        self._name, self._call = who["name"], who["call"]
        self._stops, self._panel = stops, panel
        self._ended = self._message = self._end = None

    def withdraw(self) -> None:
        self.allowed = False
        if self._name is not None:
            self._end = ("stop", WITHDRAWN)

    def give_up(self, call: str) -> None:
        """Any thread."""
        self._gone.append(call)

    def must_end(self, clients: int) -> str | None:
        """Why the movement of an AI app has to stop now; None: it goes on, or there is none."""
        if self._name is None:
            return None
        if self._end is None and (clients == 0 or self.panel != self._panel):
            self._end = ("problem", NO_PANEL)
        if self._end is None and self._call in self._gone:
            self._end = ("problem", GONE)
        return self._end and self._end[1]

    def finish(self, dst: State, stops: int, problem: str | None, resets: int = 0) -> None:
        """The arm left the states in which it moves. ``problem``: why a run ended early."""
        if dst is State.ESTOP:  # also one that nobody pressed
            self.allowed = False
        if self._name is None:
            return
        if dst is State.ESTOP:
            self._ended = "estop"
        elif stops != self._stops:
            self._ended = "stop"
        elif self._end is not None:
            self._ended, self._message = self._end
        elif problem is not None or dst is not State.IDLE:
            self._ended, self._message = "problem", problem
        else:
            self._ended = "done"
        self.resets = resets
        self._name = self._end = None

    def status(self) -> AssistantStatus:
        return AssistantStatus(
            allowed=self.allowed,
            grant=self.grant,
            moving=self._name,
            call=self._call,
            ended=self._ended,
            message=self._message,
        )

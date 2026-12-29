"""From the real arm to the simulated one and back, in one request.

The real arm goes to its rest pose and is let go, then the other arm takes over. Only the simulated
arm connects by itself: the real one never moves or switches its motors on without a press.

A connected simulated arm gets another scene in the same way: let go, change, connect.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from armlab import assisted, config
from armlab.agent.conflict import OperationRunning, RuntimeConflict, SwitchRefused
from armlab.config import SIM_INSTALL, selected_device
from armlab.protocol import (
    Ack,
    Command,
    CommandType,
    ErrorCode,
    ErrorMsg,
    ReleasedForUndo,
    RestoredScene,
    State,
    StatusSnapshot,
    SwitchStatus,
)
from armlab.sim import scenefile
from armlab.sim import settings as sim_settings
from armlab.sim.scenestore import SceneConflict, SceneNotFound, SceneStore

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime

log = logging.getLogger(__name__)

Target = Literal["sim", "real"]
Leave = Literal["rest", "release"]
POLL_S = 0.02
SETTLE_S = 5.0  # for a stop, a release and short requests that are still being answered
CONNECT_S = 60.0  # the simulation starts a process of its own
REFUSED = {
    State.PARKING: "Wait until the arm is still.",
    State.CONNECTING: "Wait until the arm is still.",
    State.RECORDING: "Finish the recording first.",
    State.RESETTING: "Finish the recording first.",
    State.SAVING: "Finish the recording first.",
    State.POLICY: "Stop the model first.",
    State.REPLAY: "Stop the replay first.",
    State.ESTOP: "Unlock the arm first.",
}


class _Ended(Exception):
    """The switch does not go on; the message says why."""


@dataclass(frozen=True)
class _Restore:
    scene: str
    file: scenefile.SceneFile | None
    trying: bool
    connected: bool
    saved: str | None
    previous: str | None
    undo: str | None


class TargetSwitch:
    """At most one switch at a time. The runtime's lock is never held while it waits.

    A stop, an E-STOP or a closed tab gives it up: ``cancel`` returns only after no further command
    can be sent, and takes back one that still waits in the worker's queue. The worker answers a
    stop before its queue, so a waiting park would move the arm after the stop.
    """

    def __init__(self, runtime: AgentRuntime) -> None:
        self._runtime = runtime
        self._lock = threading.Lock()  # taken before the runtime's lock, never after it
        self._status: SwitchStatus | None = None
        self._thread: threading.Thread | None = None
        self._why: str | None = None  # why it was given up
        self._chosen = False  # the scene has been changed
        self._stops = 0  # counts every stop, also one that arrives while a switch is still checked
        self._commands = 0  # counts what others sent: it may make the finished check untrue
        self._person_commands = 0
        self._given_up = threading.Event()
        self._sent: concurrent.futures.Future | None = None
        self._assistant: dict | None = None

    # ------------------------------------------------------------------ for the runtime

    def status(self) -> SwitchStatus | None:
        return self._status

    @property
    def active(self) -> bool:
        status = self._status
        return status is not None and status.step not in ("done", "failed")

    def mine(self) -> bool:
        return threading.current_thread() is self._thread

    @property
    def commands(self) -> int:
        return self._person_commands

    @property
    def interruptions(self) -> int:
        return self._stops

    def admit(self, cmd: Command) -> concurrent.futures.Future | None:
        """Pass a command on, unless the arm is being switched (None). Under the lock, so that a
        command and a switch that begin together never both go ahead."""
        with self._lock:
            if self.active:
                if (
                    self._assistant is not None
                    and cmd.type is CommandType.ASSISTANT_ALLOW
                    and cmd.args.get("on") is False
                ):
                    self._why = assisted.WITHDRAWN
                    self._given_up.set()
                    if self._sent is not None:
                        self._sent.cancel()
                    return self._runtime.submit_for_switch(cmd)
                return None
            expected = cmd.args.get("person_commands")
            if (
                "assistant" in cmd.args
                and expected is not None
                and (
                    expected != self._person_commands
                    or cmd.args.get("generation") != self._runtime.generation
                    or cmd.args.get("person_stops") != self._runtime.person_stops
                    or cmd.args.get("interruptions") != self._stops
                )
            ):
                return self._runtime._completed(
                    ErrorMsg(
                        id=cmd.id,
                        cmd=cmd.type.value,
                        code=ErrorCode.BUSY,
                        message=assisted.CHANGED,
                    )
                )
            if cmd.type is not CommandType.PREVIEW_SET or self._assistant is None:
                self._status = None  # how the last switch ended is no longer news
            if cmd.type is not CommandType.PREVIEW_SET:
                self._commands += 1
                if "assistant" not in cmd.args:
                    self._person_commands += 1
            return self._runtime.submit_for_switch(cmd)

    def cancel(self, why: str, *, call: str | None = None) -> bool:
        """Give up a switch, also one that is still being checked; False if none was running."""
        with self._lock:
            if call is not None and (
                self._assistant is None or self._assistant["assistant"]["call"] != call
            ):
                return False
            self._stops += 1
            if not self.active:
                return False
            if self._why is None:
                self._why = why
            self._given_up.set()
            if self._sent is not None:
                self._sent.cancel()
            return True

    def join(self, timeout: float) -> None:
        if (thread := self._thread) is not None:
            thread.join(timeout)

    def start(
        self,
        to: Target,
        leave: Leave | None,
        scene: str | None = None,
        *,
        assistant: dict | None = None,
        gone: threading.Event | None = None,
        draft: scenefile.SceneFile | None = None,
        undo: str | None = None,
    ) -> str:
        """Check everything that can be checked while the arm still holds, then begin."""
        # Not under the lock: an E-STOP takes it, and the check reads files. What changes after the
        # check ends the switch when it meets a state that it does not expect. A stop leaves no such
        # state behind, so it is counted: the arm must not start to move after it. So is any other
        # command: a recording that begins now must not be ended by a switch checked before it.
        stops, commands = self._stops, self._commands
        busy = SwitchRefused("busy", "The arm is being switched already.")
        if self.active:
            raise busy
        revision = None
        restore: _Restore | None = None
        snap = self._runtime.snapshot()
        if undo is not None:
            if (
                not snap.sim
                or snap.mode != "run"
                or undo != snap.sim_scene_undo
                or snap.sim_scene_previous is None
            ):
                raise SwitchRefused("busy", assisted.CHANGED)
            scene = snap.sim_scene_previous
        if draft is not None:
            if assistant is None or not snap.sim or snap.sim_scene is None:
                raise SwitchRefused("unavailable", assisted.ONLY_SIM)
            scene = snap.sim_scene
        if assistant is not None:
            snap = self._runtime.snapshot()
            if to != "sim" or not snap.sim or snap.mode != "run":
                raise SwitchRefused("unavailable", assisted.ONLY_SIM)
            self._check_calm(snap)
            if snap.state not in (State.IDLE, State.DISCONNECTED):
                raise SwitchRefused("busy", assisted.BUSY)
            if not snap.assistant.allowed or snap.assistant.grant != assistant["grant"]:
                raise SwitchRefused("busy", assisted.NOT_ALLOWED)
            if snap.stops != assistant["stops"]:
                raise SwitchRefused("busy", assisted.STOPPED)
            if self._runtime.commands_running():
                raise busy
            with self._runtime.operation() as worker:
                if why := worker.assistant_environment_refusal():
                    raise SwitchRefused("unavailable", why)
                arm = getattr(worker, "follower", None)
                prev_scene = getattr(arm, "scene_name", None)
                prev_file = getattr(arm, "scene_file", None)
                prev_trying = bool(getattr(arm, "scene_trying", False))
                settings_path = getattr(worker, "_sim_settings_path", None)
            if scene is None or draft is not None:
                state = snap.state
            else:
                state, revision = self._check_scene(to, scene)
                if undo is None:
                    kept = SceneStore().kept_check(revision)
                    if kept is not None and not kept["ok"]:
                        why = next(
                            (p.get("message", "") for p in kept["problems"] if p.get("blocking")),
                            "",
                        )
                        raise SwitchRefused(
                            "scene",
                            f"This scene did not pass its check. {why} "
                            "Fix it with scene_check first.".strip(),
                        )
            if scene is not None and isinstance(prev_scene, str):
                prev_saved = (
                    (
                        snap.sim_scene_previous
                        if prev_trying and snap.sim_scene_previous
                        else prev_scene
                    )
                    if draft is None
                    else None
                )
                if draft is None and settings_path is not None:
                    prev_saved = sim_settings.load(settings_path)["scene"]
                restore = _Restore(
                    prev_scene,
                    prev_file,
                    prev_trying,
                    state is not State.DISCONNECTED,
                    prev_saved,
                    snap.sim_scene_previous,
                    snap.sim_scene_undo,
                )
        else:
            state = self._check(to, leave) if scene is None else self._check_scene(to, scene)[0]
            if undo is not None and state not in (
                State.IDLE,
                State.DISCONNECTED,
                State.TELEOP,
                State.ERROR,
            ):
                raise SwitchRefused("busy", assisted.BUSY)
        if self._runtime.sim:
            leave = "release"  # a simulated arm cannot fall on anything
        with self._lock:
            if self.active:
                raise busy
            if undo is not None and self._runtime.snapshot().sim_scene_undo != undo:
                raise SwitchRefused("busy", assisted.CHANGED)
            if gone is not None and gone.is_set():
                raise SwitchRefused("busy", assisted.GONE)
            if assistant is not None and assistant.get("generation") != self._runtime.generation:
                raise SwitchRefused("busy", assisted.CHANGED)
            if assistant is not None and (
                assistant.get("person_stops") != self._runtime.person_stops
                or assistant.get("interruptions") != self._stops
            ):
                raise SwitchRefused("busy", assisted.STOPPED)
            if self._stops != stops:
                raise SwitchRefused("busy", "Stopped. The arm was not switched.")
            if (
                (
                    assistant is not None
                    and assistant.get("person_commands") != self._person_commands
                )
                or self._commands != commands
                or self._runtime.commands_running()
            ):
                raise SwitchRefused(
                    "busy",
                    assisted.CHANGED
                    if assistant is not None
                    else "The arm just got another command. Try again.",
                )
            status = SwitchStatus(
                id=uuid.uuid4().hex[:12],
                to=to,
                step="releasing",
                scene=scene,
                temporary=draft is not None,
            )
            if state is State.TELEOP:
                status.step = "stopping"
            elif state is not State.DISCONNECTED and leave == "rest":
                status.step = "parking"
            self._status, self._why, self._sent = status, None, None
            self._chosen = False
            self._assistant = assistant
            self._given_up.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(to, leave, state, scene, revision, draft, undo, restore),
                name="armlab-switch",
                daemon=True,
            )
            self._thread.start()
            return status.id

    # ------------------------------------------------------------------ before the arm moves

    def _check(self, to: Target, leave: Leave | None) -> State:
        runtime = self._runtime
        available, reason = runtime.sim_switch_info()
        if not available or reason:
            raise SwitchRefused("unavailable", reason or "This agent cannot switch modes.")
        if (to == "sim") == runtime.sim:
            raise SwitchRefused("unavailable", "This arm is in use already.")
        snap = runtime.snapshot()
        self._check_calm(snap)
        if not runtime.jobs.is_idle():
            raise SwitchRefused("busy", "Finish queued or running jobs before switching the arm.")
        if to == "sim" and not config.sim_available():
            raise SwitchRefused("unavailable", SIM_INSTALL)
        try:
            selected_device(runtime.entry.path, sim=to == "sim")
        except Exception as exc:
            raise SwitchRefused("unavailable", f"The device file cannot be used: {exc}") from exc
        if not runtime.sim and snap.state is not State.DISCONNECTED:
            if leave is None:
                raise SwitchRefused("needs_choice", "Choose how the arm lets go.")
            if leave == "rest" and snap.state is State.ERROR:
                raise SwitchRefused(
                    "needs_rest", "After a problem the arm does not move by itself. Release it."
                )
            if leave == "rest" and not snap.rest.valid:
                raise SwitchRefused("needs_rest", "No rest pose is saved for this calibration.")
        return snap.state

    def _check_scene(self, to: Target, scene: str) -> tuple[State, str]:
        """The arm keeps its scene unless the new one can be read."""
        if to != "sim" or not self._runtime.sim:
            raise SwitchRefused("unavailable", "Only a simulated arm has scenes.")
        snap = self._runtime.snapshot()
        self._check_calm(snap)
        try:
            revision = scenefile.revision(SceneStore().get(scene))
        except (SceneNotFound, ValueError) as exc:
            raise SwitchRefused("scene", f"This scene cannot be used. {exc}") from exc
        return snap.state, revision

    @staticmethod
    def _check_calm(snap: StatusSnapshot) -> None:
        if snap.transitioning:
            raise SwitchRefused("busy", "A mode change is in progress. Wait a moment.")
        if snap.worker_stale:
            raise SwitchRefused("unavailable", "The control worker is unresponsive.")
        if snap.state in REFUSED:
            raise SwitchRefused("locked", REFUSED[snap.state])

    # ------------------------------------------------------------------ its own thread

    def _run(
        self,
        to: Target,
        leave: Leave | None,
        state: State,
        scene: str | None,
        revision: str | None,
        draft: scenefile.SceneFile | None = None,
        undo: str | None = None,
        restore: _Restore | None = None,
    ) -> None:
        without_leader = undo is not None
        try:
            selection = (
                SceneStore().selecting(scene, revision)
                if scene is not None and revision is not None
                else contextlib.nullcontext()
            )
            with selection:
                if state is State.TELEOP:
                    self._step("stopping")
                    self._go_on()
                    try:
                        self._runtime.stop_worker_motion("switch-stop").result(SETTLE_S)
                    except (TimeoutError, concurrent.futures.TimeoutError):
                        raise _Ended("The arm did not answer in time.") from None
                    self._wait(State.IDLE, {State.TELEOP}, SETTLE_S)
                if state is not State.DISCONNECTED:
                    if leave == "rest":
                        self._step("parking")
                        self._send(CommandType.PARK, SETTLE_S)
                        safety = self._runtime.safety
                        longest = (safety.rest_max_s if safety else 60.0) + 2 * SETTLE_S
                        self._wait(State.DISCONNECTED, {State.PARKING}, longest)
                        self._step("releasing")
                    else:
                        self._step("releasing")
                        opts = {"undo_release": True} if undo is not None else {}
                        reply = self._send(CommandType.DISCONNECT, 4 * SETTLE_S, **opts)
                        if isinstance(reply, ReleasedForUndo):
                            without_leader = not reply.leader_connected
                        self._wait(State.DISCONNECTED, set(), SETTLE_S)
                else:
                    self._step("releasing")
                if scene is None and self._assistant is not None:
                    pass  # connect the selected simulation
                elif scene is None:
                    self._change(to)
                else:
                    self._step("starting")
                    params = {"scene": scene}
                    if draft is not None:
                        params["draft"] = draft
                    if undo is not None:
                        params["undo"] = undo
                    self._send(CommandType.SIM_SCENE, SETTLE_S, **params)
                if to == "sim":
                    self._step("connecting")
                    try:
                        opts = {"without_leader": True} if without_leader else {}
                        self._send(CommandType.CONNECT, CONNECT_S, **opts)
                        self._wait(State.IDLE, set(), SETTLE_S)
                    except _Ended as exc:
                        if self._assistant is not None and self._chosen and restore is not None:
                            self._rollback(restore, str(exc))
                        raise
                self._step("done")
        except (_Ended, SceneConflict, SceneNotFound, scenefile.SceneError) as exc:
            log.info("switch to %s ended: %s", to, exc)
            self._step("failed", str(exc))
        except Exception as exc:
            log.exception("switch to %s failed", to)
            self._step("failed", str(exc) or type(exc).__name__)

    def _assistant_may_go_on(self) -> bool:
        if self._assistant is None:
            return True
        snap = self._runtime.snapshot()
        return (
            snap.stops == self._assistant["stops"]
            and self._runtime.person_stops == self._assistant["person_stops"]
            and bool(snap.clients)
            and snap.assistant.allowed
            and snap.assistant.grant == self._assistant["grant"]
        )

    def _rollback(self, restore: _Restore, cause: str) -> None:
        """Restore the previous scene and connection once after an assistant switch failed to
        connect. Stops immediately on Stop, E-STOP, closed tab, or withdrawn permission."""
        if self._given_up.is_set() or not self._assistant_may_go_on():
            return
        try:
            self._go_on()
            if self._runtime.snapshot().state is not State.DISCONNECTED:
                self._step("releasing")
                self._send(CommandType.DISCONNECT, 4 * SETTLE_S, restore=True)
                self._wait(State.DISCONNECTED, set(), SETTLE_S)
            self._step("starting")
            reply = self._send(
                CommandType.SIM_SCENE,
                SETTLE_S,
                scene=restore.scene,
                restore=True,
                restore_file=restore.file,
                restore_trying=restore.trying,
                restore_saved=restore.saved,
                restore_previous=restore.previous,
                restore_undo=restore.undo,
            )
            if isinstance(reply, RestoredScene) and reply.warning:
                cause = f"{cause} {reply.warning}"
            if restore.connected:
                self._step("connecting")
                self._send(CommandType.CONNECT, CONNECT_S)
                self._wait(State.IDLE, set(), SETTLE_S)
        except _Ended as rb:
            if self._given_up.is_set() or not self._assistant_may_go_on():
                where = (
                    "The arm is disconnected."
                    if self._runtime.snapshot().state is State.DISCONNECTED
                    else ""
                )
                raise _Ended(f"{cause} {rb} {where}".strip()) from None
            raise _Ended(
                f"{cause} Could not restore the previous table ({restore.scene}): {rb}"
            ) from None
        raise _Ended(f"{cause} The previous table ({restore.scene}) is back.")

    def _step(self, step: str, message: str | None = None) -> None:
        status = self._status
        assert status is not None
        self._status = status.model_copy(update={"step": step, "message": message})

    def _go_on(self) -> None:
        if self._given_up.is_set():
            raise _Ended(f"{self._why} {self._reached()}")
        if self._assistant is not None:
            snap = self._runtime.snapshot()
            if (
                snap.stops != self._assistant["stops"]
                or self._runtime.person_stops != self._assistant["person_stops"]
                or not snap.clients
                or not snap.assistant.allowed
                or snap.assistant.grant != self._assistant["grant"]
            ):
                raise _Ended(assisted.STOPPED)

    def _reached(self) -> str:
        """Where a switch that was given up has left the arm: it may have changed already."""
        if self._status.scene is not None:
            if not self._chosen:
                return "The scene was not changed."
            if self._runtime.snapshot().state is State.DISCONNECTED:
                return "The scene is chosen, but the simulation is not connected."
            return "The scene is chosen."
        if self._runtime.sim != (self._status.to == "sim"):
            return "The arm was not switched."
        if self._runtime.snapshot().state is State.DISCONNECTED:
            return "The simulation is selected, but not connected."
        return "The simulation is selected."

    def _send(self, kind: CommandType, timeout: float, **args) -> Ack | None:
        with self._lock:  # after `cancel` nothing is sent any more
            self._go_on()
            future = self._sent = self._runtime.submit_for_switch(
                Command(type=kind, args={**args, **(self._assistant or {})})
            )
        try:
            reply = future.result(timeout)
        except concurrent.futures.CancelledError:
            reply = None
        except (TimeoutError, concurrent.futures.TimeoutError):
            future.cancel()
            raise _Ended("The arm did not answer in time.") from None
        if kind is CommandType.SIM_SCENE and isinstance(reply, Ack):
            self._chosen = True
        self._go_on()
        if isinstance(reply, ErrorMsg):
            if self._assistant is not None or kind is CommandType.SIM_SCENE:
                raise _Ended(reply.message)
            raise _Ended(self._runtime.snapshot().message or reply.message)
        return reply

    def _wait(self, wanted: State, during: set[State], timeout: float) -> None:
        end = time.monotonic() + timeout
        while True:
            self._go_on()
            snap = self._runtime.snapshot()
            if snap.worker_stale:
                raise _Ended(snap.message or "The control worker is unresponsive.")
            if snap.state is wanted:
                return
            if snap.state not in during:
                raise _Ended(snap.message or "The arm did not do what the switch needs.")
            if time.monotonic() > end:
                self._runtime.stop_worker_motion("switch-timeout")
                raise _Ended("The arm did not get there in time.")
            self._given_up.wait(POLL_S)

    def _change(self, to: Target) -> None:
        self._go_on()
        self._step("starting")
        end = time.monotonic() + SETTLE_S
        while True:
            self._go_on()
            try:
                self._runtime.set_sim(to == "sim")
                return
            except OperationRunning as exc:  # for example the panel reads its list of datasets
                if time.monotonic() > end:
                    raise _Ended(str(exc)) from exc
            except RuntimeConflict as exc:
                raise _Ended(str(exc)) from exc
            self._given_up.wait(POLL_S)

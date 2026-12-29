"""Run a trained model next to the control loop: its process, and its plans as goals.

The model lives in a process of its own (armlab/policy_server.py). Nothing here ever waits for
it: the control loop hands over an observation, goes on, and picks the plan up when it is there.
"""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from armlab import oscompat, policy_server
from armlab.hw.base import JOINTS, Positions
from armlab.motion import limit_step, smoothstep

log = logging.getLogger(__name__)

BLEND_S = 0.2  # a new plan takes over from the old one within this
LOOK_BEFORE_END_S = 0.5  # the next plan is asked for while this much of the old one is left
GRACE_S = 0.5  # how long the last goal is held for a plan that is late
FIRST_PLAN_S = 3.0
STUCK_S = 10.0  # a model that has not answered for this long will not
CLOSE_S = 2.0
POLICY_SECONDS = (1.0, 300.0)  # how long one run of a model may take
POLICY_LOOK_S = (0.3, 10.0)  # how often it may look at the camera again


@dataclass(frozen=True)
class Plan:
    """What the model wants to do from ``at`` on (``time.perf_counter()`` of its observation):
    one row of joint goals per recorded frame, in the order of ``JOINTS``."""

    at: float
    actions: np.ndarray


class ChunkPlayer:
    """Plays plans by the clock: the frames that passed while the model was thinking are skipped,
    and values between two frames are interpolated, because control runs faster than the data."""

    def __init__(self, fps: float, blend_s: float = BLEND_S) -> None:
        self.fps, self.blend_s = fps, blend_s
        self._plan: Plan | None = None
        self._offset = 0.0  # what the old plan was ahead by when the new one came
        self._changed_at = 0.0

    def _at(self, plan: Plan, now: float) -> np.ndarray:
        last = len(plan.actions) - 1
        x = min(last, max(0.0, (now - plan.at) * self.fps))
        i = min(last - 1, int(x))
        return plan.actions[i] + (x - i) * (plan.actions[i + 1] - plan.actions[i])

    def add(self, plan: Plan, now: float) -> None:
        if self._plan is not None and plan.at <= self._plan.at:
            return
        before = self.goal(now)
        self._plan, self._changed_at = plan, now
        self._offset = 0.0 if before is None else before - self._at(plan, now)

    def goal(self, now: float) -> np.ndarray | None:
        if self._plan is None:
            return None
        rest = 1 - smoothstep((now - self._changed_at) / self.blend_s)
        return self._at(self._plan, now) + rest * self._offset

    def left(self, now: float) -> float:
        """Seconds until the plan ends (negative: it has ended). No plan: none is left."""
        if self._plan is None:
            return -float("inf")
        return (len(self._plan.actions) - 1) / self.fps - (now - self._plan.at)


def model_command(folder: str | Path) -> list[str]:
    return [*oscompat.module_command("armlab.policy_server"), "--model", str(folder)]


def fake_command(fault: str | None = None) -> list[str]:
    command = [*oscompat.module_command("armlab.policy_server"), "--fake"]
    return command + (["--fault", fault] if fault else [])


@dataclass(frozen=True)
class PolicyStatus:
    state: Literal["loading", "ready", "failed", "closed"]
    message: str | None = None
    device: str | None = None
    cameras: dict[str, tuple[int, int]] = field(default_factory=dict)
    answer_ms: float | None = None  # how long the last answer took


class PolicyClient:
    """The model process, seen from the control loop: no method but ``close`` waits for it."""

    def __init__(self, command: list[str], *, stuck_s: float = STUCK_S) -> None:
        self._stuck_s = stuck_s
        self._lock = threading.Lock()
        self._status = PolicyStatus("loading")
        self._asked: tuple[int, float, float] | None = None  # id, observation time, when asked
        self._wanted = 0  # answers to questions before this id are thrown away
        self._next_id = 0
        self._question: tuple[int, dict[str, Any]] | None = None
        self._has_question = threading.Condition(self._lock)
        self._plan: Plan | None = None
        root = str(Path(__file__).resolve().parent.parent)
        path = os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH")) if p)
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # The files are here already, and a model must not ask the Hub while the arm waits.
            env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONPATH": path},
        )
        self._threads = [
            threading.Thread(target=run, name=f"armlab-policy-{name}", daemon=True)
            for name, run in (("in", self._write), ("out", self._read), ("log", self._log))
        ]
        for thread in self._threads:
            thread.start()

    # ------------------------------------------------------------------ control loop

    def ask(self, observation: dict[str, Any], at: float) -> bool:
        """Hand over one observation; False while the last one is unanswered."""
        with self._lock:
            if self._status.state != "ready" or self._asked is not None:
                return False
            self._next_id += 1
            self._asked = (self._next_id, at, time.perf_counter())
            self._question = (self._next_id, observation)
            self._has_question.notify_all()
            return True

    def take(self) -> Plan | None:
        with self._lock:
            plan, self._plan = self._plan, None
            return plan

    @property
    def waiting(self) -> bool:
        with self._lock:
            return self._asked is not None

    def forget(self) -> None:
        """Whatever was asked so far belongs to a run that is over."""
        with self._lock:
            self._wanted = self._next_id + 1
            self._plan = None

    def status(self, now: float) -> PolicyStatus:
        with self._lock:
            stuck = self._asked is not None and now - self._asked[2] > self._stuck_s
        if stuck:
            self._fail(f"the model did not answer for {self._stuck_s:g} seconds")
            self.process.kill()
        with self._lock:
            return self._status

    def close(self) -> None:
        with self._lock:
            self._status = PolicyStatus("closed")
            self._has_question.notify_all()
        try:
            self.process.wait(CLOSE_S)
        except subprocess.TimeoutExpired:  # still loading, or stuck
            self.process.kill()
            self.process.wait()
        for thread in self._threads:
            thread.join(CLOSE_S)

    # ------------------------------------------------------------------ its threads

    def _fail(self, message: str) -> None:
        with self._lock:
            if self._status.state in ("failed", "closed"):
                return
            self._status = PolicyStatus("failed", message)
            self._plan = None
            self._has_question.notify_all()
        log.warning("model process: %s", message)

    def _write(self) -> None:
        stream = self.process.stdin
        assert stream is not None
        try:
            while True:
                with self._lock:
                    while self._question is None and self._status.state in ("loading", "ready"):
                        self._has_question.wait()
                    if self._question is None:
                        return
                    (number, obs), self._question = self._question, None
                state = np.array([obs[f"{j}.pos"] for j in JOINTS], dtype=np.float32)
                known = self._status.cameras  # the arm may have more; a practice model names none
                images = {
                    k: v
                    for k, v in obs.items()
                    if not k.endswith(".pos") and (not known or k in known)
                }
                shapes = {k: list(v.shape) for k, v in images.items()}
                message = {"id": number, "joints": len(JOINTS), "images": shapes}
                policy_server.send(stream, message, state, *images.values())
        except OSError:
            pass  # it is gone: the reader says so
        except Exception as exc:  # noqa: BLE001
            log.exception("asking the model failed")
            self._fail(f"the model could not be asked: {exc}")
        finally:
            with contextlib.suppress(OSError):
                stream.close()  # this is what ends the process

    def _read(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        try:
            with stream:
                while True:
                    self._received(*policy_server.receive(stream))
        except EOFError:
            code = self.process.wait()
            self._fail(f"the model process ended (code {code})")
        except Exception as exc:  # noqa: BLE001
            self._fail(str(exc))
            self.process.kill()

    def _received(self, message: dict[str, Any], data: bytes) -> None:
        if message["type"] == "failed":
            self._fail(message["message"])
            return
        if message["type"] == "ready":
            cameras = {k: (v[0], v[1]) for k, v in message["cameras"].items()}
            with self._lock:
                if self._status.state == "loading":
                    self._status = PolicyStatus("ready", None, message["device"], cameras)
            return
        actions = np.frombuffer(data, dtype=np.float32).reshape(message["shape"]).astype(float)
        if actions.ndim != 2 or len(actions) < 2 or actions.shape[1] != len(JOINTS):
            raise ValueError(f"the model answered with a plan of the shape {actions.shape}")
        if not np.isfinite(actions).all():
            raise ValueError("the model answered with a value that is not a number")
        with self._lock:
            if self._asked is None or self._asked[0] != message["id"]:
                return
            number, at, asked = self._asked
            self._asked = None
            if self._status.state != "ready":
                return
            took = round((time.perf_counter() - asked) * 1000, 1)
            old = self._status
            self._status = PolicyStatus("ready", None, old.device, old.cameras, took)
            if number >= self._wanted:
                self._plan = Plan(at, actions)

    def _log(self) -> None:
        stream = self.process.stderr
        assert stream is not None
        with stream:
            for raw in stream:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    log.info("model: %s", line)


@dataclass(frozen=True)
class RunnableModel:
    """A loaded model with what its recordings say about how to run it."""

    id: str  # of its training
    name: str
    fps: float
    start: Positions  # where the arm was when an episode began
    calibration: str | None  # sha256 of the follower's, when the data was recorded
    client: PolicyClient


class PolicyRun:
    """One attempt: asks for plans, plays them, and knows when it is over (``ended``)."""

    def __init__(
        self,
        model: RunnableModel,
        *,
        seconds: float,
        look_every_s: float,
        max_speed: float,
        position: Positions,
        now: float,
        trial: str | None = None,
        scene_seed: int | None = None,
        scene_trying: bool = False,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.trial = trial  # for which try of an evaluation round
        self.scene_seed = scene_seed  # where the simulated objects were
        self.scene_trying = scene_trying  # started on a temporary table
        self.model = model
        self.seconds, self.look_every_s, self.max_speed = seconds, look_every_s, max_speed
        self.began: float | None = None  # when the first plan came
        self.ended: Literal["time", "problem"] | None = None
        self.problem: str | None = None
        self._clock = clock
        self._t0 = self._last = now
        self._sent = dict(position)
        self._asked_at = -float("inf")
        self._no_picture: str | None = None
        self._player = ChunkPlayer(model.fps)

    @property
    def phase(self) -> str:
        return "thinking" if self.began is None else "running"

    def elapsed(self, now: float) -> float:
        return 0.0 if self.began is None else now - self.began

    def fail(self, why: str) -> None:
        self.ended, self.problem = "problem", why

    def step(self, now: float, observe: Callable[[], dict[str, Any]]) -> Positions | None:
        """The next goal; None before the first plan, and when the attempt is over."""
        if self.ended is not None:
            return None
        client = self.model.client
        status = client.status(now)
        if status.state != "ready":
            self.fail(f"The model stopped: {status.message or status.state}.")
            return None
        if (plan := client.take()) is not None:
            if self.began is None:
                # The arm stood still while the model was thinking: play it from the beginning.
                self.began, plan = now, Plan(now, plan.actions)
            self._player.add(plan, now)
        if self.elapsed(now) >= self.seconds:
            self.ended = "time"
            return None
        left = self._player.left(now)
        due = now - self._asked_at >= self.look_every_s or left < LOOK_BEFORE_END_S
        if due and not client.waiting:
            self._look(observe)
        late = left < -GRACE_S if self.began is not None else now - self._t0 > FIRST_PLAN_S
        if late:
            self.fail(self._no_picture or "The model did not answer in time.")
            return None
        dt = min(max(now - self._last, 0.0), 0.1)
        self._last = now
        goal = self._player.goal(now)
        if goal is None:
            return None
        wanted = dict(zip(JOINTS, map(float, goal), strict=True))
        return limit_step(self._sent, wanted, self.max_speed * dt)

    def _look(self, observe: Callable[[], dict[str, Any]]) -> None:
        at = self._clock()
        try:
            observation = observe()
        except TimeoutError as exc:  # the plan at hand goes on; the next tick tries again
            self._no_picture = f"The camera sent no fresh picture: {exc}."
            return
        self._no_picture = None
        if self.model.client.ask(observation, at):
            self._asked_at = at

    def sent(self, goal: Positions) -> None:
        self._sent = dict(goal)

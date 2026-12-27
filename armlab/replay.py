"""Play a recorded episode: the goals that were sent to the arm while it was recorded, again.

``load`` reads the whole episode from the dataset, away from the control loop. After that nothing
here touches a file: the control loop asks a ``ReplayRun`` for the goal of each tick.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from armlab.hw.base import JOINTS, Positions
from armlab.motion import limit_step
from armlab.recording import dataset_source, read_sidecar, scene_name
from armlab.sim.scene import MAX_SEED
from armlab.transfer_files import MIXED, SOURCES

MAX_FPS = 120
SCENE_WAIT_S = 3.0  # longest wait for the simulated cube's place
CATCH_UP_S = 5.0  # longest time after the last frame, where the speed limit held the arm back


class ReplayUnsupported(RuntimeError):
    """This device does not replay episodes."""


@dataclass(frozen=True)
class Recorded:
    """One episode, ready to play: a row of joint goals per frame, in the order of ``JOINTS``."""

    dataset: str
    episode: int  # counted from 0, as in the files
    fps: float
    goals: np.ndarray
    source: str | None  # "sim", "real" or "mock"; None where nobody wrote it down
    seed: int | None  # where the simulated cube was
    scene_id: str | None
    gripper_turn: int | None
    dataset_id: str | None = None
    scene: str | None = None  # of a simulated episode, by name
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def start(self) -> Positions:
        return dict(zip(JOINTS, map(float, self.goals[0]), strict=True))

    @property
    def seconds(self) -> float:
        return (len(self.goals) - 1) / self.fps


@dataclass(frozen=True)
class Planned:
    """A movement that was worked out for how the simulated arm and its objects are now. It is
    played like an episode, but only while they are still like that."""

    goals: np.ndarray  # as in ``Recorded``; the first one is where the arm is
    objects: dict[str, list[float]]  # where each one was: x y z and w x y z
    scene_id: str
    resets: int  # of the objects, since connecting
    gripper_turn: int
    fps: float = 60.0

    @property
    def seconds(self) -> float:
        return (len(self.goals) - 1) / self.fps


def turned(one: list[float], other: list[float]) -> float:
    """Degrees between two rotations, each as w x y z of length 1."""
    same = abs(sum(a * b for a, b in zip(one, other, strict=True)))
    return math.degrees(2 * math.acos(min(1.0, same)))


def load(path: Path, episode: int) -> Recorded:
    """Read an episode. ValueError: it cannot be played, and why."""
    try:
        info = json.loads((path / "meta/info.json").read_text(encoding="utf-8"))
        names = info["features"]["action"]["names"]
        fps = info["fps"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"The dataset could not be read: {exc}") from exc
    if names != [f"{joint}.pos" for joint in JOINTS]:
        raise ValueError("The episode was recorded with other joints than this arm has.")
    if isinstance(fps, bool) or not isinstance(fps, int | float) or not 1 <= fps <= MAX_FPS:
        raise ValueError("The dataset has no usable frame rate.")
    side = read_sidecar(path)
    row = _row(side, episode)
    source, scene = origin(side, row)
    scene_id, turn = scene.get("scene_id"), scene.get("gripper_turn")
    return Recorded(
        dataset=path.name,
        episode=episode,
        fps=float(fps),
        goals=_goals(path, episode),
        source=source,
        seed=_seed(row),
        scene_id=scene_id if isinstance(scene_id, str) else None,
        gripper_turn=turn if type(turn) is int else None,
        scene=scene_name(scene) if source == "sim" else None,
    )


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _row(side: dict, episode: int) -> dict:
    rows = map(_dict, _list(side.get("episodes")))
    return next((row for row in rows if row.get("index") == episode), {})


def origin(side: dict, row: dict) -> tuple[Any, dict]:
    """The source of an episode and its scene. In a merged dataset every episode has its own."""
    source = dataset_source(side)
    if source != MIXED and "merged" not in side:
        return source, _dict(side.get("sim"))
    digest = _dict(row.get("from")).get("digest")
    parts = map(_dict, _list(_dict(side.get("merged")).get("sources")))
    part = next((p for p in parts if digest is not None and p.get("digest") == digest), {})
    source = row.get("source")
    return source if source in SOURCES else None, _dict(part.get("sim"))


def _seed(row: dict) -> int | None:
    seed = _dict(row.get("sim")).get("seed")
    return seed if type(seed) is int and 0 <= seed <= MAX_SEED else None


def _goals(path: Path, episode: int) -> np.ndarray:
    import pyarrow.parquet as pq

    rows: list[tuple[int, list[float]]] = []
    try:
        for file in sorted(path.glob("data/*/*.parquet")):
            table = pq.read_table(
                file,
                columns=["frame_index", "action"],
                filters=[("episode_index", "=", episode)],
            )
            rows += zip(*(table.column(i).to_pylist() for i in range(2)), strict=True)
    except Exception as exc:  # noqa: BLE001 - pyarrow raises several types for a broken file
        raise ValueError(f"The dataset could not be read: {exc}") from exc
    rows.sort(key=lambda row: row[0])
    if not rows:
        raise ValueError(f"The dataset has no episode {episode + 1}.")
    if [frame for frame, _ in rows] != list(range(len(rows))):
        raise ValueError("Some frames of this episode are missing.")
    if len(rows) < 2:
        raise ValueError("The episode is too short to play.")
    try:
        goals = np.array([goal for _, goal in rows], dtype=float)
    except (TypeError, ValueError):
        goals = np.empty(0)
    if goals.shape != (len(rows), len(JOINTS)):
        raise ValueError("The episode was recorded with other joints than this arm has.")
    if not np.isfinite(goals).all():
        raise ValueError("The episode contains NaN or infinity.")
    return goals


class ReplayRun:
    """One time through an episode, by the clock; it knows when it is over (``ended``)."""

    def __init__(
        self,
        recorded: Recorded | Planned,
        *,
        max_speed: float,
        position: Positions,
        now: float,
        ready: Callable[[], bool] | None = None,
        thing: str = "cube",
    ) -> None:
        self.recorded, self.max_speed = recorded, max_speed
        self.began: float | None = None
        self.ended: Literal["time", "problem"] | None = None
        self.problem: str | None = None
        self._ready = ready  # the cube is in its place
        self._thing = thing  # what it is called in this scene
        self._t0 = self._last = now
        self._sent = dict(position)
        self._moving = True  # the last goal sent was another one than before

    @property
    def phase(self) -> str:
        return "placing" if self.began is None else "playing"

    def elapsed(self, now: float) -> float:
        return 0.0 if self.began is None else min(now - self.began, self.recorded.seconds)

    def fail(self, why: str) -> None:
        self.ended, self.problem = "problem", why

    def step(self, now: float) -> Positions | None:
        """The next goal; None while the cube is being placed, and when the replay is over."""
        if self.ended is not None:
            return None
        dt = min(max(now - self._last, 0.0), 0.1)
        self._last = now
        if self.began is None:
            if self._ready is not None and not self._ready():
                if now - self._t0 > SCENE_WAIT_S:
                    self.fail(f"The {self._thing} could not be put in its place.")
                return None
            self.began = now
        over = now - self.began - self.recorded.seconds
        wanted = self._at(now - self.began)
        if over > 0 and (not self._moving or over > CATCH_UP_S):
            self.ended = "time"
            return None
        return limit_step(self._sent, wanted, self.max_speed * dt)

    def _at(self, seconds: float) -> Positions:
        goals = self.recorded.goals
        x = min(len(goals) - 1.0, max(0.0, seconds * self.recorded.fps))
        i = min(len(goals) - 2, int(x))
        goal = goals[i] + (x - i) * (goals[i + 1] - goals[i])
        return dict(zip(JOINTS, map(float, goal), strict=True))

    def sent(self, goal: Positions) -> None:
        self._moving = any(abs(goal[j] - self._sent.get(j, goal[j])) > 1e-3 for j in goal)
        self._sent = dict(goal)

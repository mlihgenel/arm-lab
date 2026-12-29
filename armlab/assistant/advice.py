"""What a person should know before they say yes: said on the card, and told to the assistant. It
is worked out here and not left to a model, and it stops nothing."""

from __future__ import annotations

import logging
from typing import Any

from armlab import evaluation, modelload
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.sim import gripperview

log = logging.getLogger(__name__)

# With fewer episodes than this nothing was measured that worked. Not a rule: a task can be easier.
FEW_EPISODES = 200
MEASURED = (
    "In arm-lab's own tests in simulation a model of 200 episodes and 40,000 steps put a cube in a "
    "tray in 43 of 50 places, and one of 50 episodes and 20,000 steps a plate in a bin in 4 of 50."
)
WORKS = 0.8  # of the places: a model that did this shows that so many episodes can be enough
MOST_MODELS = 3


def _rows(runtime: AgentRuntime) -> list[dict[str, Any]]:
    try:
        return runtime.datasets()
    except (RuntimeConflict, OSError, RuntimeError):
        return []


def episodes_of(run: dict[str, Any], rows: list[dict[str, Any]]) -> int | None:
    """How many simulated episodes a model learned from; None: nobody knows, or not only these."""
    if run["spec"].get("parent") is not None:
        return None
    try:
        found = modelload.recordings(run, rows)
    except (OSError, ValueError):
        return None
    count = None if found is None else found[0].get("episodes")
    return count if type(count) is int else None


def tested(runtime: AgentRuntime) -> list[dict[str, Any]]:
    """The models of simulated episodes that a whole test in simulation tried, newest first: from
    how many episodes and steps, and in how many places each worked."""
    runs, rows, found = modelload.trained(), _rows(runtime), {}
    for round_ in evaluation.rounds()[0]:
        if round_.by != "exam" or round_.target != "sim":
            continue
        report = evaluation.report(round_)
        if report["left"]:
            continue
        for row in report["models"]:
            run = runs.get(row["model"])
            before = found.get(row["model"])
            if run is None or (before is not None and before["places"] >= row["total"]):
                continue
            count = episodes_of(run, rows)
            if count is not None:
                found[row["model"]] = {
                    "dataset": run["dataset"],
                    "episodes": count,
                    "steps": run["spec"]["steps"],
                    "worked": row["worked"],
                    "places": row["total"],
                }
    return list(found.values())


def few_episodes(runtime: AgentRuntime, episodes: int, *, most: bool = False) -> str | None:
    """Whether a new model of so many simulated episodes may well fail, with what was measured.
    ``most``: a plan may make that many. None: there is nothing to say against it."""
    if episodes >= FEW_EPISODES:
        return None
    try:
        models = tested(runtime)
    except (OSError, ValueError, KeyError) as exc:
        log.warning("the tests of earlier models could not be read: %s", exc)
        models = []
    if any(m["episodes"] <= episodes and m["worked"] >= WORKS * m["places"] for m in models):
        return None
    count = f"{episodes} episode{'' if episodes == 1 else 's'}"
    said = [
        f"This plan makes at most {count}. That may be too few for a model that works."
        if most
        else f"It learns from {count}. That may be too few for a model that works.",
        MEASURED,
    ]
    if models:
        here = "; ".join(
            f'"{m["dataset"]}" ({m["episodes"]} episodes, {m["steps"]:,} steps) '
            f"{m['worked']} of {m['places']}"
            for m in models[:MOST_MODELS]
        )
        said.append(f"In this lab: {here}.")
    return " ".join([*said, "Another task can need fewer or more."])


def of_scene(check: dict[str, Any] | None, turn: int) -> list[str]:
    """What a kept check says of the gripper camera, as a warning."""
    found = gripperview.problem(check, turn)
    return [] if found is None else [found["message"]]

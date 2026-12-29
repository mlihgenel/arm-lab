"""Where in its start area the gripper camera sees the object as an episode begins.

The simulated arm records with this camera alone, and keeps no episode whose first picture is
without the object: a model never learns the places from which it is not seen, while its tests ask
for them too. ``scenecheck`` looks, for each way the gripper can be turned; here is what follows.
Free of MuJoCo: the agent and the web server read it too."""

from __future__ import annotations

import math
from itertools import combinations, pairwise
from typing import Any

ENOUGH = 0.95  # seen from this share of the places: not worth a word
LEAST = 0.25  # a smaller part of the start area is no advice

Span = tuple[float, float]


def seen_part(points: list[tuple[float, float, bool]]) -> tuple[Span, Span] | None:
    """The x and y of the rectangle with the most places, all of them seen; None: there is hardly
    any. ``points``: x, y and whether the object was seen there."""
    good = [(x, y) for x, y, seen in points if seen]
    bad = [(x, y) for x, y, seen in points if not seen]
    least = max(1, LEAST * len(points))
    best: list[tuple[float, float]] = []
    # Its sides stand where hidden places are, or at the edge of the area.
    for left, right in combinations(sorted({-math.inf, math.inf, *(x for x, _ in bad)}), 2):
        between = [at for at in good if left < at[0] < right]
        if len(between) <= max(len(best), least - 1):
            continue
        hidden = sorted(y for x, y in bad if left < x < right)
        for low, high in pairwise([-math.inf, *hidden, math.inf]):
            found = [at for at in between if low < at[1] < high]
            if len(found) > len(best):
                best = found
    if len(best) < least:
        return None
    xs, ys = zip(*best, strict=True)
    return (min(xs), max(xs)), (min(ys), max(ys))


def _number(value: Any, low: float, high: float) -> bool:
    """It may be out of a file: NaN and numbers of a thousand digits are possible there."""
    return type(value) in (int, float) and low <= value <= high


def _row(view: Any, turn: int) -> dict[str, Any] | None:
    """What was seen with the gripper turned like this; None: not known. It may be out of a file."""
    turns = view.get("turns") if isinstance(view, dict) else None
    for row in turns if isinstance(turns, list) else []:
        if isinstance(row, dict) and row.get("turn") == turn:
            share = row.get("share")
            if _number(share, 0, 1):
                return {"share": share, "x": _span(row.get("x")), "y": _span(row.get("y"))}
    return None


def _span(value: Any) -> list[float] | None:
    if isinstance(value, list | tuple) and len(value) == 2:
        if all(_number(at, -10, 10) for at in value) and value[0] <= value[1]:
            return [*value]
    return None


def told(check: dict[str, Any] | None, turn: int) -> dict[str, Any] | None:
    """For an app: from which share of the start area it is seen, and where nearly always."""
    row = _row((check or {}).get("view"), turn)
    if row is None:
        return None
    return {
        "gripper_turn": turn,
        "seen_share": row["share"],
        "seen_from_x_m": row["x"],
        "seen_from_y_m": row["y"],
    }


def problem(check: dict[str, Any] | None, turn: int) -> dict[str, Any] | None:
    """What a person should know about a checked scene while the gripper is turned like this."""
    view = (check or {}).get("view")
    row = _row(view, turn)
    if row is None or row["share"] >= ENOUGH:
        return None
    camera = f"The gripper camera, turned {turn}°," if turn else "The gripper camera"
    if row["share"] <= 0:
        said = (
            f"{camera} does not see it from anywhere in its start area when an episode begins. The "
            "simulated arm can hardly make episodes here. Move the start area."
        )
    else:
        hidden = max(1, round(100 * (1 - row["share"])))
        said = (
            f"{camera} does not see it from {hidden} % of its start area when an episode begins. "
            "The simulated arm keeps no episodes from there, so a model does not learn those "
            "places."
        )
        if row["x"] and row["y"]:
            x, y = (f"{100 * low:.4g} to {100 * high:.4g}" for low, high in (row["x"], row["y"]))
            said += f" It is nearly always seen from x {x} cm, y {y} cm: make the start area "
            said += "that small."
        else:
            said += " Move the start area or make it smaller."
    thing = view.get("object")
    thing = thing if isinstance(thing, str) else None
    return {"code": "unseen", "object": thing, "message": said, "blocking": False}


def shown(check: dict[str, Any], turn: int) -> dict[str, Any]:
    """The check as somebody reads it while the gripper is turned like this."""
    found = problem(check, turn)
    kept = {name: value for name, value in check.items() if name != "view"}
    return {**kept, "problems": [*check["problems"], *([found] if found else [])]}

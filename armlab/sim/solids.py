"""The solids that the objects of a scene are made of, and the room that they take.

Only simple solids: the physics touches convex ones, so what is drawn is also what is touched.
MuJoCo is not needed here. The panel works out the same for a scene that is edited
(web/src/pages/scenes/solids.ts).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

Vector = tuple[float, float, float]
Turn = tuple[float, float, float, float]  # w, x, y, z

UPRIGHT: Turn = (1.0, 0.0, 0.0, 0.0)
RING_SIDES = 12  # a ring is this many boxes
CONE_SIDES = 24

_ROUND_BASE = [2 * math.pi * n / CONE_SIDES for n in range(CONE_SIDES)]
# Corners in a box of side 1 around the origin, and triangles that look outwards.
HULLS: dict[str, tuple[tuple[Vector, ...], tuple[tuple[int, int, int], ...]]] = {
    "cone": (
        (*((math.cos(a) / 2, math.sin(a) / 2, -0.5) for a in _ROUND_BASE), (0.0, 0.0, 0.5)),
        (
            *((0, n + 1, n) for n in range(1, CONE_SIDES - 1)),
            *((n, (n + 1) % CONE_SIDES, CONE_SIDES) for n in range(CONE_SIDES)),
        ),
    ),
    # A ramp: as high as its size at -x, and down to nothing at +x.
    "wedge": (
        (
            (-0.5, -0.5, -0.5),
            (0.5, -0.5, -0.5),
            (-0.5, -0.5, 0.5),
            (-0.5, 0.5, -0.5),
            (0.5, 0.5, -0.5),
            (-0.5, 0.5, 0.5),
        ),
        ((0, 1, 2), (3, 5, 4), (0, 3, 4), (0, 4, 1), (0, 2, 5), (0, 5, 3), (1, 4, 5), (1, 5, 2)),
    ),
    # A flat plate with three corners: one side at -x, and the tip at +x.
    "triangle": (
        (
            (-0.5, -0.5, -0.5),
            (0.5, 0.0, -0.5),
            (-0.5, 0.5, -0.5),
            (-0.5, -0.5, 0.5),
            (0.5, 0.0, 0.5),
            (-0.5, 0.5, 0.5),
        ),
        ((0, 2, 1), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)),
    ),
}
SHAPES = ("box", "cylinder", "sphere", *HULLS, "ring")
ROUND = {"cylinder": 2, "cone": 2, "ring": 2, "sphere": 3}  # so many first lengths are the same


@dataclass(frozen=True)
class Solid:
    """One convex piece: ``size`` is its whole length along its own x, y and z."""

    kind: str  # box, cylinder, sphere or a name of HULLS
    size: Vector
    pos: Vector = (0.0, 0.0, 0.0)
    quat: Turn = UPRIGHT


def _times(a: Turn, b: Turn) -> Turn:
    (aw, ax, ay, az), (bw, bx, by, bz) = a, b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def quat_of(degrees: Sequence[float]) -> Turn:
    """Turned about x, then about y, then about z. The axes do not turn along."""
    x, y, z = (math.radians(angle) / 2 for angle in degrees)
    about_x = (math.cos(x), math.sin(x), 0.0, 0.0)
    about_y = (math.cos(y), 0.0, math.sin(y), 0.0)
    about_z = (math.cos(z), 0.0, 0.0, math.sin(z))
    return _times(about_z, _times(about_y, about_x))


def rows(quat: Turn) -> tuple[Vector, Vector, Vector]:
    """The rows of the matrix of a turn."""
    w, x, y, z = quat
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
        (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
        (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)),
    )


def _apply(quat: Turn, point: Sequence[float]) -> Vector:
    x, y, z = (sum(a * b for a, b in zip(row, point, strict=True)) for row in rows(quat))
    return x, y, z


def _plus(a: Sequence[float], b: Sequence[float]) -> Vector:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def ring_wall(size: Vector, wall: float | None) -> float:
    return size[0] / 5 if wall is None else wall


def solids_of(shape: str, size: Vector, wall: float | None = None) -> list[Solid]:
    """What ``shape`` is made of, with its middle at the origin."""
    if shape != "ring":
        return [Solid(shape, size)]
    thick, half = ring_wall(size, wall), math.pi / RING_SIDES
    side = (thick, size[0] * math.sin(half), size[2])
    reach = size[0] / 2 * math.cos(half) - thick / 2
    return [
        Solid(
            "box",
            side,
            (reach * math.cos(2 * n * half), reach * math.sin(2 * n * half), 0.0),
            quat_of((0, 0, math.degrees(2 * n * half))),
        )
        for n in range(RING_SIDES)
    ]


def moved(solid: Solid, at: Sequence[float], turn: Sequence[float]) -> Solid:
    """Turned about the origin, and then moved."""
    quat = quat_of(turn)
    pos = _plus(_apply(quat, solid.pos), at)
    return replace(solid, pos=pos, quat=_times(quat, solid.quat))


def corners(solid: Solid) -> list[Vector]:
    """Its corners; those of a polygon around it for one that is round."""
    size, points = solid.size, []
    if solid.kind in HULLS:
        points = list(HULLS[solid.kind][0])
    elif solid.kind == "box":
        points = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    else:  # a ball is as wide as a standing can, and what is above it does not matter
        points = [(math.cos(a) / 2, math.sin(a) / 2, z) for a in _ROUND_BASE for z in (-0.5, 0.5)]
    own = ((x * size[0], y * size[1], z * size[2]) for x, y, z in points)
    return [_plus(_apply(solid.quat, point), solid.pos) for point in own]


def _half(solid: Solid) -> list[float]:
    """How far a round solid goes from its middle along x, y and z."""
    radius, height = solid.size[0] / 2, solid.size[2] / 2
    if solid.kind == "sphere":
        return [radius] * 3
    return [abs(z) * height + radius * math.hypot(x, y) for x, y, z in rows(solid.quat)]


def bounds(solids: Iterable[Solid]) -> tuple[Vector, Vector]:
    """The lowest and the highest x, y and z."""
    points: list[Vector] = []
    for solid in solids:
        if solid.kind in ("cylinder", "sphere"):
            half = _half(solid)
            points += [_plus(solid.pos, half), _plus(solid.pos, [-one for one in half])]
        else:
            points += corners(solid)
    xs, ys, zs = zip(*points, strict=True)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def volume(solid: Solid) -> float:
    x, y, z = solid.size
    part = {
        "box": 1.0,
        "cylinder": math.pi / 4,
        "sphere": math.pi / 6,
        "cone": math.pi / 12,
    }
    return part.get(solid.kind, 0.5) * x * y * z


def footprint(solid: Solid) -> list[tuple[float, float]]:
    """The outline of what lies under it, counterclockwise."""
    points = sorted({(round(x, 9), round(y, 9)) for x, y, _ in corners(solid)})

    def half(way: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for p in way:
            while len(out) > 1:
                (ax, ay), (bx, by) = out[-2:]
                if (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax) > 1e-12:
                    break
                out.pop()
            out.append(p)
        return out[:-1]

    return half(points) + half(reversed(points))

"""The solids that an object of a scene is put together from (``armlab.sim.solids``)."""

from __future__ import annotations

import itertools
import math

import pytest

from armlab.sim import solids


def spans(found):
    low, high = solids.bounds(found)
    return [b - a for a, b in zip(low, high, strict=True)]


@pytest.mark.parametrize("shape", solids.SHAPES)
def test_a_shape_fills_its_size(shape):
    size = (0.06, 0.06, 0.06)
    low, high = solids.bounds(solids.solids_of(shape, size))
    slack = 0.0022 if shape == "ring" else 1e-9  # its sides are straight
    assert high == pytest.approx([0.03] * 3, abs=slack)
    assert low == pytest.approx([-0.03] * 3, abs=slack)


def test_turns_go_about_x_then_y_then_z_of_the_object():
    (box,) = solids.solids_of("box", (0.10, 0.02, 0.04))
    assert spans([solids.moved(box, (0, 0, 0), (0, 0, 90))]) == pytest.approx([0.02, 0.10, 0.04])
    assert spans([solids.moved(box, (0, 0, 0), (0, 90, 0))]) == pytest.approx([0.04, 0.02, 0.10])
    # Its length goes from x to z about y, and about z it stays there.
    both = solids.moved(box, (0, 0, 0), (0, 90, 90))
    assert spans([both]) == pytest.approx([0.02, 0.04, 0.10])
    # The tip of a triangle points along x; turned by 90 degrees about z it points along y.
    (tip,) = solids.solids_of("triangle", (0.04, 0.04, 0.01))
    corners = solids.corners(solids.moved(tip, (0.1, 0, 0), (0, 0, 90)))
    assert max(corners, key=lambda at: at[1])[:2] == pytest.approx((0.1, 0.02))


def test_a_round_solid_that_leans_has_its_real_bounds():
    (can,) = solids.solids_of("cylinder", (0.04, 0.04, 0.10))
    lying = spans([solids.moved(can, (0, 0, 0), (90, 0, 0))])
    assert lying == pytest.approx([0.04, 0.10, 0.04])
    leaning = spans([solids.moved(can, (0, 0, 0), (0, 45, 0))])
    assert leaning == pytest.approx([(0.10 + 0.04) / math.sqrt(2), 0.04, 0.14 / math.sqrt(2)])


@pytest.mark.parametrize(
    "shape, part",
    [
        ("box", 1),
        ("cylinder", math.pi / 4),
        ("sphere", math.pi / 6),
        ("cone", math.pi / 12),
        ("wedge", 0.5),
        ("triangle", 0.5),
    ],
)
def test_the_volume_of_a_shape(shape, part):
    (solid,) = solids.solids_of(shape, (0.04, 0.04, 0.04))
    assert solids.volume(solid) == pytest.approx(part * 0.04**3, rel=0.02)


def test_a_ring_is_open_in_the_middle():
    ring = solids.solids_of("ring", (0.05, 0.05, 0.01), wall=0.008)
    assert len(ring) == solids.RING_SIDES == 12
    nearest = min(math.hypot(x, y) for one in ring for x, y, _ in solids.corners(one))
    assert nearest >= 0.025 * math.cos(math.pi / 12) - 0.008 - 1e-9
    full = math.pi * (0.025**2 - 0.017**2) * 0.01
    assert sum(map(solids.volume, ring)) == pytest.approx(full, rel=0.2)  # the boxes overlap inside


@pytest.mark.parametrize("name", solids.HULLS)
def test_the_faces_of_a_hull_close_it_and_look_outwards(name):
    points, faces = solids.HULLS[name]
    edges = [edge for a, b, c in faces for edge in ((a, b), (b, c), (c, a))]
    assert len(edges) == len(set(edges))
    assert {(b, a) for a, b in edges} == set(edges), "each edge once in each direction"
    middle = [sum(point[i] for point in points) / len(points) for i in range(3)]
    for face in faces:
        a, b, c = (points[n] for n in face)
        u, v = ([q - p for p, q in zip(a, other, strict=True)] for other in (b, c))
        normal = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        assert sum(n * (p - m) for n, p, m in zip(normal, a, middle, strict=True)) > 0, face


def test_the_footprint_is_what_lies_under_it():
    (box,) = solids.solids_of("box", (0.10, 0.02, 0.04))
    turned = solids.moved(box, (0.2, 0, 0), (0, 0, 30))
    outline = solids.footprint(turned)
    assert len(outline) == 4
    sides = sorted(math.dist(a, b) for a, b in itertools.pairwise([*outline, outline[0]]))
    assert sides == pytest.approx([0.02, 0.02, 0.10, 0.10])

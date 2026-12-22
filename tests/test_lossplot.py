"""The numbers behind the loss chart (`js/lossplot.js`), run in Node as the browser runs them."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "armlab/web/static/js/lossplot.js"

HARNESS = r"""
const vm = require("node:vm"), fs = require("node:fs");
const context = vm.createContext({ assert: require("node:assert/strict") });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`
  const SIZE = { width: 600, height: 240 };
  // losses every 200 steps from 200 on, unless told otherwise
  const series = (losses, from = 200, by = 200) =>
    losses.map((loss, i) => (
      { step: from + i * by, time: i, loss, l1: loss === null ? null : loss / 2, lr: 1e-5 }));
  const draw = (points, more = {}) =>
    lossPlot(points, { ...SIZE, spacing: 200, last: 2000, ...more });
  const count = (path, letter) => path.split(letter).length - 1;
  const near = (a, b, by = 0.11) => assert.ok(Math.abs(a - b) <= by, a + " is not " + b);
  // everything that is drawn, as [x, y]
  const pairs = (path) => path.match(/-?[\\d.]+ -?[\\d.]+/g) || [];
  const drawn = (p) => [...pairs(p.path).map((s) => s.split(" ").map(Number)),
    ...p.dots.map((d) => [d.x, d.y])];
  function sound(p) {
    assert.doesNotMatch(p.path, /NaN|Infinity|undefined/);
    const { left, top, right, bottom } = p.plot;
    assert.ok(left > 0 && top >= 0 && right <= SIZE.width && bottom < SIZE.height);
    const marks = [...drawn(p), [p.end.x, p.end.y],
      ...p.xTicks.map((t) => [t.x, top]), ...p.yTicks.map((t) => [left, t.y])];
    for (const [x, y] of marks) {
      assert.ok(x >= left - 0.05 && x <= right + 0.05, "x " + x);
      assert.ok(y >= top - 0.05 && y <= bottom + 0.05, "y " + y);
    }
    assert.ok(p.yTicks.length >= 2 && p.yTicks.length <= 5, "y ticks " + p.yTicks.length);
    assert.ok(p.xTicks.length >= 1 && p.xTicks.length <= 6, "x ticks " + p.xTicks.length);
    for (const ticks of [p.xTicks, p.yTicks]) {
      assert.equal(new Set(ticks.map((t) => t.value)).size, ticks.length);
      for (const { value } of ticks) { // the panel writes the large ones as 1e9
        assert.ok(String(value).length <= 8 || Math.abs(value) >= 1e7 || Math.abs(value) < 1e-5,
          "unreadable " + value);
      }
    }
  }
`, context);
vm.runInContext(process.argv[2], context);
"""


def node(script: str) -> None:
    program = shutil.which("node")
    if program is None:
        pytest.skip("Node is required for the loss chart tests")
    out = subprocess.run(
        [program, "-e", HARNESS, str(SCRIPT), script], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("points", ["[]", "series([null, null])"])
def test_nothing_to_draw_is_null(points):
    node(f"assert.equal(draw({points}), null);")


def test_one_point_is_a_dot():
    node("""
    const p = draw(series([0.5]));
    sound(p);
    assert.equal(p.path, "");
    assert.equal(p.dots.length, 1);
    assert.equal(p.end.step, 200);
    assert.equal(p.end.loss, 0.5);
    near(p.end.x, p.dots[0].x);
    near(p.end.y, p.dots[0].y);
    """)


def test_one_point_without_a_known_end_of_the_training():
    node("""
    sound(draw(series([0.5]), { first: 200, last: undefined }));
    sound(draw(series([0.5]), { last: undefined, spacing: undefined }));
    """)


def test_neighbours_are_joined_from_left_to_right_and_a_lower_loss_is_lower():
    node("""
    const p = draw(series([4, 2, 1]));
    sound(p);
    assert.match(p.path, /^M[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+$/);
    assert.equal(p.dots.length, 0);
    const [a, b, c] = drawn(p);
    assert.ok(a[0] < b[0] && b[0] < c[0]);
    assert.ok(a[1] < b[1] && b[1] < c[1]); // SVG counts downwards
    near(b[1] - a[1], c[1] - b[1], 0.2); // log: each halving is the same distance
    const [d, e, f] = drawn(draw(series([4, 2, 1]), { scale: "linear" }));
    near(e[1] - d[1], 2 * (f[1] - e[1]), 0.4);
    """)


def test_the_line_stops_at_a_gap():
    node("""
    const points = series([5, 4, 3, 2, 1, 0.5]);
    const cut = draw(points.filter((p) => p.step !== 600)); // 400 and 800 are too far apart
    sound(cut);
    assert.equal(count(cut.path, "M"), 2);
    assert.equal(cut.dots.length, 0);
    const alone = draw(points.filter((p) => ![400, 800].includes(p.step))); // 200, 600, 1000, 1200
    assert.equal(count(alone.path, "M"), 1);
    assert.equal(alone.dots.length, 2);
    // a thinned history with one line lost has points only a little further apart
    const by = (step) => draw([points[0], { ...points[1], step }]).dots.length;
    assert.deepEqual([by(300), by(400), by(401), by(500)], [0, 0, 2, 2]);
    """)


def test_a_loss_that_was_not_a_number_is_listed_and_cuts_the_line():
    node("""
    const p = draw([...series([3, 2, null, 1, 0.9]), { step: 1200, loss: NaN }]);
    sound(p);
    assert.equal(p.bad.join(), "600,1200");
    assert.equal(count(p.path, "M"), 2);
    assert.equal(p.end.step, 1000);
    assert.equal(draw(series([3, 2])).bad.length, 0);
    // also when points this far apart are neighbours (a thinned history)
    assert.equal(draw(series([3, null, 1]), { spacing: 1000 }).dots.length, 2);
    """)


@pytest.mark.parametrize("scale", ["log", "linear"])
def test_five_hundred_points(scale):
    node(f"""
    const loss = (i) => 22 * Math.exp(-i / 60) + 0.05 + 0.01 * Math.sin(i);
    const noisy = Array.from({{ length: 500 }}, (_, i) => loss(i));
    const p = draw(series(noisy), {{ last: 100000, scale: {json.dumps(scale)} }});
    sound(p);
    assert.equal(p.scale, {json.dumps(scale)});
    assert.equal(drawn(p).length, 500);
    assert.equal(count(p.path, "M"), 1);
    near(p.end.x, p.plot.right);
    """)


@pytest.mark.parametrize("bad", ["0", "-0.5"])
def test_log_falls_back_to_linear_when_a_loss_is_not_positive(bad):
    node(f"""
    const p = draw(series([2, 1, {bad}]));
    sound(p);
    assert.equal(p.scale, "linear");
    assert.equal(drawn(p).length, 3);
    assert.equal(draw(series([2, 1, 0.5])).scale, "log");
    if (p.end.loss === 0) near(drawn(p)[2][1], p.plot.bottom); // no room below zero
    """)


@pytest.mark.parametrize("scale", ["log", "linear"])
@pytest.mark.parametrize("loss", [0.05, 0.3, 7, 0, 0.1 + 0.2])
def test_a_constant_loss_is_a_flat_line_inside_the_chart(scale, loss):
    node(f"""
    const p = draw(series([{loss}, {loss}, {loss}]), {{ scale: "{scale}" }});
    sound(p);
    assert.equal(new Set(drawn(p).map(([, y]) => y)).size, 1);
    """)


@pytest.mark.parametrize("scale", ["log", "linear"])
def test_losses_that_differ_only_by_rounding_count_as_constant(scale):
    node(f"""
    const p = draw(series([0.3, 0.1 + 0.2]), {{ scale: "{scale}" }});
    sound(p);
    near(drawn(p)[0][1], drawn(p)[1][1]);
    """)


def test_a_huge_first_loss_leaves_the_rest_readable():
    node("""
    const p = draw(series([22, 1.1, 0.4, 0.1, 0.05]));
    sound(p);
    assert.equal(p.yTicks.map((t) => t.value).join(), "0.1,1,10");
    const [, y] = drawn(p)[3], middle = (p.plot.top + p.plot.bottom) / 2;
    assert.ok(y > middle && p.plot.bottom - y > 15); // apart from the end of the line
    """)


@pytest.mark.parametrize(
    ("low", "high"),
    [(0.031, 0.033), (0.021, 0.049), (0.9, 1.1), (0.05, 0.5), (1e-6, 1e6), (0.02, 1), (6, 9)],
)
@pytest.mark.parametrize("scale", ["log", "linear"])
def test_ticks_of_narrow_and_wide_ranges(scale, low, high):
    node(f"""
    const p = draw(series([{high}, {low}]), {{ scale: "{scale}" }});
    sound(p);
    const values = p.yTicks.map((t) => t.value), steps = p.xTicks.map((t) => t.value);
    assert.ok(values.every((v, i) => i === 0 || v > values[i - 1]));
    assert.ok(p.yTicks.every((t, i) => i === 0 || t.y < p.yTicks[i - 1].y));
    assert.ok(values.every((v) => v >= 0), "a loss axis below zero");
    assert.equal(steps.join(), "0,500,1000,1500,2000");
    """)


def test_step_ticks_are_whole_steps():
    node("""
    const p = draw(series([3, 2, 1], 1, 1), { spacing: 1, last: 3 });
    sound(p);
    assert.equal(p.xTicks.map((t) => t.value).join(), "0,1,2,3");
    const two = draw(series([3, 2], 1, 1), { spacing: 1, last: 2 });
    assert.equal(two.xTicks.map((t) => t.value).join(), "0,1,2");
    """)


def test_a_resumed_training_starts_at_its_checkpoint_and_leaves_room_for_the_rest():
    node("""
    const p = draw(series([0.3, 0.2, 0.1], 10200), { first: 10000, last: 20000 });
    sound(p);
    assert.equal(p.xTicks[0].value, 10000);
    assert.equal(p.xTicks.at(-1).value, 20000);
    near(p.xTicks[0].x, p.plot.left);
    near(p.xTicks.at(-1).x, p.plot.right);
    assert.ok(p.end.x < p.plot.left + 0.1 * (p.plot.right - p.plot.left));
    """)


def test_points_outside_the_step_range_are_not_drawn():
    node("""
    const p = draw(series([9, null, 2, 1, 7], 200), { first: 500, last: 800 });
    sound(p);
    assert.equal(drawn(p).length, 2);
    assert.equal(p.end.step, 800);
    assert.equal(p.bad.length, 0);
    assert.equal(lossPlotAt(series([9, null, 2, 1, 7]), p, 0).step, 600);
    """)


def test_the_nearest_drawn_point():
    node("""
    const points = series([3, 2, null, 1]), p = draw(points);
    const at = (x) => lossPlotAt(points, p, x);
    const marks = drawn(p).sort((a, b) => a[0] - b[0]);
    for (const [i, step] of [200, 400, 800].entries()) {
      const hit = at(marks[i][0] + 3);
      assert.equal(hit.step, step);
      near(hit.x, marks[i][0]);
      near(hit.y, marks[i][1]);
    }
    assert.equal(at(marks[1][0]).loss, 2);
    assert.equal(at(marks[1][0]).l1, 1);
    const bad = (marks[1][0] + marks[2][0]) / 2; // where step 600 would be
    assert.equal(at(bad - 2).step, 400);
    assert.equal(at(bad + 2).step, 800);
    """)


def test_a_pointer_outside_the_chart_takes_the_first_or_last_point():
    node("""
    const points = series([3, 2, 1]), p = draw(points);
    assert.equal(lossPlotAt(points, p, -500).step, 200);
    assert.equal(lossPlotAt(points, p, 5000).step, 600);
    assert.equal(lossPlotAt(points, p, NaN), null);
    assert.equal(lossPlotAt([], p, 100), null);
    assert.equal(lossPlotAt(points, null, 100), null);
    """)


def test_a_loss_beyond_what_a_training_computes_with_does_not_stop_the_page():
    """Without a limit the axis has endless ticks, and the page could no longer stop the arm."""
    node("""
    for (const scale of ["log", "linear"])
      for (const wild of [[1e308], [1e-200, 1e200], [-1e308, 1e308], [5e-324, 1]]) {
        const p = draw(series([2, ...wild, 1]), { scale });
        sound(p);
        assert.ok(p.bad.length >= 1);
        assert.equal(draw(series([1e308]), { scale }), null);
      }
    const widest = [[1.5e-45, 3.4e38], [-3.4e38, 3.4e38], [3.4e38]];
    for (const losses of widest) sound(draw(series(losses)));
    """)

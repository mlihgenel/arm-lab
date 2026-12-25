"""Offline LeRobot training logs, including progress redraws and resumed runs."""

import json
import multiprocessing
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import pytest

from armlab import trainmetrics as tm

RUN = "0123456789ab"


def line(done, label, total=300, loss="1.25"):
    return (
        f"Training:  10%|## | {done}/{total} [00:01<01:00, 3.69step/s]"
        f"INFO 2026-12-22 10:58:55 ot_train.py:887 step:{label} loss:{loss} lr:1e-5"
    )


def point(step):
    return tm.Point(step=step, time=float(step), loss=0.5, l1=None, lr=None)


def test_the_real_log():
    path = Path(__file__).parent / "fixtures" / "train_log.txt"
    with path.open(encoding="utf-8", newline="") as stream:
        raw = stream.read()
    assert raw.count("\r") > 12
    points = tm.parse(raw.split("\n"), steps=300, log_freq=25)
    assert [p["step"] for p in points] == list(range(25, 301, 25))
    assert points[0] == {
        "step": 25,
        "time": datetime(2026, 12, 22, 10, 58, 55, tzinfo=timezone.utc).timestamp(),
        "loss": 22.250,
        "l1": 0.725,
        "lr": 1e-5,
    }
    assert points[-1]["loss"] == 2.960
    assert tm.parse(iter(raw.splitlines()), steps=300, log_freq=25) == points
    assert tm.parse([raw.replace("\n", "\r\n")], steps=300, log_freq=25) == points
    assert tm.last_step(raw.splitlines(), steps=300) == 300


def test_exact_step_above_a_thousand():
    lines = [line(i, "2K", 5000) for i in (1498, 2197, 2500)]
    assert [p["step"] for p in tm.parse(lines, steps=5000, log_freq=100)] == [1500, 2200, 2500]


def test_steps_of_a_resumed_run():
    lines = [line(21, 150, 173), line(46, 175, 173)]
    points = tm.parse(lines, steps=300, base_step=127, log_freq=25)
    assert [p["step"] for p in points] == [150, 175]
    assert tm.last_step(lines, steps=300, base_step=127) == 173
    assert tm.last_step(lines, steps=300) is None
    assert not tm.has_gap(points, base_step=127, log_freq=25)


def test_a_step_that_does_not_match_is_dropped():
    lines = [line(26, 25), line(24, 25, 301), line(0, 0)]
    assert tm.parse(lines, steps=300, log_freq=25) == []
    assert tm.parse([line(298, 300, 299)], steps=299, log_freq=25) == []


def test_a_bar_that_is_more_than_one_loss_behind():
    """It is redrawn every few steps, and a short training prints its loss at each. Below a
    thousand the printed step is exact; the bar then only has to agree with it."""
    lines = [line(45, n, 50) for n in (46, 47, 48)]
    assert [p["step"] for p in tm.parse(lines, steps=50, log_freq=1)] == [46, 47, 48]
    assert tm.parse([line(1, 200)], steps=300, log_freq=1) == []  # a line of something else


def test_a_loss_without_a_bar_must_come_from_the_training_log():
    other = "INFO 2026-12-22 10:58:55 validate.py:27 step:25 loss:9"
    actual = line(24, 25).split("]", 1)[1]
    points = tm.parse([other, actual], steps=300, log_freq=25)
    assert [p["loss"] for p in points] == [1.25]


def test_same_step_and_wrong_order():
    lines = [line(48, 50), line(25, 25), line(50, 50, loss="9")]
    points = tm.parse(lines, steps=300, log_freq=25)
    assert [(p["step"], p["loss"]) for p in points] == [(25, 1.25), (50, 1.25)]
    assert tm.merge([point(50)], points) == [points[0], point(50)]
    assert tm.last_step(lines[::-1], steps=300) == 50


def test_cut_and_damaged_lines():
    row = line(24, 25)
    broken = [
        row[:31],
        row.split(" loss:")[0],
        row.replace("12-22", "13-44"),
        line(24, 25, loss="oops"),
        line(301, 325),
        line("9" * 5000, 25),
    ]
    assert tm.parse(broken, steps=300, log_freq=25) == []
    assert tm.last_step(broken[-2:], steps=300) is None
    assert tm.parse([row.split(" lr:")[0]], steps=300, log_freq=25)[0]["lr"] is None


@pytest.mark.parametrize("value", ["nan", "+inf", "-Inf", "1e999"])
def test_nan_loss_is_kept_without_a_number(value, tmp_path):
    points = tm.parse([line(23, 25, loss=value) + " l1_loss:nan"], steps=300, log_freq=25)
    assert points[0]["loss"] is None and points[0]["l1"] is None
    store = tm.MetricsStore(tmp_path)
    store.add(RUN, points)
    assert store.load(RUN) == points
    assert "null" in (tmp_path / f"{RUN}.json").read_text()


def test_thin_keeps_first_and_last():
    points = [point(i) for i in range(1, 1002)]
    small, stride = tm.thin(points)
    assert 2 <= len(small) <= 500
    assert small == points[:-1:stride] + [points[-1]]
    assert tm.thin(points, 2) == ([points[0], points[-1]], 1000)
    assert tm.thin(points[:4]) == (points[:4], 1)
    assert tm.thin([]) == ([], 1)
    with pytest.raises(ValueError):
        tm.thin(points, 1)


def test_thin_keeps_that_a_loss_was_not_a_number():
    points = [point(i) for i in range(1, 1002)]
    points[4] = {**points[4], "loss": None}  # not among those that are chosen
    small, stride = tm.thin(points)
    assert stride == 3 and [p["step"] for p in small[:5]] == [1, 4, 5, 7, 10]
    # where all are broken one mark is enough
    small, _ = tm.thin([{**p, "loss": None} if p["step"] > 500 else p for p in points])
    assert len(small) <= 501


def test_a_history_with_an_impossible_time_is_damaged(tmp_path):
    store = tm.MetricsStore(tmp_path)
    for time in (-1e308, 1e308, 0):
        (tmp_path / f"{RUN}.json").write_text(json.dumps([{**point(1), "time": time}]))
        assert store.load(RUN) == []


def test_gap():
    assert tm.has_gap([], log_freq=25)
    assert tm.has_gap([point(50)], log_freq=25)
    assert tm.has_gap([point(25), point(75)], log_freq=25)
    assert not tm.has_gap([point(50), point(75)], base_step=25, log_freq=25)


def test_no_estimate_from_one_point():
    assert tm.seconds_left([], 50) is None
    assert tm.seconds_left([point(25)], 50) is None
    assert tm.seconds_left([point(50)], 50) == 0.0
    assert tm.seconds_left([point(25), dict(point(50), time=25)], 75) is None
    earlier = dict(point(1), time=-100)
    assert tm.seconds_left([earlier] + [point(i) for i in range(20, 30)], 39) == 10
    assert tm.seconds_left([point(10), dict(point(20), time=15)], 40) == 10


@pytest.mark.parametrize("content", ["{", "{}", "[{}]", '[{"step":1}]', "null"])
def test_damaged_file_is_rebuilt(tmp_path, content):
    store = tm.MetricsStore(tmp_path)
    assert store.load(RUN) == []
    (tmp_path / f"{RUN}.json").write_text(content)
    assert store.load(RUN) == []
    assert store.add(RUN, [point(2)]) == [point(2)]
    assert store.load(RUN) == [point(2)]


@pytest.mark.parametrize(
    "changes", [{"step": True}, {"time": None}, {"loss": float("nan")}, {"lr": "1"}]
)
def test_wrong_field_types(tmp_path, changes):
    (tmp_path / f"{RUN}.json").write_text(json.dumps([{**point(1), **changes}]))
    assert tm.MetricsStore(tmp_path).load(RUN) == []


def test_unchanged_history_is_not_rewritten(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    store = tm.MetricsStore()
    store.add(RUN, [point(1)])
    assert (tmp_path / "training" / "metrics" / f"{RUN}.json").exists()
    monkeypatch.setattr(tm.oscompat, "atomic_write_text", lambda *a, **kw: pytest.fail("rewrite"))
    assert store.add(RUN, [dict(point(1), loss=99)]) == [point(1)]


def _add(folder, barrier, step):
    barrier.wait(timeout=15)
    tm.MetricsStore(folder).add(RUN, [point(step)])


def test_two_processes_add_at_once(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    writers = [ctx.Process(target=_add, args=(tmp_path, barrier, step)) for step in (2, 1)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(timeout=20)
        assert writer.exitcode == 0
    assert tm.MetricsStore(tmp_path).load(RUN) == [point(1), point(2)]


@pytest.mark.parametrize("bad", ["", "../x", "A" * 12, "a" * 13, "1" * 11, None])
def test_strange_run_ids(tmp_path, bad):
    store = tm.MetricsStore(tmp_path)
    with pytest.raises(KeyError):
        store.load(bad)
    with pytest.raises(KeyError):
        store.add(bad, [])


def test_losses_printed_more_often_than_the_bar_is_drawn():
    """As a real training of 50 more steps printed them: the bar comes about once a second."""
    text = (
        "ot_train.py:887 step:{} smpl:416 ep:1 epch:0.20 loss:5.{} grdn:1.0 lr:1.0e-05 l1_loss:0.6"
    )
    clock = "INFO 2026-12-22 14:34:36 "
    lines = [
        "\rTraining:   2%|2         | 1/50 [00:15<12:52, 15.77s/step]"
        + clock
        + text.format(51, 550),
        clock + text.format(52, 623),
        clock + text.format(53, 753),
        "\rTraining:  10%|#         | 5/50 [00:16<01:55,  2.57s/step]"
        + clock
        + text.format(55, 21),
    ]
    points = tm.parse(lines, steps=100, base_step=50, log_freq=1)
    assert [(p["step"], p["loss"]) for p in points] == [
        (51, 5.55),
        (52, 5.623),
        (53, 5.753),
        (55, 5.21),
    ]
    # nor may such a line bring a step that this training cannot have
    for step in (50, 101, "1K"):
        alone = [clock + text.format(step, 1)]
        assert tm.parse(alone, steps=100, base_step=50, log_freq=1) == []
    alone = [clock + text.format(52, 1)]
    assert tm.parse(alone, steps=100, base_step=50, log_freq=5) == []


def more_row(step, **over):
    base = tm.More(
        step=step,
        grad=10.0,
        epoch=0.5,
        rate=30.0,
        data_s=0.01,
        step_s=0.25,
        mem_gb=2.1,
    )
    base.update(over)
    return base


def test_every_metric_of_071_is_read():
    path = Path(__file__).parent / "fixtures" / "lerobot_071_log.txt"
    with path.open(encoding="utf-8", newline="") as stream:
        raw = stream.read()
    points = tm.parse(raw.split("\n"), steps=300, log_freq=25)
    more = tm.parse_more(raw.split("\n"), steps=300, log_freq=25)
    assert [p["step"] for p in points] == list(range(25, 301, 25))
    assert [m["step"] for m in more] == [p["step"] for p in points]
    assert more[0] == {
        "step": 25,
        "grad": 174.317,
        "epoch": 0.12,
        "rate": 28.0,
        "data_s": 0.042,
        "step_s": 0.283,
        "mem_gb": 2.15,
    }
    assert more[-1] == {
        "step": 300,
        "grad": 36.222,
        "epoch": 1.50,
        "rate": 33.0,
        "data_s": 0.004,
        "step_s": 0.245,
        "mem_gb": 2.08,
    }


def test_a_missing_metric_is_none_not_zero():
    row = (
        line(24, 25, loss="1.25")
        + " grdn:12.5 epch:0.10 data_s:0.000 step_s:0.250"  # no smp/s, no mem_gb
    )
    more = tm.parse_more([row], steps=300, log_freq=25)
    assert more == [
        {
            "step": 25,
            "grad": 12.5,
            "epoch": 0.10,
            "rate": None,
            "data_s": 0.0,
            "step_s": 0.25,
            "mem_gb": None,
        }
    ]


@pytest.mark.parametrize("bad_val", ["nan", "+inf", "-Inf", "1e999", "oops", "2.1e", ""])
def test_a_damaged_number_drops_only_itself(bad_val):
    row = (
        line(24, 25, loss="1.25")
        + f" grdn:42.5 epch:0.20 smp/s:31 data_s:0.004 step_s:0.245 mem_gb:{bad_val}"
    )
    more = tm.parse_more([row], steps=300, log_freq=25)
    assert more == [
        {
            "step": 25,
            "grad": 42.5,
            "epoch": 0.20,
            "rate": 31.0,
            "data_s": 0.004,
            "step_s": 0.245,
            "mem_gb": None,
        }
    ]


def test_the_loss_file_is_unchanged(tmp_path):
    store = tm.MetricsStore(tmp_path)
    store.add(RUN, [point(25)])
    store.add_more(RUN, [more_row(25)])

    loss_data = json.loads((tmp_path / f"{RUN}.json").read_text(encoding="utf-8"))
    assert len(loss_data) == 1
    assert set(loss_data[0].keys()) == {"step", "time", "loss", "l1", "lr"}
    assert tm._valid(loss_data[0])

    more_path = tmp_path / f"{RUN}.more.json"
    assert more_path.exists()
    assert store.load_more(RUN) == [more_row(25)]

    # Damaged or hand-tampered .more.json never breaks the loss curve.
    bad_nan = (
        '[{"step": 25, "grad": NaN, "epoch": 0.1, "rate": 30, '
        '"data_s": 0.01, "step_s": 0.2, "mem_gb": 2.0}]'
    )
    for broken in ("{", "{}", '[{"step": 25, "extra": 1}]', '[{"step": true}]', bad_nan):
        more_path.write_text(broken, encoding="utf-8")
        assert store.load_more(RUN) == []
        assert store.load(RUN) == [point(25)]

    # Invalid run_id is rejected on load_more / add_more.
    with pytest.raises(KeyError):
        store.load_more("../bad")
    with pytest.raises(KeyError):
        store.add_more("../bad", [])

    # Missing .more.json (older version run) returns empty more without touching loss.
    more_path.unlink()
    assert store.load_more(RUN) == []
    assert store.load(RUN) == [point(25)]


def test_add_more_does_not_rewrite_unchanged_history(tmp_path, monkeypatch):
    store = tm.MetricsStore(tmp_path)
    store.add_more(RUN, [more_row(25)])
    writes = 0
    real = tm.oscompat.atomic_write_text

    def counted(path, text):
        nonlocal writes
        writes += 1
        return real(path, text)

    monkeypatch.setattr(tm.oscompat, "atomic_write_text", counted)
    store.add_more(RUN, [more_row(25)])
    assert writes == 0
    store.add_more(RUN, [more_row(50)])
    assert writes == 1
    with pytest.raises(ValueError):
        tm.parse_more([], steps=300, log_freq=0)


def test_a_resumed_run_counts_on():
    lines = [
        line(1, 100, 173) + " epch:0.50 grdn:50.0 smp/s:30 data_s:0.01 step_s:0.25 mem_gb:2.0",
        line(21, 150, 173) + " epch:0.75 grdn:45.0 smp/s:31 data_s:0.01 step_s:0.24 mem_gb:2.1",
        line(46, 175, 173) + " epch:0.88 grdn:40.0 smp/s:32 data_s:0.01 step_s:0.23 mem_gb:2.1",
    ]
    more = tm.parse_more(lines, steps=300, base_step=127, log_freq=25)
    assert [(m["step"], m["epoch"], m["grad"]) for m in more] == [
        (150, 0.75, 45.0),
        (175, 0.88, 40.0),
    ]


def _add_more(folder, barrier, step):
    barrier.wait(timeout=15)
    tm.MetricsStore(folder).add_more(RUN, [more_row(step)])


def test_two_processes_add_more_at_once(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    writers = [ctx.Process(target=_add_more, args=(tmp_path, barrier, step)) for step in (2, 1)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(timeout=20)
        assert writer.exitcode == 0
    assert tm.MetricsStore(tmp_path).load_more(RUN) == [more_row(1), more_row(2)]


def test_parse_more_is_not_much_slower_than_parse_on_large_log():
    total = 5000
    lines = [
        (
            f"Training:  50%|#####     | {s}/{total} [00:10<00:10, 3.80step/s]"
            f"INFO 2026-12-24 12:00:08 ot_train.py:887 step:{tm._label(s)} loss:1.25 "
            f"grdn:25.0 epch:0.50 smp/s:31 data_s:0.004 step_s:0.245 mem_gb:2.08 lr:1e-5"
        )
        for s in range(1, total + 1)
    ]
    t0 = perf_counter()
    pts = tm.parse(lines, steps=total, log_freq=1)
    dt_parse = perf_counter() - t0

    t1 = perf_counter()
    more = tm.parse_more(lines, steps=total, log_freq=1)
    dt_more = perf_counter() - t1

    assert len(more) == len(pts) == total
    assert dt_more < max(dt_parse * 3.0, 0.5)

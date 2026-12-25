"""Trainings as the panel finds them on this computer, made up: nothing asks Hugging Face."""

from __future__ import annotations

import math
from typing import Any

from armlab import policymodels, training, trainmetrics


def make_training(run_id: str, dataset: str = "pencil", **over: Any) -> dict[str, Any]:
    """A finished training with its numbers. ``over``: ``steps``, ``shown`` (steps with numbers),
    ``rate``, ``share`` (of the time that goes into waiting for data), ``more`` or fields."""
    steps, share = over.pop("steps", 20_000), over.pop("share", 0.05)
    shown, more = over.pop("shown", steps), over.pop("more", True)
    rate = over.pop("rate", 1.0)
    spec = training.TrainSpec(
        dataset=f"alice/{dataset}",
        revision="d" * 40,
        output=f"alice/{dataset}-act-{run_id}",
        steps=steps,
        batch_size=over.pop("batch_size", 8),
        log_freq=200,
    )
    store = training.RunStore()
    store.new(
        run_id=run_id,
        spec=spec,
        dataset=dataset,
        account="alice",
        flavor="t4-small",
        minutes=300,
        max_usd="2.00",
        price="0.0067",
    )
    points = [
        trainmetrics.Point(
            step=step,
            time=1_766_000_000.0 + step * 0.25 / rate,
            loss=round(0.08 + 6 * math.exp(-step * rate / 1500) + 0.02 * math.sin(step), 3),
            l1=round(0.05 + math.exp(-step * rate / 2500), 3),
            lr=1e-5,
        )
        for step in range(200, shown + 1, 200)
    ]
    metrics = trainmetrics.MetricsStore()
    metrics.add(run_id, points)
    if more:
        rows = [
            trainmetrics.More(
                step=p["step"],
                grad=round(5 + 60 * math.exp(-p["step"] / 2000) + math.sin(p["step"] / 90), 3),
                epoch=round(p["step"] * 8 / 9000, 2),
                rate=32.0,
                data_s=round(0.25 * share, 3),
                step_s=0.25,
                mem_gb=5.42,
            )
            for p in points
        ]
        metrics.add_more(run_id, rows)
    done = {
        "state": "done",
        "output_state": "verified",
        "output_revision": "c" * 40,
        "step": shown,
        "loss": points[-1]["loss"],
        "loss_step": shown,
        "read_to": shown,
        "started_unix": 1_766_000_000.0,
        "ended_unix": 1_766_000_000.0 + shown * 0.25,
        "finished_at": "2026-12-20T15:00:00",
    }
    return store.change(run_id, **{**done, **over})


def note_tries(run_id: str, target: str, results: list[bool]) -> None:
    for n, worked in enumerate(results):
        policymodels.note(run_id, f"{target[0] == 's':d}{n:011x}", worked, 20.0, "time", target)


if __name__ == "__main__":  # for the browser tests
    make_training("a" * 12, "pencil")
    make_training("b" * 12, "pencil-sim", steps=30_000, rate=0.6, share=0.7)
    make_training("c" * 12, "cube", more=False, steps=10_000, shown=6_000, state="failed",
                  output_state="missing", message="The machine ran out of memory.")  # fmt: skip
    note_tries("a" * 12, "real", [True, True, False, True])
    note_tries("a" * 12, "sim", [True] * 9 + [False])
    note_tries("b" * 12, "sim", [True] * 6 + [False] * 4)

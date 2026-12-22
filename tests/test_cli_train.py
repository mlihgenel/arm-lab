"""``armlab train``: what it prints, asks and refuses. The run flow itself is faked."""

from __future__ import annotations

import sys
import time
from decimal import Decimal

import pytest

from armlab import hfjobs, trainruns
from armlab.cli import main

PLAN = {
    "account": "me",
    "dataset": "me/demo",
    "revision": "a" * 40,
    "episodes": 2,
    "frames": 500,
    "local_changes": False,
    "maybe_running": [],
    "output": "me/demo-act-…",
    "steps": 2000,
    "batch_size": 8,
    "flavor": "t4-small",
    "hardware": "Nvidia T4 - small",
    "minutes": 60,
    "usd_per_minute": "0.006667",
    "max_usd": "0.41",
    "approval": "b" * 64,
}
RUN = {
    "id": "0123456789ab",
    "dataset": "demo",
    "state": "running",
    "step": 920,
    "spec": {"steps": 2000, "output": "me/demo-act-0123456789ab", "revision": "a" * 40},
    "job_id": "6" * 24,
    "minutes": 60,
    "price": "0.006667",
    "started_unix": None,
    "ended_unix": None,
    "loss": None,
    "loss_step": None,
    "seconds_left": None,
    "measured_unix": None,
    "history_open": False,
    "message": None,
    "url": "https://huggingface.co/jobs/me/1",
    "output_state": "pending",
    "output_revision": None,
    "max_usd": "0.41",
    "created_at": "2026-12-22T14:00:00",
    "checked_at": "2026-12-22T14:05:00",
    "check_error": None,
}


@pytest.fixture
def flow(tmp_path, monkeypatch):
    (tmp_path / "demo" / "meta").mkdir(parents=True)
    calls = []

    def fake(name, result):
        def call(*args):
            calls.append((name, *args))
            if isinstance(result, Exception):
                raise result
            return dict(result) if isinstance(result, dict) else result

        monkeypatch.setattr(trainruns, name, call)

    fake("preview", PLAN)
    fake("start", RUN)
    fake("refresh", RUN)
    fake("cancel", {**RUN, "state": "cancelled"})
    fake("log_tail", "line 1")
    fake.calls, fake.path = calls, str(tmp_path / "demo")
    return fake


def terminal(monkeypatch, answer):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)


def test_plan_shows_the_cost_and_starts_nothing(flow, capsys):
    arguments = ["--steps", "2000", "--gpu", "t4-small", "--minutes", "60"]
    assert main(["train", "plan", flow.path, *arguments]) == 0
    out = capsys.readouterr().out
    assert "at most $0.41" in out and "a" * 40 in out and "me/demo-act-" in out
    ((name, _, options),) = flow.calls
    assert name == "preview"
    assert options == {"steps": 2000, "batch_size": 8, "flavor": "t4-small", "minutes": 60}


def test_start_asks_and_sends_the_approval_of_what_was_shown(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    assert main(["train", "start", flow.path]) == 0
    assert [c[0] for c in flow.calls] == ["preview", "start"]
    assert flow.calls[1][3] == PLAN["approval"] and flow.calls[1][2] == flow.calls[0][2]
    assert RUN["id"] in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["", "y", "no"])
def test_anything_but_yes_starts_nothing(flow, monkeypatch, answer):
    terminal(monkeypatch, answer)
    assert main(["train", "start", flow.path]) == 1
    assert [c[0] for c in flow.calls] == ["preview"]


def test_a_script_cannot_start_a_paid_job(flow, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert main(["train", "start", flow.path]) == 2
    assert flow.calls == [] and "terminal" in capsys.readouterr().err


def test_nothing_is_started_when_the_cost_goes_to_a_file(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    assert main(["train", "start", flow.path]) == 2
    assert flow.calls == [] and "terminal" in capsys.readouterr().err


def test_a_training_that_failed_at_once_is_not_said_to_go_on(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    flow("start", {**RUN, "state": "failed", "message": "image not found"})
    assert main(["train", "start", flow.path]) == 1
    out = capsys.readouterr().out
    assert "image not found" in out and "goes on" not in out


def test_an_earlier_training_that_may_be_running_is_said(flow, capsys):
    flow("preview", {**PLAN, "maybe_running": ["0123456789ab"]})
    main(["train", "plan", flow.path])
    out = capsys.readouterr().out
    assert "0123456789ab" in out and "both cost" in out


def test_an_unknown_submission_says_not_to_start_again(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    flow("start", {**RUN, "state": "submission_unknown", "url": None})
    assert main(["train", "start", flow.path]) == 1
    text = capsys.readouterr()
    assert "do not start it again" in (text.out + text.err).lower()


def test_changed_local_data_is_said(flow, capsys):
    flow("preview", {**PLAN, "local_changes": True})
    main(["train", "plan", flow.path])
    assert "changed" in capsys.readouterr().out


def test_errors_are_one_line(flow, capsys):
    for error in (hfjobs.Rejected("not enough credit"), ValueError("bad steps")):
        flow("preview", error)
        assert main(["train", "plan", flow.path]) == 1
        assert capsys.readouterr().err == f"error: {error}\n"


def test_status_logs_and_cancel(flow, capsys):
    assert main(["train", "status", RUN["id"]]) == 0
    out = capsys.readouterr().out
    assert "920/2000" in out and "2026-12-22T14:05:00" in out and "https://" in out
    assert main(["train", "logs", RUN["id"], "-n", "5"]) == 0
    assert "line 1" in capsys.readouterr().out and flow.calls[-1] == ("log_tail", RUN["id"], 5)
    assert main(["train", "cancel", RUN["id"]]) == 0
    assert "cancelled" in capsys.readouterr().out


def test_status_shows_the_loss_and_the_time(flow, capsys):
    now = time.time()
    measured = dict(started_unix=now - 3965, measured_unix=now, seconds_left=4830.0)
    flow("refresh", {**RUN, **measured, "minutes": 100, "loss": 0.41, "loss_step": 900})
    assert main(["train", "status", RUN["id"]]) == 0
    out = capsys.readouterr().out
    assert "Loss: 0.41 at step 900" in out
    assert "1 h 6 min so far, about $0.41; about 1 h 20 min left (estimate)" in out
    assert "will not finish within its 100 minutes" in out
    flow("refresh", {**RUN, "loss_step": 900})
    assert main(["train", "status", RUN["id"]]) == 0
    out = capsys.readouterr().out
    assert "not a number" in out and "left" not in out and "so far" not in out


def test_a_finished_run_without_a_model_is_a_failure(flow, capsys):
    flow("refresh", {**RUN, "state": "done", "output_state": "missing"})
    assert main(["train", "status", RUN["id"]]) == 1
    assert "no finished model" in capsys.readouterr().out.lower()


def test_an_unknown_run(flow, capsys):
    flow("refresh", KeyError("x"))
    assert main(["train", "status", "x"]) == 2
    assert "no training" in capsys.readouterr().err


def test_list_needs_no_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    assert main(["train", "list"]) == 0
    assert "No trainings" in capsys.readouterr().out


def test_hardware_shows_hourly_prices(monkeypatch, capsys):
    row = hfjobs.Flavor("t4-small", "Nvidia T4 - small", "T4", "16 GB", Decimal("0.006667"), True)
    monkeypatch.setattr(hfjobs, "hardware", lambda: [row])
    assert main(["train", "hardware"]) == 0
    out = capsys.readouterr().out
    assert "t4-small" in out and "$0.40/hour" in out

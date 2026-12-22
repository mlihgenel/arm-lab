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
    "start": "scratch",
    "parent": None,
    "parent_model": None,
    "parent_revision": None,
    "base_step": 0,
    "usd_per_minute": "0.006667",
    "max_usd": "0.41",
    "approval": "b" * 64,
}
RUN = {
    "id": "0123456789ab",
    "dataset": "demo",
    "state": "running",
    "step": 920,
    "spec": {
        "steps": 2000,
        "output": "me/demo-act-0123456789ab",
        "revision": "a" * 40,
        "start": "scratch",
        "parent": None,
        "base_step": 0,
    },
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
    ((name, _, options, parent),) = flow.calls
    assert parent is None
    assert name == "preview"
    assert options == {"steps": 2000, "batch_size": 8, "flavor": "t4-small", "minutes": 60}


def test_start_asks_and_sends_the_approval_of_what_was_shown(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    assert main(["train", "start", flow.path]) == 0
    assert [c[0] for c in flow.calls] == ["preview", "start"]
    assert flow.calls[1][3] == PLAN["approval"] and flow.calls[1][2] == flow.calls[0][2]
    assert RUN["id"] in capsys.readouterr().out


def test_a_training_goes_on_from_its_checkpoint(flow, monkeypatch, capsys):
    terminal(monkeypatch, "yes")
    more = {"start": "resume", "parent_model": "me/demo-act-1", "base_step": 2000, "steps": 4000}
    flow("preview", {**PLAN, **more, "parent_revision": "c" * 40})
    assert main(["train", "start", "--from", RUN["id"], "--steps", "4000"]) == 0
    (_, path, options, parent), (_, *sent) = flow.calls
    assert path is None and parent == RUN["id"] and "batch_size" not in options
    assert sent == [None, options, PLAN["approval"], RUN["id"]]
    out = capsys.readouterr().out
    assert "me/demo-act-1" in out and "step 2000" in out


def test_other_data_starts_from_a_model(flow, capsys):
    other = {"start": "finetune", "parent_model": "me/demo-act-1", "parent_revision": "c" * 40}
    flow("preview", {**PLAN, **other})
    assert main(["train", "plan", flow.path, "--from", RUN["id"]]) == 0
    ((_, path, options, parent),) = flow.calls
    assert str(path) == flow.path and parent == RUN["id"] and options["batch_size"] == 8
    assert "c" * 40 in capsys.readouterr().out


def test_a_plan_needs_data_or_a_training(flow, capsys):
    assert main(["train", "plan"]) == 2
    assert flow.calls == [] and "--from" in capsys.readouterr().err
    flow("preview", KeyError("x"))
    assert main(["train", "plan", "--from", "nope"]) == 2
    assert "'nope'" in capsys.readouterr().err


def test_models_lists_what_can_be_used_again(tmp_path, monkeypatch, capsys):
    from armlab.training import RunStore
    from tests.test_training import spec

    monkeypatch.setattr(trainruns, "discover", lambda: 0)
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    assert main(["train", "models"]) == 0
    assert "No models" in capsys.readouterr().out
    store = RunStore()
    new = dict(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=60)
    for run_id, found in (
        ("a" * 12, {"output_state": "verified", "output_revision": "c" * 40}),
        ("b" * 12, {"output_state": "missing", "checkpoint_step": 1000}),
        ("d" * 12, {"output_state": "missing"}),
    ):
        store.new(run_id=run_id, **new)
        store.change(run_id, state="done", **found)
    assert main(["train", "models"]) == 0
    out = capsys.readouterr().out
    assert "a" * 12 in out and "b" * 12 in out and "1000" in out and "d" * 12 not in out


def test_models_rechecks_a_run_that_was_running_at_discovery(tmp_path, monkeypatch, capsys):
    from armlab.training import RunStore
    from tests.test_training import spec

    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(trainruns, "discover", lambda: 0)
    store = RunStore()
    run = store.new(
        spec=spec(),
        dataset="demo",
        account="me",
        flavor="t4-small",
        minutes=60,
        imported=True,
        job_id="6" * 24,
        state="running",
    )

    def refresh(run_id):
        return store.change(run_id, state="done", output_state="verified", output_revision="c" * 40)

    monkeypatch.setattr(trainruns, "refresh", refresh)
    assert main(["train", "models"]) == 0
    assert run["id"] in capsys.readouterr().out


def test_models_asks_about_those_that_were_just_found(tmp_path, monkeypatch, capsys):
    """On a new computer the first call finds them, and must not say that there is nothing."""
    from armlab.training import RunStore
    from tests.test_training import spec

    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(trainruns, "discover", lambda: 0)
    store, ids = RunStore(), ["a" * 12, "b" * 12]
    new = dict(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=60)
    for run_id in ids:
        store.new(run_id=run_id, imported=True, job_id="6" * 24, state="done", **new)

    def refresh(run_id):
        if run_id == ids[1]:
            return store.change(run_id, check_error="offline")
        return store.change(run_id, output_state="verified", output_revision="c" * 40)

    monkeypatch.setattr(trainruns, "refresh", refresh)
    assert main(["train", "models"]) == 0
    shown = capsys.readouterr()
    assert ids[0] in shown.out and ids[1] not in shown.out
    assert "1 more" in shown.err
    monkeypatch.setattr(trainruns, "refresh", lambda run_id: store.get(run_id))
    store.change(ids[0], output_state="missing")
    assert main(["train", "models"]) == 0
    shown = capsys.readouterr()
    assert "No models" not in shown.out and "1 more" in shown.err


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
    offline = hfjobs.NoAnswer("offline")
    monkeypatch.setattr(trainruns, "discover", lambda: (_ for _ in ()).throw(offline))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    assert main(["train", "list"]) == 0
    shown = capsys.readouterr()
    assert "No trainings" in shown.out and "offline" in shown.err


def test_list_says_what_it_cannot_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(trainruns, "discover", lambda: 2)
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path))
    assert main(["train", "list"]) == 0
    assert "2 more on Hugging Face" in capsys.readouterr().err


def test_hardware_shows_hourly_prices(monkeypatch, capsys):
    row = hfjobs.Flavor("t4-small", "Nvidia T4 - small", "T4", "16 GB", Decimal("0.006667"), True)
    monkeypatch.setattr(hfjobs, "hardware", lambda: [row])
    assert main(["train", "hardware"]) == 0
    out = capsys.readouterr().out
    assert "t4-small" in out and "$0.40/hour" in out

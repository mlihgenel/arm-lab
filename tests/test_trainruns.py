"""Preview, approval, the one submission and what is learned about it later. HF Jobs is faked."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from armlab import hfjobs, hub, training, trainruns
from armlab.jobs.manager import Refused, ReviewAgain

COMMIT, MODEL, JOB = "a" * 40, "c" * 40, "6b2a577eb24e6835cb5f5c14"
OPTIONS = {"steps": 2000, "flavor": "t4-small", "minutes": 60}
INFO = {
    "codebase_version": "v3.0",
    "total_episodes": 2,
    "total_frames": 500,
    "features": {
        "action": {"dtype": "float32", "shape": [6]},
        "observation.state": {"dtype": "float32", "shape": [6]},
        "observation.images.front": {
            "dtype": "video",
            "shape": [480, 640, 3],
            "names": ["height", "width", "channels"],
        },
    },
}


def remote(stage="scheduling", message=None):
    return hfjobs.RemoteJob(JOB, f"https://huggingface.co/jobs/me/{JOB}", stage, message)


@pytest.fixture
def cloud(monkeypatch):
    c = SimpleNamespace(
        user="me",
        price=Decimal("0.006667"),
        info=INFO,
        submitted=[],
        created=[],
        cancelled=[],
        submit=lambda: remote(),
        create=lambda: None,
        inspect=lambda: remote("running"),
        find=lambda: None,
        model=lambda: MODEL,
        log="Training:  46%|##  | 920/2000 [00:51<00:42,  3.87step/s]",
    )

    def submit(**kw):
        # the record must already be on the disk: a crash now must not lose a paid job
        assert training.RunStore().get(kw["run_id"])["state"] == "submitting"
        c.submitted.append(kw)
        return c.submit()

    def create(repo):
        c.created.append(repo)
        return c.create()

    flavors = lambda: [hfjobs.Flavor("t4-small", "T4", "T4", "16 GB", c.price, True)]  # noqa: E731
    monkeypatch.setattr(hub, "account", lambda: {"state": "signed_in", "user": c.user})
    monkeypatch.setattr(hfjobs, "hardware", flavors)
    monkeypatch.setattr(hfjobs, "check_client", lambda: None)
    monkeypatch.setattr(hfjobs, "dataset_info", lambda repo, revision: c.info)
    monkeypatch.setattr(hfjobs, "create_model", create)
    monkeypatch.setattr(hfjobs, "submit", submit)
    monkeypatch.setattr(hfjobs, "inspect", lambda *a: c.inspect())
    monkeypatch.setattr(hfjobs, "find", lambda *a: c.find())
    monkeypatch.setattr(hfjobs, "cancel", lambda *a: c.cancelled.append(a))
    monkeypatch.setattr(hfjobs, "model_revision", lambda repo: c.model())
    monkeypatch.setattr(hfjobs, "log_tail", lambda *a: c.log)
    return c


@pytest.fixture
def data(tmp_path, monkeypatch, cloud):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    path = tmp_path / "demo"
    (path / "meta").mkdir(parents=True)
    record(path)
    return path


def record(path, **changes):
    value = {"repo_id": "me/demo", "revision": COMMIT, "verified": True, "digest": "d", "files": 1}
    side = {"hub": {**value, **changes}}
    (path / "meta" / "armlab.json").write_text(json.dumps(side))


def fails(error):
    def call():
        raise error

    return call


def begin(data, **changes):
    options = {**OPTIONS, **changes}
    return trainruns.start(data, options, trainruns.preview(data, options)["approval"])


def test_the_preview_says_what_is_trained_where_and_for_how_much(data):
    plan = trainruns.preview(data, OPTIONS)
    assert plan["account"] == "me" and plan["revision"] == COMMIT
    assert plan["max_usd"] == "0.41" and plan["usd_per_minute"] == "0.006667"
    assert plan["episodes"] == 2 and plan["steps"] == 2000 and plan["batch_size"] == 8
    assert plan["output"].startswith("me/demo-act-")
    assert trainruns.preview(data, OPTIONS)["approval"] == plan["approval"]


@pytest.mark.parametrize(
    "changes", [{"verified": False}, {"revision": "main"}, {"repo_id": "../x"}, {"repo_id": None}]
)
def test_only_a_verified_upload_can_be_trained(data, changes):
    record(data, **changes)
    with pytest.raises(Refused, match="[Uu]pload"):
        trainruns.preview(data, OPTIONS)


@pytest.mark.parametrize(
    "changes",
    [
        {"flavor": "h200x8"},
        {"minutes": 9},
        {"minutes": 24 * 60 + 1},
        {"minutes": "60"},
        {"steps": 0},
        {"command": "x"},
        {"approval": "x"},
        {"batch_size": None},
    ],
)
def test_bad_options_are_refused(data, changes):
    with pytest.raises((ValueError, Refused)):
        trainruns.preview(data, {**OPTIONS, **changes})


def test_the_limit_stops_a_preview_and_a_start(data, cloud):
    with pytest.raises(Refused, match="5"):
        trainruns.preview(data, {**OPTIONS, "minutes": 800})
    approval = trainruns.preview(data, OPTIONS)["approval"]
    cloud.price = Decimal("1")
    with pytest.raises(Refused):
        trainruns.start(data, OPTIONS, approval)
    assert not cloud.submitted and not cloud.created


def test_a_dataset_act_cannot_use_costs_nothing(data, cloud):
    cloud.info = {**INFO, "total_frames": 0}
    with pytest.raises(Refused, match="empty"):
        trainruns.preview(data, OPTIONS)


def test_a_start_sends_the_approved_recipe_once(data, cloud):
    run = begin(data)
    assert run["state"] == "scheduling" and run["job_id"] == JOB
    (sent,) = cloud.submitted
    assert sent["minutes"] == 60 and sent["namespace"] == "me" and sent["run_id"] == run["id"]
    assert f"--dataset.revision={COMMIT}" in sent["command"]
    assert f"--policy.repo_id={cloud.created[0]}" in sent["command"]
    assert run["id"] in cloud.created[0]


@pytest.mark.parametrize("what", ["price", "account", "data", "steps", "minutes"])
def test_an_approval_is_only_for_what_was_shown(data, cloud, what):
    approval, options = trainruns.preview(data, OPTIONS)["approval"], dict(OPTIONS)
    if what == "price":
        cloud.price = Decimal("0.0067")
    elif what == "account":
        cloud.user = "other"
    elif what == "data":
        record(data, revision="b" * 40)
    else:
        options[what] += 1
    with pytest.raises(ReviewAgain):
        trainruns.start(data, options, approval)
    assert not cloud.submitted and not cloud.created


def test_a_second_click_does_not_start_a_second_job(data, cloud):
    approval = trainruns.preview(data, OPTIONS)["approval"]
    trainruns.start(data, OPTIONS, approval)
    with pytest.raises(ReviewAgain):
        trainruns.start(data, OPTIONS, approval)
    assert len(cloud.submitted) == 1


def test_two_starts_at_once_send_one_job(data, cloud):
    approval = trainruns.preview(data, OPTIONS)["approval"]
    inner = []

    def meanwhile():
        with pytest.raises(Refused, match="being started"):
            trainruns.start(data, OPTIONS, approval)
        inner.append(True)
        return remote()

    cloud.submit = meanwhile
    trainruns.start(data, OPTIONS, approval)
    assert inner and len(cloud.submitted) == 1


def test_no_right_to_write_is_found_before_paying(data, cloud):
    cloud.create = fails(hfjobs.Rejected("no permission"))
    with pytest.raises(hfjobs.Rejected):
        begin(data)
    assert not cloud.submitted and training.RunStore().list() == []


def test_a_refused_job_is_kept_as_failed(data, cloud):
    cloud.submit = fails(hfjobs.Rejected("not enough credit"))
    with pytest.raises(hfjobs.Rejected, match="credit"):
        begin(data)
    (run,) = training.RunStore().list()
    assert run["state"] == "failed" and "credit" in run["message"]


def test_a_lost_answer_is_looked_up_and_never_sent_again(data, cloud):
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    cloud.find = lambda: remote("running")
    assert begin(data)["state"] == "running"
    cloud.find = lambda: None
    run = begin(data)
    assert run["state"] == "submission_unknown" and run["job_id"] is None
    assert len(cloud.submitted) == 2  # one per approval
    cloud.find = fails(hfjobs.NoAnswer("offline"))
    assert trainruns.refresh(run["id"])["state"] == "submission_unknown"
    cloud.find = lambda: remote("running")
    assert trainruns.refresh(run["id"])["job_id"] == JOB
    assert len(cloud.submitted) == 2


def test_a_lost_job_that_already_ended_shows_its_model_at_once(data, cloud):
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    run = begin(data)
    cloud.find = lambda: remote("done")
    run = trainruns.refresh(run["id"])
    assert (run["state"], run["output_state"]) == ("done", "verified")


def test_a_job_that_never_shows_up_was_not_started(data, cloud, monkeypatch):
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    run = begin(data)
    monkeypatch.setattr(trainruns, "LOOKUP_GAP_S", -1)
    cloud.find = fails(hfjobs.NoAnswer("offline"))
    for _ in range(5):  # no answer is not "no such job"
        assert trainruns.refresh(run["id"])["state"] == "submission_unknown"
    cloud.find = lambda: None
    states = [trainruns.refresh(run["id"])["state"] for _ in range(3)]
    assert states[0] == "submission_unknown" and states[-1] == "failed"
    # even then a job that shows up late is found: it costs money and must be cancellable
    cloud.find = lambda: remote("running")
    found = trainruns.refresh(run["id"])
    assert found["state"] == "running" and found["job_id"] == JOB and found["message"] is None
    assert found["finished_at"] is None


def test_a_clock_that_jumps_does_not_make_a_job_lost(data, cloud, monkeypatch):
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    run = begin(data)
    monkeypatch.setattr(trainruns.time, "time", lambda: 4e9)
    for _ in range(5):  # one jump is not three answers that lie minutes apart
        assert trainruns.refresh(run["id"])["state"] == "submission_unknown"


def test_a_refused_job_is_not_looked_for(data, cloud):
    cloud.submit = fails(hfjobs.Rejected("not enough credit"))
    with pytest.raises(hfjobs.Rejected):
        begin(data)
    (run,) = training.RunStore().list()
    assert not trainruns.needs_refresh(run)


def test_an_unconfirmed_training_blocks_the_next_one(data, cloud):
    """The user may think that nothing happened and pay twice."""
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    first = begin(data)
    with pytest.raises(Refused, match=first["id"]):
        trainruns.preview(data, OPTIONS)
    with pytest.raises(Refused, match=first["id"]):
        trainruns.start(data, OPTIONS, "0" * 64)
    assert len(cloud.submitted) == 1
    cloud.find = lambda: remote("running")  # found: the preview looks by itself
    assert trainruns.preview(data, OPTIONS)["approval"]


def test_a_slow_question_never_takes_a_run_back(data, cloud, monkeypatch):
    run = begin(data)

    def log_while_another_tab_sees_the_end(*args):
        monkeypatch.setattr(hfjobs, "log_tail", lambda *a: "")
        cloud.inspect = lambda: remote("done")
        assert trainruns.refresh(run["id"])["output_state"] == "verified"
        return ""

    monkeypatch.setattr(hfjobs, "log_tail", log_while_another_tab_sees_the_end)
    shown = trainruns.refresh(run["id"])
    for state in (shown, training.RunStore().get(run["id"])):
        assert (state["state"], state["output_state"]) == ("done", "verified")


def test_a_refused_question_does_not_make_the_model_missing(data, cloud, monkeypatch):
    run = begin(data)
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", -1)
    cloud.inspect, cloud.model = lambda: remote("done"), fails(hfjobs.Rejected("wait"))
    waiting = trainruns.refresh(run["id"])
    assert waiting["output_state"] == "pending" and waiting["check_error"] == "wait"
    cloud.model = lambda: MODEL
    assert trainruns.refresh(run["id"])["output_state"] == "verified"


def test_a_started_job_that_cannot_be_recorded_is_said(data, cloud, monkeypatch):
    approval = trainruns.preview(data, OPTIONS)["approval"]

    def submit_and_fill_the_disk():
        full = fails(OSError("no space"))
        monkeypatch.setattr(training.oscompat, "atomic_write_text", lambda *a, **kw: full())
        return remote()

    cloud.submit = submit_and_fill_the_disk
    with pytest.raises(RuntimeError, match=f"was started.*{JOB}"):
        trainruns.start(data, OPTIONS, approval)


def test_a_crash_while_sending_leaves_a_run_that_is_looked_up(data, cloud):
    cloud.submit = fails(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        begin(data)
    (run,) = training.RunStore().list()
    assert run["state"] == "submitting"
    cloud.find = lambda: remote("running")
    assert trainruns.refresh(run["id"])["state"] == "running"


def test_progress_and_a_verified_model(data, cloud):
    run = begin(data)
    run = trainruns.refresh(run["id"])
    assert run["state"] == "running" and run["step"] == 920 and run["checked_at"]
    cloud.inspect, cloud.log = lambda: remote("done"), "no progress line"
    run = trainruns.refresh(run["id"])
    assert (run["state"], run["output_state"], run["output_revision"]) == (
        "done",
        "verified",
        MODEL,
    )
    assert run["step"] == 920 and run["finished_at"]


def test_a_finished_job_without_a_model_is_not_a_success(data, cloud, monkeypatch):
    run = begin(data)
    cloud.inspect, cloud.model = lambda: remote("done"), lambda: None
    assert trainruns.refresh(run["id"])["output_state"] == "pending"  # the Hub may lag
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", -1)
    cloud.model = fails(hfjobs.NoAnswer("offline"))
    assert trainruns.refresh(run["id"])["output_state"] == "pending"
    cloud.model = lambda: None
    assert trainruns.refresh(run["id"])["output_state"] == "missing"


def test_offline_keeps_the_last_known_state(data, cloud):
    run = trainruns.refresh(begin(data)["id"])
    cloud.inspect = fails(hfjobs.NoAnswer("offline"))
    later = trainruns.refresh(run["id"])
    assert later["state"] == "running" and later["checked_at"] == run["checked_at"]
    assert later["check_error"] == "offline"
    cloud.inspect = lambda: remote(None)  # a stage of a newer service
    assert trainruns.refresh(run["id"])["state"] == "running"
    assert trainruns.refresh(run["id"])["check_error"] is None


def test_cancel_reports_what_hugging_face_says(data, cloud):
    run = begin(data)
    cloud.inspect = lambda: remote("cancelled")
    assert trainruns.cancel(run["id"])["state"] == "cancelled"
    assert cloud.cancelled == [(JOB, "me")]
    with pytest.raises(Refused, match="over"):
        trainruns.cancel(run["id"])


def test_cancel_that_lost_the_race_shows_the_real_end(data, cloud, monkeypatch):
    run = begin(data)
    monkeypatch.setattr(hfjobs, "cancel", lambda *a: fails(hfjobs.Rejected("HTTP 400"))())
    cloud.inspect = lambda: remote("done")
    assert trainruns.cancel(run["id"])["state"] == "done"
    other = begin(data)
    cloud.inspect = lambda: remote("running")
    with pytest.raises(hfjobs.Rejected):
        trainruns.cancel(other["id"])


def test_cancel_without_a_known_job_does_not_pretend(data, cloud):
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    run = begin(data)
    with pytest.raises(Refused, match="settings/jobs"):
        trainruns.cancel(run["id"])
    assert not cloud.cancelled


def test_a_changed_local_copy_is_mentioned(data, monkeypatch):
    monkeypatch.setattr(trainruns, "quick_status", lambda path: "local_changes")
    assert trainruns.preview(data, OPTIONS)["local_changes"] is True


@pytest.mark.parametrize("name", ["demo", "x--y..z", "-odd-", "a" * 90, "folder with spaces"])
def test_model_names_are_valid_repositories(name):
    repo = trainruns.output_name("me", name, "0123456789ab")
    assert hub.REPO_ID.fullmatch(repo) and "--" not in repo and ".." not in repo
    assert repo.endswith("-act-0123456789ab")


def lose(data, cloud, monkeypatch):
    """A training that Hugging Face did not answer for and then never listed."""
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    run = begin(data)
    with monkeypatch.context() as m:
        m.setattr(trainruns, "LOOKUP_GAP_S", -1)
        for _ in range(3):
            run = trainruns.refresh(run["id"])
    assert run["state"] == "failed" and run["lost"]
    cloud.submit = lambda: remote()
    return run


def test_a_record_that_cannot_be_read_does_not_free_a_used_approval(data, cloud, monkeypatch):
    approval = trainruns.preview(data, OPTIONS)["approval"]
    first = trainruns.start(data, OPTIONS, approval)
    file = training.RunStore().folder / f"{first['id']}.json"
    kept = file.read_text()
    file.write_text("{")
    with pytest.raises(Refused, match=file.name):
        trainruns.start(data, OPTIONS, approval)
    with pytest.raises(Refused, match=file.name):
        trainruns.preview(data, OPTIONS)
    assert len(cloud.submitted) == 1
    file.write_text(kept)
    assert trainruns.preview(data, OPTIONS)["approval"] != approval


def test_a_lost_training_is_looked_for_again_before_the_next_one(data, cloud, monkeypatch):
    lost = lose(data, cloud, monkeypatch)
    assert "most likely" in lost["message"]
    plan = trainruns.preview(data, OPTIONS)
    assert plan["maybe_running"] == [lost["id"]]  # the user is told before paying again
    cloud.find = lambda: remote("running")
    with pytest.raises(ReviewAgain):  # it did start: that approval was given without knowing it
        trainruns.start(data, OPTIONS, plan["approval"])
    assert len(cloud.submitted) == 1
    assert training.RunStore().get(lost["id"])["state"] == "running"
    assert trainruns.preview(data, OPTIONS)["maybe_running"] == []


def test_no_new_training_while_a_lost_one_cannot_be_looked_for(data, cloud, monkeypatch):
    lost = lose(data, cloud, monkeypatch)
    cloud.find = fails(hfjobs.NoAnswer("offline"))
    with pytest.raises(Refused, match=lost["id"]):
        trainruns.preview(data, OPTIONS)


def test_a_full_disk_after_a_lost_answer_says_that_it_may_be_running(data, cloud, monkeypatch):
    def no_answer():
        full = fails(OSError("no space"))
        monkeypatch.setattr(training.oscompat, "atomic_write_text", lambda *a, **kw: full())
        raise hfjobs.NoAnswer("timeout")

    cloud.submit = no_answer
    with pytest.raises(RuntimeError, match="may be running.*settings/jobs"):
        begin(data)


def test_a_full_disk_does_not_hide_why_a_job_was_refused(data, cloud, monkeypatch):
    def refused():
        full = fails(OSError("no space"))
        monkeypatch.setattr(training.oscompat, "atomic_write_text", lambda *a, **kw: full())
        raise hfjobs.Rejected("not enough credit")

    cloud.submit = refused
    with pytest.raises(hfjobs.Rejected, match="credit"):
        begin(data)


def test_a_late_answer_does_not_turn_progress_back(data, cloud):
    run = trainruns.refresh(begin(data)["id"])
    assert (run["state"], run["step"]) == ("running", 920)
    store = training.RunStore()
    late = store.change(run["id"], state="scheduling", step=300)
    assert (late["state"], late["step"]) == ("running", 920)


def test_a_client_that_is_not_safe_stops_before_anything_is_made(data, cloud, monkeypatch):
    monkeypatch.setattr(hfjobs, "check_client", fails(hfjobs.Rejected("HF_DEBUG is on")))
    with pytest.raises(hfjobs.Rejected, match="HF_DEBUG"):
        trainruns.preview(data, OPTIONS)
    assert not cloud.created and not cloud.submitted

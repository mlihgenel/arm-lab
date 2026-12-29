"""Preview, approval, the one submission and what is learned about it later. HF Jobs is faked."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from armlab import hfjobs, hub, hublogin, training, trainmetrics, trainruns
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


CONFIG = {
    "type": "act",
    "input_features": {
        "observation.state": {"type": "STATE", "shape": [6]},
        "observation.images.front": {"type": "VISUAL", "shape": [3, 480, 640]},
    },
    "output_features": {"action": {"type": "ACTION", "shape": [6]}},
}


STATS = "normalizer.safetensors"  # what both processors name
PROCESSOR = {"steps": [{"registry_name": "rename"}, {"registry_name": "norm", "state_file": STATS}]}
FINISHED_MODEL = hfjobs.MODEL_FILES | {
    "policy_preprocessor.json",
    "policy_postprocessor.json",
    STATS,
}


def checkpoint(step):
    names = [*training.CHECKPOINT_FILES, f"pretrained_model/{STATS}"]
    return frozenset(f"checkpoints/{step:06d}/{name}" for name in names)


def remote(stage="scheduling", message=None, started=None, finished=None):
    url = f"https://huggingface.co/jobs/me/{JOB}"
    return hfjobs.RemoteJob(JOB, url, stage, message, started, finished)


def printed(step, loss="1.500", total=2000, first=1_797_937_000):
    """A line of the log as LeRobot prints it; four steps a second."""
    clock = datetime.fromtimestamp(first + step / 4, UTC).strftime("%Y-%m-%d %H:%M:%S")
    shown = str(step) if step < 1000 else f"{step / 1000:.0f}K"
    bar = f"Training:  9%|#  | {step - 3}/{total} [00:51<00:42,  4.00step/s]"
    return f"\r{bar}INFO {clock} ot_train.py:887 step:{shown} loss:{loss} lr:1.0e-05 l1_loss:0.4"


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
        files=FINISHED_MODEL | checkpoint(2000),
        config=lambda: CONFIG,
        processor=PROCESSOR,
        trained={},  # what differs in the settings that a checkpoint was saved with
        asked=[],  # how many lines of the log
        login_until=None,  # when the token given to the job stops being good for certain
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
    monkeypatch.setattr(hublogin, "valid_until", lambda: c.login_until)
    monkeypatch.setattr(hfjobs, "hardware", flavors)
    monkeypatch.setattr(hfjobs, "check_client", lambda: None)
    monkeypatch.setattr(hfjobs, "dataset_info", lambda repo, revision: c.info)
    monkeypatch.setattr(hfjobs, "create_model", create)
    monkeypatch.setattr(hfjobs, "submit", submit)
    monkeypatch.setattr(hfjobs, "inspect", lambda *a: c.inspect())
    monkeypatch.setattr(hfjobs, "find", lambda *a: c.find())
    monkeypatch.setattr(hfjobs, "cancel", lambda *a: c.cancelled.append(a))

    def model_files(repo, revision=None):
        commit = c.model()
        return (commit, c.files) if commit else (MODEL, frozenset())

    monkeypatch.setattr(hfjobs, "model_files", model_files)

    def model_json(repo, revision, name):
        if name == "config.json":
            return c.config()
        if name.endswith("processor.json"):
            return c.processor
        spec = next(r["spec"] for r in training.RunStore().list() if r["spec"]["output"] == repo)
        data = {"repo_id": spec["dataset"], "revision": spec["revision"]}
        kept = {key: spec[key] for key in ("steps", "batch_size")}
        return {"dataset": data, "policy": {"type": "act"}, **kept, **c.trained}

    monkeypatch.setattr(hfjobs, "model_json", model_json)

    def log_lines(job_id, namespace, lines=None):
        c.asked.append(lines)
        return c.log.split("\n")[-lines if lines else 0 :]

    monkeypatch.setattr(hfjobs, "log_lines", log_lines)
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


def test_training_longer_than_the_sign_in_is_refused(data, cloud):
    """The job sends its model with the login of the start: without it the money is lost."""
    minutes = OPTIONS["minutes"]
    cloud.login_until = time.time() + (minutes + 120) * 60
    approval = trainruns.preview(data, OPTIONS)["approval"]
    cloud.login_until = time.time() + (minutes + 5) * 60  # nothing left for the queue
    for refused in (
        lambda: trainruns.preview(data, OPTIONS),
        lambda: trainruns.start(data, OPTIONS, approval),
    ):
        with pytest.raises(Refused, match="[Ss]ign in again"):
            refused()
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


def test_the_card_of_a_chat_is_in_the_record_before_anything_is_paid_for(data, cloud, monkeypatch):
    seen = []
    submit = hfjobs.submit
    look = lambda **job: seen.extend(training.RunStore().list()) or submit(**job)  # noqa: E731
    monkeypatch.setattr(hfjobs, "submit", look)
    trainruns.start(data, OPTIONS, trainruns.preview(data, OPTIONS)["approval"], card="c1")
    assert [run["card"] for run in seen] == ["c1"]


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
        monkeypatch.setattr(hfjobs, "log_lines", lambda *a: [])
        cloud.inspect = lambda: remote("done")
        assert trainruns.refresh(run["id"])["output_state"] == "verified"
        return []

    monkeypatch.setattr(hfjobs, "log_lines", log_while_another_tab_sees_the_end)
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


def hub_answers(status):
    """The Hub's answer, through the code that tells a refusal from no answer."""
    error = OSError("hub")
    error.response = SimpleNamespace(status_code=status)
    return lambda: hfjobs._ask(fails(error))


@pytest.fixture
def gone(data, cloud, monkeypatch):
    """A training that ended a while ago and whose model the Hub answers 404 for."""
    run = begin(data)
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", -1)
    cloud.inspect, cloud.model = lambda: remote("done"), hub_answers(404)
    cloud.who, cloud.accounts = {"state": "signed_in", "user": "me"}, 0

    def account():
        cloud.accounts += 1
        return cloud.who

    monkeypatch.setattr(hub, "account", account)
    return run["id"]


@pytest.mark.parametrize("user", ["me", "Me"])  # the Hub ignores the case of a name
def test_a_model_deleted_from_the_hub_is_missing(gone, cloud, user):
    cloud.who["user"] = user
    every = training.RunStore().get(gone)["spec"]["log_freq"]
    cloud.log = "\n".join(printed(step) for step in range(every, 2001, every))
    run = trainruns.refresh(gone)
    assert run["output_state"] == "missing" and run["check_error"] is None
    assert not trainruns.needs_refresh(run)  # nothing is left to ask about


@pytest.mark.parametrize(
    "who",
    [
        pytest.param({"state": "signed_in", "user": "you"}, id="another account"),
        pytest.param({"state": "no_login", "user": None}, id="no login"),
        pytest.param({"state": "unreachable", "user": None}, id="offline"),
        pytest.param({"state": "denied", "user": None}, id="denied"),
    ],
)
def test_a_404_for_a_login_that_may_not_see_the_model_leaves_it_open(gone, cloud, who):
    cloud.who = who
    run = trainruns.refresh(gone)
    assert run["output_state"] == "pending" and "may not see it" in run["check_error"]
    assert cloud.accounts == 1
    cloud.who = {"state": "signed_in", "user": "me"}
    cloud.model = lambda: MODEL
    assert trainruns.refresh(gone)["output_state"] == "verified"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503, 408])
def test_only_a_404_can_make_an_unread_model_missing(gone, cloud, status):
    cloud.model = hub_answers(status)
    run = trainruns.refresh(gone)
    assert run["output_state"] == "pending" and run["check_error"]
    assert cloud.accounts == 0


def test_a_timeout_does_not_make_the_model_missing(gone, cloud):
    cloud.model = lambda: hfjobs._ask(fails(TimeoutError()))
    assert trainruns.refresh(gone)["output_state"] == "pending"
    assert cloud.accounts == 0


def test_a_404_right_after_the_end_leaves_the_model_open(gone, cloud, monkeypatch):
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", 120)
    run = trainruns.refresh(gone)
    assert run["output_state"] == "pending" and run["check_error"]
    assert cloud.accounts == 0


def test_a_model_that_can_be_read_needs_no_question_about_the_account(gone, cloud):
    cloud.model = lambda: MODEL
    assert trainruns.refresh(gone)["output_state"] == "verified"
    assert cloud.accounts == 0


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


def history(run):
    return [(p["step"], p["loss"]) for p in trainmetrics.MetricsStore().load(run["id"])]


def test_the_recipe_travels_with_the_job(data, cloud):
    run = begin(data)
    assert json.loads(cloud.submitted[0]["recipe"]) == run["spec"]
    assert run["spec"]["log_freq"] == 50 and run["price"] == "0.006667"


def test_the_loss_is_kept_while_the_training_runs(data, cloud):
    run = begin(data)
    cloud.log = "\n".join(printed(n, f"{4000 / n:.3f}") for n in (50, 100, 150))
    run = trainruns.refresh(run["id"])
    assert history(run) == [(50, 80.0), (100, 40.0), (150, 26.667)]
    # the bar of the last line is a little behind the loss that was printed after it
    assert (run["loss"], run["loss_step"], run["step"]) == (26.667, 150, 150)
    cloud.log += "\n" + printed(200, "9.000")
    trainruns.refresh(run["id"])
    assert len(history(run)) == 4
    assert cloud.asked == [trainruns.LOG_LINES] * 2  # one small question each time


def test_history_is_complete_after_the_panel_was_closed(data, cloud, monkeypatch):
    monkeypatch.setattr(trainruns, "LOG_LINES", 20)
    run, now = begin(data), time.time()
    cloud.log = printed(50)
    trainruns.refresh(run["id"])
    cloud.log = "\n".join(printed(n) for n in range(50, 1601, 50))  # far more than one page
    trainruns.refresh(run["id"])
    assert [step for step, _ in history(run)] == list(range(50, 1601, 50))
    assert cloud.asked == [trainruns.LOG_LINES, trainruns.LOG_LINES, None]
    # a line that cannot be read leaves a hole for good: no reason to ask for everything again
    cloud.log += "\n" + printed(1700)
    for later in (1, 2):
        after = now + later * (trainruns.WHOLE_LOG_GAP_S + 1)
        monkeypatch.setattr(trainruns.time, "time", lambda after=after: after)
        trainruns.refresh(run["id"])
    assert cloud.asked[3:] == [trainruns.LOG_LINES, None, trainruns.LOG_LINES]


def test_the_whole_log_is_read_once_when_the_training_ended(data, cloud):
    run = begin(data)
    cloud.inspect = lambda: remote("done")
    lines = "\n".join(printed(n) for n in range(50, 2001, 50))

    cloud.log, failing = lines, fails(hfjobs.NoAnswer("offline"))
    real, hfjobs.log_lines = hfjobs.log_lines, lambda *a: failing()
    try:
        run = trainruns.refresh(run["id"])
    finally:
        hfjobs.log_lines = real
    assert run["state"] == "done" and run["output_state"] == "verified" and run["history_open"]
    assert trainruns.needs_refresh(run)  # the log may be gone later: ask again
    run = trainruns.refresh(run["id"])
    assert len(history(run)) == 40 and not run["history_open"]
    assert cloud.asked == [trainruns.LOG_LINES, None]
    assert not trainruns.needs_refresh(run)


def test_a_log_that_is_gone_is_not_asked_for_forever(data, cloud, monkeypatch):
    run = begin(data)
    cloud.inspect = lambda: remote("done")
    monkeypatch.setattr(hfjobs, "log_lines", lambda *a: fails(hfjobs.Rejected("404"))())
    run = trainruns.refresh(run["id"])
    assert trainruns.needs_refresh(run) and run["check_error"] is None  # may be "too many requests"
    monkeypatch.setattr(trainruns, "SEARCH_FOR_S", -1)
    assert not trainruns.needs_refresh(trainruns.refresh(run["id"]))


def test_a_failed_log_leaves_everything_else_as_it_is(data, cloud, monkeypatch):
    run = begin(data)
    cloud.log = printed(50)
    trainruns.refresh(run["id"])
    monkeypatch.setattr(hfjobs, "log_lines", lambda *a: fails(hfjobs.NoAnswer("offline"))())
    later = trainruns.refresh(run["id"])
    assert later["state"] == "running" and later["loss"] == 1.5 and history(run) == [(50, 1.5)]


def test_a_history_that_cannot_be_saved_does_not_hide_the_training(data, cloud, monkeypatch):
    run = begin(data)
    cloud.log = printed(50)
    full = fails(OSError("no space"))
    monkeypatch.setattr(trainmetrics.MetricsStore, "add", lambda *a: full())
    assert trainruns.refresh(run["id"])["state"] == "running"


def answers(monkeypatch, *texts):
    """What the log says at each question in turn; an error is raised. Returns the questions."""
    asked, left = [], list(texts)

    def log_lines(job_id, namespace, lines=None):
        asked.append(lines)
        text = left.pop(0)
        if isinstance(text, Exception):
            raise text
        return text

    monkeypatch.setattr(hfjobs, "log_lines", log_lines)
    return asked


def lines_of(*steps):
    return [printed(n) for n in steps]


WHOLE = range(50, 2001, 50)


@pytest.mark.parametrize("whole", [hfjobs.NoAnswer("slow"), lines_of(50, 100, 150), []])
def test_a_whole_log_that_fails_or_is_cut_does_not_hide_the_newest_lines(
    data, cloud, monkeypatch, whole
):
    run, now = begin(data), time.time()
    end = lines_of(1500, 1550, 1600)
    asked = answers(monkeypatch, end, whole, end, end, lines_of(*range(50, 1601, 50)))
    run = trainruns.refresh(run["id"])
    assert (run["step"], run["loss_step"]) == (1600, 1600)
    run = trainruns.refresh(run["id"])
    assert asked == [trainruns.LOG_LINES, None, trainruns.LOG_LINES]  # not at every question
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    trainruns.refresh(run["id"])
    assert asked[3:] == [trainruns.LOG_LINES, None]  # the hole is still known
    assert [step for step, _ in history(run)] == list(range(50, 1601, 50))


def test_a_damaged_history_is_read_again(data, cloud, monkeypatch):
    run = begin(data)
    cloud.log = "\n".join(lines_of(*range(50, 1601, 50)))
    trainruns.refresh(run["id"])
    (file,) = trainmetrics.MetricsStore().folder.glob("*.json")
    file.write_text("{", encoding="utf-8")
    now = time.time()
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    trainruns.refresh(run["id"])
    assert len(history(run)) == 32


@pytest.mark.parametrize("state", ["done", "failed", "cancelled"])
@pytest.mark.parametrize(
    "cut",
    [([], []), (lines_of(1950, 2000), lines_of(50, 100)), (lines_of(*WHOLE[20:]),) * 2],
    ids=["empty", "cut", "twice-the-end"],
)
def test_an_empty_or_cut_log_does_not_close_the_history(data, cloud, monkeypatch, state, cut):
    run, now = begin(data), time.time()
    cloud.inspect = lambda: remote(state)
    whole = lines_of(*WHOLE)
    asked = answers(monkeypatch, *cut, whole[-20:], whole)
    run = trainruns.refresh(run["id"])
    assert run["history_open"] and trainruns.needs_refresh(run)
    assert trainruns.refresh(run["id"])["history_open"] and len(asked) == 2  # not at once
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    run = trainruns.refresh(run["id"])
    assert not run["history_open"] and len(history(run)) == 40


def test_extra_metrics_that_could_not_be_saved_are_read_again(data, cloud, monkeypatch):
    run, now = begin(data), time.time()
    cloud.inspect = lambda: remote("done")
    cloud.log = "\n".join(printed(n) + " grdn:3.0" for n in range(50, 2001, 50))
    with monkeypatch.context() as full:
        full.setattr(
            trainmetrics.MetricsStore, "add_more", lambda *_: (_ for _ in ()).throw(OSError("full"))
        )
        run = trainruns.refresh(run["id"])
    assert len(history(run)) == 40 and run["state"] == "done"  # the paid job is followed as before
    assert run["history_open"] and trainruns.needs_refresh(run)
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    run = trainruns.refresh(run["id"])
    assert not run["history_open"] and trainruns.metrics(run["id"])["has"] == ["grad"]


def test_the_last_lines_may_come_after_the_end(data, cloud, monkeypatch):
    run, now = begin(data), time.time()
    cloud.inspect = lambda: remote("done")
    late = lines_of(*range(50, 1901, 50))
    answers(monkeypatch, *[late[-20:], late] * 3)
    assert trainruns.refresh(run["id"])["history_open"]  # the losses up to 2000 are missing
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    assert trainruns.refresh(run["id"])["history_open"]
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.HISTORY_WAIT_S + 1)
    assert not trainruns.refresh(run["id"])["history_open"]  # there will be no more


@pytest.mark.parametrize("text", [None, "{"])
def test_a_history_lost_after_the_end_is_read_again(data, cloud, monkeypatch, text):
    run, now = begin(data), time.time()
    cloud.inspect = lambda: remote("done")
    cloud.log = "\n".join(lines_of(*WHOLE))
    run = trainruns.refresh(run["id"])
    assert not trainruns.needs_refresh(run)
    (file,) = trainmetrics.MetricsStore().folder.glob("*.json")
    file.unlink() if text is None else file.write_text(text, encoding="utf-8")
    assert trainruns.needs_refresh(run)
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    run = trainruns.refresh(run["id"])
    assert len(history(run)) == 40 and not trainruns.needs_refresh(run)
    file.unlink()
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.SEARCH_FOR_S + 1)
    assert not trainruns.needs_refresh(run)  # the log may be gone by then


def test_a_late_answer_does_not_open_a_complete_history(data, cloud):
    run = begin(data)
    store = training.RunStore()
    store.change(run["id"], state="done", history_open=False)
    assert store.change(run["id"], history_open=True)["history_open"] is False


def test_points_of_something_else_do_not_move_the_training(data, cloud):
    """A damaged or foreign file must never make the record of a paid job wrong."""
    run = begin(data)
    odd = [
        {"step": step, "time": 1_797_937_000.0, "loss": 1.0, "l1": None, "lr": None}
        for step in (50, 77, 7777)
    ]
    trainmetrics.MetricsStore().add(run["id"], odd)
    cloud.log = "\n".join(lines_of(50, 100))
    run = trainruns.refresh(run["id"])
    assert (run["step"], run["loss_step"]) == (100, 100)
    assert [p["step"] for p in trainruns.metrics(run["id"])["points"]] == [50, 100]


def test_a_history_that_was_not_saved_is_not_complete(data, cloud, monkeypatch):
    run = begin(data)
    cloud.inspect = lambda: remote("done")
    cloud.log = "\n".join(lines_of(*WHOLE))
    full = fails(OSError("no space"))
    monkeypatch.setattr(trainmetrics.MetricsStore, "add", lambda *a: full())
    assert trainruns.refresh(run["id"])["history_open"]


def test_a_training_without_a_loss_is_not_asked_about_forever(data, cloud, monkeypatch):
    run, now = begin(data, steps=40), time.time()
    cloud.inspect = lambda: remote("failed")
    cloud.log = "Traceback: out of memory"
    trainruns.refresh(run["id"])
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.WHOLE_LOG_GAP_S + 1)
    assert not trainruns.refresh(run["id"])["history_open"]


@pytest.mark.parametrize("silent", [True, False])
def test_a_training_that_stands_still_has_no_time_left(data, cloud, monkeypatch, silent):
    run, now = watch(data, cloud, monkeypatch)
    if silent:
        cloud.log = ""
    monkeypatch.setattr(trainruns.time, "time", lambda: now + trainruns.ESTIMATE_FOR_S + 60)
    run = trainruns.refresh(run["id"])
    assert trainruns.public(run)["left_s"] is None and run["loss_step"] == 1200


def test_a_damaged_price_limit_is_a_damaged_record(data, cloud):
    run = begin(data)
    store = training.RunStore()
    store.write({**run, "max_usd": "abc"})
    with pytest.raises(KeyError):
        store.get(run["id"])
    store.list()


def test_a_loss_that_is_not_a_number_is_said(data, cloud):
    run = begin(data)
    cloud.log = "\n".join([printed(50), printed(100, "nan"), printed(150, "nan")])
    run = trainruns.refresh(run["id"])
    assert run["loss"] is None and run["loss_step"] == 150
    assert trainruns.public(run)["loss_broken"] is True


def watch(data, cloud, monkeypatch, *, minutes=60, ago=600):
    """A training that started ``ago`` seconds ago and is seen now, at step 1200 of 2000."""
    now = time.time()
    run = begin(data, minutes=minutes)
    cloud.inspect = lambda: remote("running", started=now - ago)
    cloud.log = "\n".join(printed(n) for n in range(800, 1201, 50))
    return trainruns.refresh(run["id"]), now


def test_the_time_that_is_left_is_an_estimate_from_the_last_steps(data, cloud, monkeypatch):
    run, now = watch(data, cloud, monkeypatch)
    shown = trainruns.public(run)
    assert shown["left_s"] == pytest.approx(803 / 4, abs=2)  # four steps a second, from step 1197
    assert shown["elapsed_s"] == pytest.approx(600, abs=5) and shown["late"] is False
    assert shown["cost"] == "0.07"  # 10 to 11 minutes, begun ones count
    monkeypatch.setattr(trainruns.time, "time", lambda: now + 60)
    assert trainruns.public(run)["left_s"] == pytest.approx(803 / 4 - 60, abs=5)


@pytest.mark.parametrize("jump", [-3600, trainruns.ESTIMATE_FOR_S + 60])
def test_an_old_estimate_is_not_shown(data, cloud, monkeypatch, jump):
    run, now = watch(data, cloud, monkeypatch)
    monkeypatch.setattr(trainruns.time, "time", lambda: now + jump)
    shown = trainruns.public(run)
    assert shown["left_s"] is None and shown["late"] is False
    assert shown["elapsed_s"] is None or shown["elapsed_s"] >= 0


def test_a_training_that_will_not_make_its_time_limit(data, cloud, monkeypatch):
    run, _ = watch(data, cloud, monkeypatch, minutes=12)
    assert trainruns.public(run)["late"] is True


def test_the_cost_never_shows_more_than_the_limit(data, cloud):
    run = begin(data)
    now = time.time()
    cloud.inspect = lambda: remote("done", started=now - 9000, finished=now - 100)
    shown = trainruns.public(trainruns.refresh(run["id"]))
    assert shown["elapsed_s"] == pytest.approx(8900, abs=5) and shown["cost"] == shown["max_usd"]
    assert shown["left_s"] is None


def test_what_is_not_known_is_not_shown(data, cloud):
    """A cancelled job has no time of its end; a record of an earlier version no price."""
    run = begin(data)
    cloud.inspect = lambda: remote("cancelled", started=time.time() - 60)
    shown = trainruns.public(trainruns.refresh(run["id"]))
    assert shown["elapsed_s"] is shown["cost"] is shown["left_s"] is None


def test_the_points_of_a_chart(data, cloud):
    run = begin(data)
    cloud.log = "\n".join(printed(n) for n in range(50, 1601, 50))
    trainruns.refresh(run["id"])
    chart = trainruns.metrics(run["id"], limit=10)
    assert len(chart["points"]) <= 10 and chart["points"][-1]["step"] == 1600
    assert chart["spacing"] == 50 * 4 and chart["steps"] == 2000 and chart["first"] == 0
    assert chart["bad"] == 0
    with pytest.raises(KeyError):
        trainruns.metrics("0123456789ab")


def test_metrics_returns_aligned_more_and_has_and_keeps_old_runs_working(data, cloud):
    run = begin(data)
    cloud.log = "\n".join(
        printed(n) + f" grdn:{100.0 / n:.3f} epch:{n / 2000:.2f} smp/s:31 data_s:0.004 step_s:0.245"
        for n in range(50, 1601, 50)
    )
    trainruns.refresh(run["id"])
    chart = trainruns.metrics(run["id"], limit=10)
    assert [m["step"] for m in chart["more"]] == [p["step"] for p in chart["points"]]
    assert chart["has"] == ["grad", "epoch", "rate", "data_s", "step_s"]
    assert "mem_gb" not in chart["has"]
    assert all(m["mem_gb"] is None for m in chart["more"])

    # Removing .more.json simulates a run saved by an older version: loss stays, more is empty.
    more_file = trainmetrics.MetricsStore().folder / f"{run['id']}.more.json"
    more_file.unlink()
    old_chart = trainruns.metrics(run["id"], limit=10)
    assert old_chart["points"] == chart["points"]
    assert old_chart["more"] == []
    assert old_chart["has"] == []

    # Corrupt .more.json leaves loss curve intact.
    more_file.write_text("{corrupt", encoding="utf-8")
    damaged = trainruns.metrics(run["id"], limit=10)
    assert damaged["points"] == chart["points"]
    assert damaged["more"] == []
    assert damaged["has"] == []


def test_resumed_run_metrics_continue_from_base_step(data, cloud):
    old = finished(data, cloud)
    cloud.inspect = lambda: remote("running")
    run = follow(None, old)
    cloud.log = "\n".join(
        (
            f"Training:  10%|#         | {step - 2000}/2000 [00:10<01:30, 3.50step/s]"
            f"INFO 2026-12-24 12:00:{i:02d} ot_train.py:887 step:{trainmetrics._label(step)} "
            f"loss:1.200 lr:1.0e-05 l1_loss:0.35 grdn:{40 - i}.0 epch:{1.0 + i * 0.05:.2f} "
            f"smp/s:31 data_s:0.004 step_s:0.245 mem_gb:2.10"
        )
        for i, step in enumerate((2050, 2100, 2150), start=1)
    )
    trainruns.refresh(run["id"])
    chart = trainruns.metrics(run["id"])
    assert chart["first"] == 2000 and chart["steps"] == 4000
    assert [m["step"] for m in chart["more"]] == [2050, 2100, 2150]
    assert [m["step"] for m in chart["more"]] == [p["step"] for p in chart["points"]]
    assert [m["epoch"] for m in chart["more"]] == [1.05, 1.10, 1.15]
    assert chart["has"] == list(trainmetrics.MORE_KEYS)


OTHER = "0a1b2c3d4e5f"


def elsewhere(run_id=OTHER, stage="done", recipe=None, **changes):
    """A training that another computer started, as Hugging Face lists it."""
    if recipe is None:
        output = f"me/cups-act-{run_id}"
        spec = training.TrainSpec(
            dataset="me/cups", revision=COMMIT, output=output, steps=2000, log_freq=50
        )
        recipe = spec.model_dump_json()
    values = dict(
        run_id=run_id,
        recipe=recipe,
        flavor="t4-small",
        minutes=60,
        created_unix=1_797_936_000.0,
        job=remote(stage, started=1_797_936_010.0, finished=1_797_936_610.0),
    )
    return hfjobs.Training(**{**values, **changes})


def test_a_training_of_another_computer_appears_once(data, cloud, monkeypatch):
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [elsewhere(), elsewhere()])
    assert trainruns.discover() == 0
    assert trainruns.discover() == 0
    (run,) = training.RunStore().list()
    assert run["imported"] and run["job_id"] == JOB and run["account"] == "me"
    assert (run["dataset"], run["state"], run["minutes"]) == ("cups", "done", 60)
    assert datetime.fromisoformat(run["created_at"]).timestamp() == 1_797_936_000
    cloud.log = "\n".join(lines_of(*WHOLE))
    shown = trainruns.public(trainruns.refresh(run["id"]))
    assert shown["output_state"] == "verified" and shown["loss_step"] == 2000
    assert shown["elapsed_s"] == 600
    assert shown["cost"] is shown["max_usd"] is None  # its price is not known here
    assert not shown["open"]


def test_an_existing_record_is_never_changed(data, cloud, monkeypatch):
    run = begin(data)
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [elsewhere(run["id"])])
    trainruns.discover()
    assert training.RunStore().get(run["id"]) == run
    # nor one that cannot be read: a paid job may be behind it
    file = training.RunStore().folder / f"{run['id']}.json"
    file.write_text("{")
    trainruns.discover()
    assert file.read_text() == "{"


NEWER = json.dumps({"steps": 5, "something": "new"})


@pytest.mark.parametrize(
    "changes",
    [
        {"recipe": NEWER},
        {"recipe": "{"},
        {"recipe": "[" * 100_000},
        {"run_id": "../../x", "recipe": elsewhere().recipe},
        {"minutes": None},
        {"job": remote(None)},
    ],
    ids=["newer", "cut", "deep", "path", "minutes", "stage"],
)
def test_a_recipe_that_cannot_be_read_is_counted_not_shown(data, monkeypatch, changes):
    odd = elsewhere(**{"run_id": "e" * 12, **changes})
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [odd, elsewhere()])
    assert trainruns.discover() == 1
    assert [run["id"] for run in training.RunStore().list()] == [OTHER]


def test_a_model_of_another_account_is_not_taken_over(data, monkeypatch):
    spec = json.loads(elsewhere().recipe)
    foreign = elsewhere(recipe=json.dumps({**spec, "output": "you/cups-act-x"}))
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [foreign])
    assert trainruns.discover() == 1 and training.RunStore().list() == []


def test_a_recipe_that_names_the_model_of_another_training_is_not_taken(data, monkeypatch):
    spec = json.loads(elsewhere().recipe)
    odd = elsewhere(recipe=json.dumps({**spec, "output": "me/another-model"}))
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [odd])
    assert trainruns.discover() == 1 and training.RunStore().list() == []


def test_two_processes_discover_at_once(data, monkeypatch):
    many = [elsewhere(f"{n:012x}") for n in range(20)]
    monkeypatch.setattr(hfjobs, "trainings", lambda account: many)
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: trainruns.discover(), range(4))) == [0] * 4
    assert len(training.RunStore().list()) == 20 and not training.RunStore().unreadable()


def test_nothing_is_discovered_without_a_login(data, cloud, monkeypatch):
    monkeypatch.setattr(hub, "account", lambda: {"state": "signed_out"})
    monkeypatch.setattr(hfjobs, "trainings", fails(AssertionError("asked")))
    with pytest.raises(Refused):
        trainruns.discover()


def test_a_training_of_another_computer_does_not_free_or_block_a_start(data, cloud, monkeypatch):
    lost = elsewhere(stage="running")
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [lost])
    trainruns.discover()
    begin(data)
    assert len(cloud.submitted) == 1


MORE = {**OPTIONS, "steps": 4000}


def finished(data, cloud, stage="done"):
    """A training of 2000 steps that is over."""
    run = begin(data)
    cloud.inspect = lambda: remote(stage)
    cloud.log = "\n".join(lines_of(*WHOLE))
    run = trainruns.refresh(run["id"])
    cloud.submitted.clear()
    cloud.created.clear()
    return run


def follow(path, old, options=MORE):
    approval = trainruns.preview(path, options, parent=old["id"])["approval"]
    return trainruns.start(path, options, approval, parent=old["id"])


def test_a_finished_training_goes_on_in_a_new_model(data, cloud):
    old = finished(data, cloud)
    plan = trainruns.preview(None, MORE, parent=old["id"])
    assert (plan["start"], plan["base_step"], plan["steps"]) == ("resume", 2000, 4000)
    assert (plan["parent"], plan["parent_model"]) == (old["id"], old["spec"]["output"])
    assert plan["revision"] == old["spec"]["revision"] and not plan["local_changes"]
    run = follow(None, old)
    (job,) = cloud.submitted
    spec = run["spec"]
    assert spec["output"] == cloud.created[0] != old["spec"]["output"]
    assert (spec["parent"], spec["parent_revision"]) == (old["spec"]["output"], MODEL)
    assert f"--config_path={old['spec']['output']}" in job["command"]
    assert run["dataset"] == old["dataset"] and json.loads(job["recipe"]) == spec


def test_resume_without_the_local_dataset(data, cloud):
    old = finished(data, cloud)
    (data / "meta" / "armlab.json").unlink()
    assert follow(None, old)["spec"]["dataset"] == "me/demo"


def test_a_continued_training_keeps_the_batch_size(data, cloud):
    options = {**OPTIONS, "batch_size": 4}
    cloud.model = lambda: MODEL
    run = trainruns.start(data, options, trainruns.preview(data, options)["approval"])
    cloud.inspect = lambda: remote("done")
    trainruns.refresh(run["id"])
    assert trainruns.preview(None, MORE, parent=run["id"])["batch_size"] == 4
    with pytest.raises(ValueError, match="batch_size"):
        trainruns.preview(None, {**MORE, "batch_size": 8}, parent=run["id"])


@pytest.mark.parametrize("stage", ["failed", "cancelled"])
def test_a_training_that_was_cut_off_goes_on_from_its_last_checkpoint(data, cloud, stage):
    cloud.files = checkpoint(500) | checkpoint(1000)
    old = finished(data, cloud, stage)
    assert trainruns.preview(None, OPTIONS, parent=old["id"])["base_step"] == 1000


def test_incomplete_latest_checkpoint_is_refused(data, cloud):
    old = finished(data, cloud)
    lost = "checkpoints/003000/training_state/optimizer_state.safetensors"
    cloud.files |= checkpoint(3000) - {lost}
    with pytest.raises(Refused, match="not complete"):
        trainruns.preview(None, MORE, parent=old["id"])
    cloud.files = FINISHED_MODEL
    with pytest.raises(Refused, match="no checkpoint"):
        trainruns.preview(None, MORE, parent=old["id"])
    assert not cloud.created and not cloud.submitted


@pytest.mark.parametrize("name", [STATS, "policy_preprocessor.json", "policy_postprocessor.json"])
def test_a_model_without_its_statistics_is_refused_before_paying(data, cloud, name):
    """LeRobot stops at the missing file, on a machine that is paid for."""
    old = finished(data, cloud)
    cloud.files -= {name, f"checkpoints/002000/pretrained_model/{name}"}
    for path in (None, data):
        with pytest.raises(Refused, match=name):
            trainruns.preview(path, MORE, parent=old["id"])
    assert not cloud.created and not cloud.submitted


@pytest.mark.parametrize("processor", [{"steps": "x"}, {"steps": [{"state_file": STATS}]}])
def test_a_processor_that_cannot_be_read_is_refused(data, cloud, processor):
    old = finished(data, cloud)
    cloud.processor = processor
    for path in (None, data):
        with pytest.raises(Refused, match="policy_preprocessor.json"):
            trainruns.preview(path, MORE, parent=old["id"])


def test_resume_checks_the_root_settings_lerobot_reads_first(data, cloud, monkeypatch):
    old = finished(data, cloud)
    read = hfjobs.model_json

    def model_json(repo, revision, name):
        config = read(repo, revision, name)
        return (
            {**config, "policy": {"type": "diffusion"}} if name == "train_config.json" else config
        )

    monkeypatch.setattr(hfjobs, "model_json", model_json)
    with pytest.raises(Refused, match="policy"):
        trainruns.preview(None, MORE, parent=old["id"])
    assert not cloud.created and not cloud.submitted


@pytest.mark.parametrize(
    "trained",
    [
        {"dataset": {"repo_id": "me/else", "revision": COMMIT}},
        {"dataset": {"repo_id": "me/demo", "revision": "e" * 40}},
        {"dataset": None},
        {"policy": {"type": "diffusion"}},
        {"batch_size": 16},
        {"steps": 1000},
    ],
    ids=["data", "revision", "nothing", "policy", "batch", "steps"],
)
def test_a_checkpoint_of_another_training_is_not_continued(data, cloud, trained):
    """The recipe may come from another computer, and the repository can be written to."""
    old = finished(data, cloud)
    cloud.trained = trained
    with pytest.raises(Refused, match="another training"):
        trainruns.preview(None, MORE, parent=old["id"])
    assert not cloud.created and not cloud.submitted


def test_discovery_skips_a_seed_lerobot_cannot_use(data, monkeypatch):
    recipe = json.loads(elsewhere().recipe)
    odd = elsewhere(recipe=json.dumps({**recipe, "seed": 2**32}))
    monkeypatch.setattr(hfjobs, "trainings", lambda account: [odd])
    assert trainruns.discover() == 1
    assert not training.RunStore().list()


def test_an_already_imported_bad_seed_blocks_only_its_resume(data, cloud):
    old = finished(data, cloud)
    store = training.RunStore()
    store.change(old["id"], spec={**old["spec"], "seed": 2**32}, imported=True)
    assert not store.unreadable()
    with pytest.raises(Refused, match="seed"):
        trainruns.preview(None, MORE, parent=old["id"])
    assert not cloud.created and not cloud.submitted


def test_a_continued_training_keeps_the_seed(data, cloud):
    old = finished(data, cloud)
    training.RunStore().change(old["id"], spec={**old["spec"], "seed": 42})
    follow(None, old)
    assert "--seed=42" in cloud.submitted[0]["command"]


@pytest.mark.parametrize("steps", [1000, 2000])
def test_steps_must_exceed_the_checkpoint(data, cloud, steps):
    old = finished(data, cloud)
    with pytest.raises(ValueError, match="2000"):
        trainruns.preview(None, {**OPTIONS, "steps": steps}, parent=old["id"])


def test_a_running_training_is_not_continued(data, cloud):
    old = begin(data)
    cloud.inspect = lambda: remote("running")
    for path in (None, data):
        with pytest.raises(Refused, match="still running|not over"):
            trainruns.preview(path, MORE, parent=old["id"])


def test_other_data_starts_from_the_finished_model(data, cloud):
    old = finished(data, cloud)
    record(data, repo_id="me/other", revision="d" * 40)
    plan = trainruns.preview(data, OPTIONS, parent=old["id"])
    assert (plan["start"], plan["base_step"], plan["dataset"]) == ("finetune", 0, "me/other")
    run = follow(data, old, OPTIONS)
    command = cloud.submitted[0]["command"]
    assert f"--policy.path={old['spec']['output']}" in command
    assert f"--policy.pretrained_revision={MODEL}" in command
    assert run["spec"]["output"] == cloud.created[0] != old["spec"]["output"]


def test_other_cameras_are_refused_before_paying(data, cloud):
    old = finished(data, cloud)
    camera = {**INFO["features"]["observation.images.front"], "shape": [720, 1280, 3]}
    cloud.info = {**INFO, "features": {**INFO["features"], "observation.images.front": camera}}
    with pytest.raises(Refused, match="1280x720"):
        trainruns.preview(data, OPTIONS, parent=old["id"])
    assert not cloud.created and not cloud.submitted


def test_a_model_that_is_not_finished_or_gone_is_no_start(data, cloud):
    old = finished(data, cloud)
    cloud.config = fails(hfjobs.Rejected("gone"))
    with pytest.raises(hfjobs.JobsError):
        trainruns.preview(data, OPTIONS, parent=old["id"])


def test_a_training_without_a_finished_model_gives_no_start(data, cloud, monkeypatch):
    cloud.files = checkpoint(1000)
    old = finished(data, cloud, "failed")
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", -1)
    with pytest.raises(Refused, match="no finished model"):
        trainruns.preview(data, OPTIONS, parent=old["id"])


@pytest.mark.parametrize("what", ["commit", "checkpoint", "kind", "parent"])
def test_an_approval_is_only_for_the_model_that_was_shown(data, cloud, what):
    old = finished(data, cloud)
    path, parent = None, old["id"]
    approval = trainruns.preview(path, MORE, parent=parent)["approval"]
    if what == "commit":
        cloud.model = lambda: "e" * 40
    elif what == "checkpoint":
        cloud.files |= checkpoint(3000)
    elif what == "kind":
        path = data
    else:
        path, parent = data, None
    with pytest.raises(ReviewAgain):
        trainruns.start(path, MORE, approval, parent=parent)
    assert not cloud.created and not cloud.submitted


def test_a_second_click_does_not_continue_twice(data, cloud):
    old = finished(data, cloud)
    approval = trainruns.preview(None, MORE, parent=old["id"])["approval"]
    trainruns.start(None, MORE, approval, parent=old["id"])
    with pytest.raises(ReviewAgain):
        trainruns.start(None, MORE, approval, parent=old["id"])
    assert len(cloud.submitted) == 1


def test_the_limit_and_a_lost_answer_hold_for_a_continued_training(data, cloud):
    old = finished(data, cloud)
    with pytest.raises(Refused, match="limit"):
        trainruns.preview(None, {**MORE, "minutes": 1440}, parent=old["id"])
    cloud.submit = fails(hfjobs.NoAnswer("timeout"))
    cloud.find = lambda: remote("running")
    run = follow(None, old)
    assert run["state"] == "running" and len(cloud.submitted) == 1


def test_the_training_of_another_account_is_not_continued(data, cloud):
    old = finished(data, cloud)
    cloud.user = "you"
    with pytest.raises(Refused, match="account"):
        trainruns.preview(None, MORE, parent=old["id"])


def test_neither_data_nor_a_training_is_nothing_to_do(data):
    with pytest.raises(ValueError):
        trainruns.preview(None, OPTIONS)
    with pytest.raises(KeyError):
        trainruns.preview(None, OPTIONS, parent="f" * 12)


def test_a_continued_training_counts_from_its_checkpoint(data, cloud, monkeypatch):
    run = follow(None, finished(data, cloud))
    every = run["spec"]["log_freq"]
    steps = list(range(2000 + every, 4001, every))

    def line(step):  # its bar starts at zero and ends at what is left
        return printed(step, total=4000).replace(f"{step - 3}/4000", f"{step - 2003}/2000")

    cloud.log = "\n".join(line(s) for s in steps[:10])
    cloud.inspect = lambda: remote("running")
    shown = trainruns.refresh(run["id"])
    assert shown["loss_step"] == shown["read_to"] == steps[9]
    assert trainruns.metrics(run["id"])["first"] == 2000
    cloud.log = "\n".join(line(s) for s in steps)
    cloud.inspect = lambda: remote("done")
    shown = trainruns.refresh(run["id"])
    assert shown["loss_step"] == 4000 and not shown["history_open"]
    assert len(trainruns.metrics(run["id"])["points"]) == len(steps)


def test_a_rest_without_a_loss_closes_its_history(data, cloud):
    cloud.files = FINISHED_MODEL | checkpoint(2010)
    run = follow(None, finished(data, cloud), {**MORE, "steps": 2040})
    cloud.log = "Training: 100%|##| 30/30 [00:51<00:00,  4.00step/s]"
    cloud.inspect = lambda: remote("done")
    assert not trainruns.refresh(run["id"])["history_open"]


def test_a_cut_off_training_remembers_its_checkpoint(data, cloud, monkeypatch):
    cloud.files = checkpoint(1000)
    run = finished(data, cloud, "failed")
    monkeypatch.setattr(trainruns, "MODEL_WAIT_S", -1)
    run = trainruns.refresh(run["id"])
    assert (run["output_state"], run["checkpoint_step"]) == ("missing", 1000)


def test_what_the_hub_holds_of_a_model(data, cloud):
    old = finished(data, cloud)
    known = {"id": old["id"], "commit": MODEL, "finished": True}
    assert trainruns.model(old["id"]) == {**known, "checkpoint_step": 2000}
    cloud.files = checkpoint(1000) - {"checkpoints/001000/training_state/rng_state.safetensors"}
    changed = {**known, "finished": False, "checkpoint_step": None}
    assert trainruns.model(old["id"]) == changed
    cloud.model = fails(hfjobs.Rejected("gone"))
    with pytest.raises(hfjobs.Rejected):
        trainruns.model(old["id"])

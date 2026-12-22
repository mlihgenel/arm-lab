"""HF Jobs with the Hub client faked: nothing here can reach the network or start a paid job."""

from __future__ import annotations

import inspect
import sys
import time
from decimal import Decimal
from types import ModuleType, SimpleNamespace

import pytest

from armlab import hfjobs, hub

SECRET = "hf_secret123456789"


def http_error(status):
    error = OSError(f"refused with {SECRET}")
    error.response = SimpleNamespace(status_code=status)
    return error


def job(**changes):
    values = dict(
        id="6b2a577eb24e6835cb5f5c14",
        url="https://huggingface.co/jobs/me/6b2a577eb24e6835cb5f5c14",
        environment={"ARMLAB_RUN_ID": "0123456789ab"},
        status=SimpleNamespace(stage="RUNNING", message=None),
    )
    return SimpleNamespace(**{**values, **changes})


def row(**changes):
    """A job as the service itself describes it."""
    values = dict(
        id="6b2a577eb24e6835cb5f5c14",
        environment={"ARMLAB_RUN_ID": "0123456789ab", "ARMLAB_RECIPE": "{}"},
        createdAt="2026-12-22T11:20:47.952Z",
        startedAt="2026-12-22T11:20:51.418Z",
        status={"stage": "RUNNING", "message": None, "failureCount": 0},
    )
    return {**values, **changes}


@pytest.fixture
def hf(monkeypatch):
    """A `huggingface_hub` of our own, so the tests also run where the real one is missing."""
    state = SimpleNamespace(calls=[], error=None, jobs=[job()], logs=["a\n", "b\n"], price=[])
    state.rows = [row()]

    def record(name, result):
        def call(self, **kwargs):
            state.calls.append((name, kwargs))
            if state.error:
                raise state.error
            return result()

        return call

    class HfApi:
        run_job = record("run_job", lambda: state.jobs[0])
        cancel_job = record("cancel_job", lambda: None)

        def fetch_job_logs(self, *, job_id, namespace=None, follow=False, tail=None):
            state.calls.append(("logs", dict(follow=follow, tail=tail)))
            return iter(state.logs)

    class Response:
        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            if state.error:
                raise state.error

        def json(self):
            if self.url.endswith("/api/jobs/hardware"):
                return state.price
            assert self.url.startswith("https://huggingface.co/api/jobs/me/")
            state.calls.append(("inspect", self.url.rsplit("/", 1)[1]))
            return state.rows[0]

    def paginate(path, params, headers):
        assert path == "https://huggingface.co/api/jobs/me"
        if state.error:
            raise state.error
        yield from state.rows

    module, utils = ModuleType("huggingface_hub"), ModuleType("huggingface_hub.utils")
    module.HfApi, module.get_token = HfApi, lambda: SECRET
    module.constants = SimpleNamespace(HF_DEBUG=False, ENDPOINT="https://huggingface.co")
    utils.build_hf_headers = lambda **kw: {}
    utils.get_session = lambda: SimpleNamespace(get=lambda url, **kw: Response(url))
    module.utils = utils
    pages = ModuleType("huggingface_hub.utils._pagination")
    pages.paginate = paginate
    monkeypatch.setitem(sys.modules, "huggingface_hub", module)
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils", utils)
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils._pagination", pages)
    state.api = HfApi
    return state


def flavor(**changes):
    values = dict(
        name="t4-small",
        prettyName="Nvidia T4 - small",
        accelerator=dict(type="gpu", model="T4", quantity="1", vram="16 GB"),
        unitCostMicroUSD=6667,
        unitLabel="minute",
        availability="available",
    )
    return {**values, **changes}


def test_hardware_lists_single_gpus_with_a_usable_price(hf):
    hf.price = [
        flavor(),
        flavor(name="cpu-basic", accelerator=None),
        flavor(name="a10g-largex2", accelerator=dict(type="gpu", model="A10G", quantity="2")),
        flavor(name="hourly", unitLabel="hour"),
        flavor(name="free", unitCostMicroUSD=0),
        flavor(name="text", unitCostMicroUSD="6667"),
        flavor(name="bad name; rm"),
        flavor(name="noprice", unitCostMicroUSD=None),
        "nonsense",
    ]
    assert [f.name for f in hfjobs.hardware()] == ["t4-small"]
    only = hfjobs.hardware()[0]
    assert only.usd_per_minute == Decimal("0.006667") and only.gpu == "T4" and only.vram == "16 GB"


@pytest.mark.parametrize("broken", ["error", "shape"])
def test_no_price_list_is_an_error_not_an_empty_list(hf, broken):
    if broken == "error":
        hf.error = http_error(500)
    else:
        hf.price = {"error": "x"}
    with pytest.raises(hfjobs.JobsError, match="price"):
        hfjobs.hardware()


def submit(**changes):
    values = dict(
        run_id="0123456789ab",
        image="img:1",
        command=["true"],
        flavor="t4-small",
        minutes=20,
        namespace="me",
        recipe='{"steps": 1}',
    )
    return hfjobs.submit(**{**values, **changes})


def test_a_job_is_sent_once_with_the_login_only_as_a_secret(hf):
    remote = submit()
    assert remote.id == job().id and remote.stage == "running"
    ((name, sent),) = hf.calls
    assert name == "run_job"
    # one login for the request and for the job, even if it changes in between
    assert sent.pop("secrets") == {"HF_TOKEN": SECRET} and sent.pop("token") == SECRET
    assert (
        sent["env"] == {"ARMLAB_RUN_ID": "0123456789ab", "ARMLAB_RECIPE": '{"steps": 1}'}
        and sent["timeout"] == 1200
    )
    assert SECRET not in str(sent) and SECRET not in repr(remote)


@pytest.mark.parametrize(
    ("status", "word"), [(402, "credit"), (401, "permission"), (403, "permission"), (400, "400")]
)
def test_a_refusal_means_no_job_was_started(hf, status, word):
    hf.error = http_error(status)
    with pytest.raises(hfjobs.Rejected, match=word) as error:
        submit()
    assert SECRET not in str(error.value) and len(hf.calls) == 1


@pytest.mark.parametrize("error", [http_error(500), http_error(408), TimeoutError(), OSError("x")])
def test_no_clear_answer_is_not_a_refusal(hf, error):
    hf.error = error
    with pytest.raises(hfjobs.NoAnswer):
        submit()
    assert len(hf.calls) == 1  # never sent again


def test_only_a_404_says_that_it_is_not_there(hf):
    hf.error = http_error(404)
    with pytest.raises(hfjobs.NotFound, match="or this login may not see it"):
        submit()
    for status in (400, 401, 402, 403, 409, 429):
        hf.error = http_error(status)
        with pytest.raises(hfjobs.Rejected) as error:
            submit()
        assert not isinstance(error.value, hfjobs.NotFound), status


def test_an_answer_that_cannot_be_read_is_no_answer(hf):
    hf.jobs = [job(id="../../x")]
    with pytest.raises(hfjobs.NoAnswer):
        submit()


def test_a_hanging_submission_is_given_up_as_no_answer(hf, monkeypatch):
    monkeypatch.setattr(hfjobs, "SUBMIT_TIMEOUT_S", 0.05)
    monkeypatch.setattr(hf.api, "run_job", lambda self, **kw: time.sleep(0.5))
    with pytest.raises(hfjobs.NoAnswer):
        submit()


def test_without_a_login_nothing_is_sent(hf, monkeypatch):
    monkeypatch.setattr(sys.modules["huggingface_hub"], "get_token", lambda: None)
    with pytest.raises(hfjobs.Rejected, match="log"):
        submit()
    assert hf.calls == []


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("SCHEDULING", "scheduling"),
        ("RUNNING", "running"),
        ("COMPLETED", "done"),
        ("CANCELED", "cancelled"),
        ("ERROR", "failed"),
        ("DELETED", "failed"),
        (SimpleNamespace(value="RUNNING"), "running"),
        ("SOMETHING_NEW", None),
    ],
)
def test_stages(hf, stage, expected):
    hf.jobs = [job(status=SimpleNamespace(stage=stage, message="why"))]
    remote = submit()
    assert remote.stage == expected and remote.message == "why"
    if isinstance(stage, str):
        hf.rows = [row(status={"stage": stage, "message": "why"})]
        remote = hfjobs.inspect("6b2a577eb24e6835cb5f5c14", "me")
        assert remote.stage == expected and remote.message == "why"


def test_a_lost_job_is_found_by_its_run_id(hf):
    """On every page: "not on the first one" is not "there is no such job"."""
    hf.rows = [row(id="1" * 24, environment=None), row(id="2" * 24, environment={}), row()]
    found = hfjobs.find("0123456789ab", "me")
    assert found.id == row()["id"] and found.stage == "running"
    assert hfjobs.find("ffffffffffff", "me") is None
    hf.rows = ["error"]  # not a list of jobs: says nothing about ours
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs.find("ffffffffffff", "me")
    hf.error = OSError("offline")
    with pytest.raises(hfjobs.NoAnswer):  # offline is not "there is no such job"
        hfjobs.find("0123456789ab", "me")


@pytest.mark.parametrize("wrong", [{"owner": {"name": "someone"}}, {"environment": "x"}])
def test_a_row_that_contradicts_itself_says_nothing_about_a_paid_job(hf, wrong):
    """Taking it for ours, or ours for lost, could let a second job be paid for."""
    hf.rows = [row(**wrong)]
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs.find("0123456789ab", "me")
    hf.rows = [row(owner={"name": "Me"})]
    assert hfjobs.find("0123456789ab", "me").id == row()["id"]


def test_the_trainings_of_an_account_come_with_their_recipe(hf):
    recipe = {"ARMLAB_RUN_ID": "0123456789ab", "ARMLAB_RECIPE": "{}"}
    old = row(id="1" * 24, environment={"ARMLAB_RUN_ID": "0" * 12})  # from before it was sent
    hf.rows = [row(flavor="t4-small", timeout=600), row(environment={"A": "b"}), old]
    (found,) = hfjobs.trainings("me")
    assert (found.run_id, found.recipe) == (recipe["ARMLAB_RUN_ID"], recipe["ARMLAB_RECIPE"])
    assert (found.flavor, found.minutes, found.job.stage) == ("t4-small", 10, "running")
    assert found.created_unix == pytest.approx(1797938447.952)
    hf.rows = [row(flavor=5, timeout="x", createdAt=None)]
    (found,) = hfjobs.trainings("me")
    assert (found.flavor, found.minutes, found.created_unix) == ("", None, None)
    hf.rows = [row(flavor=SECRET)]
    assert hfjobs.trainings("me")[0].flavor == ""


def test_one_odd_row_does_not_hide_the_other_trainings(hf):
    hf.rows = [row(id="../x", flavor="t4-small", timeout=600), row(flavor="t4-small", timeout=600)]
    odd, good = hfjobs.trainings("me")
    assert odd.job.stage is None and good.job.id == row()["id"]


def test_a_link_that_is_not_the_job_page_is_dropped(hf):
    hf.jobs = [job(url="https://evil.example/jobs/me/x")]
    assert submit().url is None
    assert hfjobs.inspect(row()["id"], "me").url == job().url


def test_when_a_job_started_and_ended(hf):
    remote = hfjobs.inspect(row()["id"], "me")
    assert remote.started_unix == pytest.approx(1797938451.418)
    # a cancelled job has no time of its end, a waiting one none of its start
    assert remote.finished_unix is None
    hf.rows = [row(startedAt=None, finishedAt="2026-12-22T11:22:55.970Z")]
    remote = hfjobs.inspect(row()["id"], "me")
    assert remote.started_unix is None
    assert remote.finished_unix == pytest.approx(1797938575.970)


@pytest.mark.parametrize("time", ["yesterday", 5, "", "2026-13-45T00:00:00Z", {}])
def test_a_time_that_cannot_be_read_is_not_known(hf, time):
    hf.rows = [row(startedAt=time)]
    assert hfjobs.inspect(row()["id"], "me").started_unix is None


@pytest.mark.parametrize("answer", [[], "x", {}, {"id": "../x"}, row(id="1" * 24)])
def test_an_answer_about_something_else_is_no_answer(hf, answer):
    hf.rows = [answer]
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs.inspect(row()["id"], "me")


def test_the_log_is_masked_and_short(hf):
    hf.logs = [f"line {n}\n" for n in range(50)] + [f"token {SECRET}\n"]
    text = hfjobs.log_tail("6b2a577eb24e6835cb5f5c14", "me", 10)
    assert text.splitlines()[0] == "line 41" and SECRET not in text
    assert hf.calls == [("logs", dict(follow=False, tail=10))]


def test_the_whole_log_as_it_was_printed(hf):
    """The loss is read from it: the progress bar before it, overwritten on a screen, counts."""
    hf.logs = ["Training: 1/2 [\rTraining: 2/2 [INFO step:2", "end"]
    assert hfjobs.log_lines("6b2a577eb24e6835cb5f5c14", "me") == hf.logs
    assert hf.calls == [("logs", dict(follow=False, tail=None))]


def test_the_old_client_asks_only_for_the_tail(hf, monkeypatch):
    asked = []

    class Stream:
        def iter_content(self, *a, **kw):
            yield b'data: {"data": "x"}\n'

        def raise_for_status(self):
            pass

        def close(self):
            pass

    def get(url, **kw):
        asked.append(kw.get("params"))
        return Stream()

    monkeypatch.setattr(hf.api, "fetch_job_logs", lambda self, *, job_id, namespace=None: None)
    session = SimpleNamespace(get=get)
    monkeypatch.setattr(sys.modules["huggingface_hub.utils"], "get_session", lambda: session)
    assert hfjobs.log_lines("6b2a577eb24e6835cb5f5c14", "me", 20) == ["x"]
    assert hfjobs.log_lines("6b2a577eb24e6835cb5f5c14", "me") == ["x"]
    assert asked == [{"tail": 20}, {}]


def test_the_log_of_the_old_client_ends_when_the_job_is_quiet(hf, monkeypatch):
    """0.35 only follows: a running job's log would never end, so the page is read directly."""
    closed = []

    class Stream:
        status_code = 200

        def iter_content(self, *a, **kw):
            yield b'data: {"data": "===== Job started at x"}\n\n: keep-'
            yield b'alive\ndata: {broken\ndata: {"data": "st'
            yield b'ep 1"}\n'
            raise TimeoutError("nothing for a while")

        def raise_for_status(self):
            pass

        def close(self):
            closed.append(True)

    def old(self, *, job_id, namespace=None, token=None):
        raise AssertionError("would follow for hours")

    monkeypatch.setattr(hf.api, "fetch_job_logs", old)
    session = SimpleNamespace(get=lambda url, **kw: Stream())
    monkeypatch.setattr(sys.modules["huggingface_hub.utils"], "get_session", lambda: session)
    assert hfjobs.log_tail("6b2a577eb24e6835cb5f5c14", "me", 10) == "step 1"
    assert closed


def test_an_old_client_log_that_never_goes_quiet_is_left(hf, monkeypatch):
    """The progress bar prints more often than the quiet time: without an end of its own every
    question would leave a thread reading until the job is over."""
    closed = []

    class Endless:
        def iter_content(self, *a, **kw):
            for n in range(5):
                yield f'data: {{"data": "step {n}"}}\n'.encode()
            for _ in range(10**9):  # and then a line that never ends
                time.sleep(0.01)
                yield b"."

        def raise_for_status(self):
            pass

        def close(self):
            closed.append(True)

    monkeypatch.setattr(hf.api, "fetch_job_logs", lambda self, *, job_id, namespace=None: None)
    session = SimpleNamespace(get=lambda url, **kw: Endless())
    monkeypatch.setattr(sys.modules["huggingface_hub.utils"], "get_session", lambda: session)
    monkeypatch.setattr(hfjobs, "LOG_TOTAL_S", 0.1)
    assert "step 1" in hfjobs.log_tail("6b2a577eb24e6835cb5f5c14", "me", 100)
    assert closed


def test_the_data_is_looked_up_on_the_hub_and_not_only_in_the_cache(hf, monkeypatch, tmp_path):
    (tmp_path / "info.json").write_text('{"total_frames": 1}')
    module = sys.modules["huggingface_hub"]
    module.hf_hub_download = lambda *a, **kw: str(tmp_path / "info.json")
    asked = []

    def repo_info(self, repo_id, **kw):
        asked.append((repo_id, kw["revision"], kw["repo_type"]))
        if hf.error:
            raise hf.error

    hf.api.repo_info = repo_info
    assert hfjobs.dataset_info("me/demo", "a" * 40) == {"total_frames": 1}
    assert asked == [("me/demo", "a" * 40, "dataset")]
    hf.error = http_error(404)
    with pytest.raises(hfjobs.Rejected):
        hfjobs.dataset_info("me/demo", "a" * 40)


def test_sizes_and_digests_are_those_of_the_asked_commit(hf):
    sha = "a" * 40
    files = [
        SimpleNamespace(rfilename="config.json", size=5, lfs=None),
        SimpleNamespace(rfilename="m.safetensors", size=9, lfs=SimpleNamespace(sha256="d" * 64)),
    ]
    answer = SimpleNamespace(sha=sha, siblings=files)
    hf.api.repo_info = lambda self, repo_id, **kw: answer
    assert hfjobs.file_sizes("me/demo", sha, "model") == {
        "config.json": (5, None),
        "m.safetensors": (9, "d" * 64),
    }
    files[0].size = None
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs.file_sizes("me/demo", sha, "model")
    files[0].size, answer.sha = 5, "b" * 40
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs.file_sizes("me/demo", sha, "model")


def test_cancel_names_the_job_and_its_owner(hf):
    hfjobs.cancel("6b2a577eb24e6835cb5f5c14", "me")
    assert hf.calls == [("cancel_job", dict(job_id=job().id, namespace="me"))]


def test_the_installed_client_takes_these_arguments():
    api = pytest.importorskip("huggingface_hub").HfApi
    names = {
        "run_job": {"image", "command", "env", "secrets", "flavor", "timeout", "namespace"},
        "cancel_job": {"job_id", "namespace"},
        "fetch_job_logs": {"job_id", "namespace"},
    }
    for name, arguments in names.items():
        assert arguments <= set(inspect.signature(getattr(api, name)).parameters), name
    from huggingface_hub.utils._pagination import paginate

    assert {"path", "params", "headers"} <= set(inspect.signature(paginate).parameters)


def test_the_hub_time_limit_is_shared(monkeypatch):
    monkeypatch.setattr(hub, "HUB_TIMEOUT_S", 0.05)
    with pytest.raises(hfjobs.NoAnswer):
        hfjobs._ask(lambda: time.sleep(0.5))


@pytest.mark.parametrize(
    ("setting", "value", "word"),
    [("HF_DEBUG", True, "HF_DEBUG"), ("ENDPOINT", "https://hub.example.invalid", "HF_ENDPOINT")],
)
def test_no_job_is_sent_where_the_login_or_the_price_would_go_wrong(hf, setting, value, word):
    """HF_DEBUG prints request bodies, with the job's secrets. Another endpoint would get the
    login while the price shown comes from huggingface.co."""
    hfjobs.check_client()
    setattr(sys.modules["huggingface_hub"].constants, setting, value)
    for call in (hfjobs.check_client, submit):
        with pytest.raises(hfjobs.Rejected, match=word):
            call()
    assert not hf.calls


def test_the_installed_client_has_these_switches():
    constants = pytest.importorskip("huggingface_hub").constants
    assert isinstance(constants.HF_DEBUG, bool) and constants.ENDPOINT.startswith("https://")


def test_the_settings_of_a_model_come_from_exactly_one_commit(hf, tmp_path):
    asked = []
    (tmp_path / "config.json").write_text('{"type": "act"}')

    def download(repo_id, name, repo_type, revision):
        asked.append((repo_id, name, repo_type, revision))
        return str(tmp_path / name)

    def info(self, repo_id, **kw):
        if hf.error:
            raise hf.error

    hf.api.repo_info = info
    sys.modules["huggingface_hub"].hf_hub_download = download
    assert hfjobs.model_json("me/m", "c" * 40, "config.json") == {"type": "act"}
    assert asked == [("me/m", "config.json", "model", "c" * 40)]
    hf.error = http_error(404)  # it may still be in the cache here
    with pytest.raises(hfjobs.Rejected):
        hfjobs.model_json("me/m", "c" * 40, "config.json")


def test_the_files_of_a_model_at_a_commit(hf):
    asked = []

    def info(self, repo_id, **kw):
        asked.append((repo_id, kw["repo_type"], kw["revision"]))
        return SimpleNamespace(sha="c" * 40, siblings=[SimpleNamespace(rfilename="a")])

    hf.api.repo_info = info
    assert hfjobs.model_files("me/m", "c" * 40) == ("c" * 40, {"a"})
    hfjobs.model_files("me/m")
    assert asked == [("me/m", "model", "c" * 40), ("me/m", "model", None)]


def test_a_model_answer_without_a_file_list_is_no_answer(hf):
    files = [SimpleNamespace(rfilename=name) for name in hfjobs.MODEL_FILES]
    answers = [
        SimpleNamespace(sha="c" * 40, siblings=files),
        SimpleNamespace(sha="c" * 40, siblings=files[:1]),
        SimpleNamespace(sha="c" * 40),
        SimpleNamespace(siblings=files),
    ]
    hf.api.repo_info = lambda self, repo_id, **kw: answers.pop(0)
    assert hfjobs.model_files("me/m") == ("c" * 40, hfjobs.MODEL_FILES)
    assert len(hfjobs.model_files("me/m")[1]) == 1
    for _ in range(2):
        with pytest.raises(hfjobs.NoAnswer):
            hfjobs.model_files("me/m")

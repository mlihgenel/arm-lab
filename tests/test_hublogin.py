"""Sign-in to Hugging Face with a short code. Nothing here reaches Hugging Face, the login saved on
this computer or git's password store."""

from __future__ import annotations

import configparser
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

hf = pytest.importorskip("huggingface_hub")

from armlab import hublogin  # noqa: E402
from armlab.jobs.manager import Refused  # noqa: E402

DEVICE_CODE, ACCESS, REFRESH = "device-secret-1", "hf_oauth_secret_2", "hf_refresh_secret_3"
SECRETS = (DEVICE_CODE, ACCESS, REFRESH)
# What Hugging Face answers (23 December 2026): its short address, and no code in the address.
INFO = {
    "device_code": DEVICE_CODE,
    "user_code": "ABCD-1234",
    "verification_uri": "https://hf.co/oauth/device",
    "verification_uri_complete": "https://hf.co/oauth/device",
    "interval": 0.01,
    "expires_in": 300,
}


class DeviceError(Exception):
    """Like the library's: its text repeats what the server said."""

    def __init__(self, code: str) -> None:
        super().__init__(f"{code} {' '.join(SECRETS)}")
        self.error_code = code


def write_logins(logins: dict[str, dict[str, str]], active: str | None) -> None:
    config = configparser.ConfigParser(interpolation=None)
    config.read_dict(logins)
    with open(hf.constants.HF_STORED_TOKENS_PATH, "w", encoding="utf-8") as f:
        config.write(f)
    if active is not None:
        Path(hf.constants.HF_TOKEN_PATH).write_text(active)


def saved_logins() -> list[str]:
    config = configparser.ConfigParser(interpolation=None)
    config.read(hf.constants.HF_STORED_TOKENS_PATH, encoding="utf-8")
    return config.sections()


def threads_gone() -> None:
    """Fixtures end with this: a sign-in that is left would save into the real login folder as
    soon as the paths are put back."""
    end = time.monotonic() + 5
    while any(t.name == "hub-sign-in" for t in threading.enumerate()):
        assert time.monotonic() < end, "a sign-in thread is left"
        time.sleep(0.005)


@pytest.fixture(autouse=True)
def hf_home(tmp_path, monkeypatch):
    from huggingface_hub import _login

    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(hf.constants, "HF_TOKEN_PATH", str(tmp_path / "token"))
    monkeypatch.setattr(hf.constants, "HF_STORED_TOKENS_PATH", str(tmp_path / "stored_tokens"))
    monkeypatch.setattr(hf.constants, "HF_DEBUG", False)
    monkeypatch.setattr(hf.constants, "ENDPOINT", "https://huggingface.co")
    forgotten = []
    monkeypatch.setattr(_login, "unset_git_credential", lambda: forgotten.append(True))
    return SimpleNamespace(folder=tmp_path, forgotten=forgotten)


@pytest.fixture
def server(monkeypatch):
    """Stands in for the sign-in functions of ``huggingface_hub``."""
    s = SimpleNamespace(
        info=dict(INFO),
        requested=0,
        approved=threading.Event(),
        error=None,  # what polling raises
        saved=[],
        asked=threading.Event(),  # polled at least once
        ignores_cancel=False,  # polling that never says "still pending"
    )

    def request():
        s.requested += 1
        return dict(s.info)

    def poll(info, *, on_pending=None):
        while not s.approved.wait(0.005):
            if s.error is not None:
                raise s.error
            s.asked.set()
            if not s.ignores_cancel:
                on_pending()
        return {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 2592000}

    def save(answer):
        s.saved.append(answer["access_token"])
        write_logins({"oauth-me": {"hf_token": answer["access_token"]}}, answer["access_token"])
        return "oauth-me", "me"

    s.request, s.poll, s.save = request, poll, save
    client = SimpleNamespace(
        request=lambda: s.request(),
        poll=lambda *a, **kw: s.poll(*a, **kw),
        save=lambda answer: s.save(answer),
    )
    monkeypatch.setattr(hublogin, "_client", lambda: client)
    yield s
    s.approved.set()
    threads_gone()


def reached(login, *states: str) -> dict:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if (now := login.status())["state"] in states:
            return now
        time.sleep(0.005)
    pytest.fail(f"still {login.status()['state']}, not {states}")


# --- signing in


def test_an_approved_code_signs_in(server):
    login = hublogin.HubLogin()
    assert login.status()["state"] == "idle"
    shown = login.start()
    assert shown["state"] == "waiting" and shown["user_code"] == "ABCD-1234"
    assert shown["url"] == INFO["verification_uri_complete"]
    assert 290 < shown["expires_in"] <= 300
    before = login.generation
    server.approved.set()
    done = reached(login, "done")
    assert done["user"] == "me" and server.saved == [ACCESS]
    assert done["user_code"] is None and done["url"] is None, "a used code is not shown"
    assert login.generation > before


def test_no_secret_reaches_the_panel_or_the_log(server, caplog):
    caplog.set_level(logging.DEBUG)
    shown = []
    for error in (
        None,
        DeviceError("access_denied"),
        DeviceError("odd"),
        OSError(" ".join(SECRETS)),
    ):
        login = hublogin.HubLogin()
        server.error = error
        shown += [login.start(), reached(login, "waiting", "denied", "failed")]
        if error is None:
            server.approved.set()
        shown.append(reached(login, "done", "denied", "failed"))
        server.approved.clear()

    def refuse(answer):
        raise ValueError(answer["access_token"])

    server.error, server.save = None, refuse
    login = hublogin.HubLogin()
    login.start()
    server.approved.set()
    shown.append(reached(login, "failed"))
    text = str(shown) + caplog.text + str([vars(r) for r in caplog.records])
    assert not [secret for secret in SECRETS if secret in text]
    assert caplog.records, "a failure leaves a trace in the log"


@pytest.mark.parametrize(
    "url",
    [
        "http://huggingface.co/oauth/device",
        "https://huggingface.co.evil.example/device",
        "https://hf.co.evil.example/device",
        "https://hf.com/oauth/device",
        "https://huggingface.co@evil.example/device",
        "javascript:alert(1)",
        None,
    ],
)
def test_only_hugging_face_links_are_shown(server, url):
    server.info["verification_uri_complete"] = url
    login = hublogin.HubLogin()
    shown = login.start()
    assert shown["state"] == "failed" and shown["url"] is None and shown["error"]
    assert not server.asked.wait(0.05), "nothing waits for a code that nobody saw"


def test_the_long_address_is_shown_too(server):
    server.info["verification_uri_complete"] = "https://huggingface.co/oauth/device?user_code=A"
    assert hublogin.HubLogin().start()["state"] == "waiting"


def test_an_answer_that_is_not_understood_is_not_called_a_lost_connection(server, caplog):
    """It was, when Hugging Face sent an address that was not expected: nobody could tell why."""
    server.info["verification_uri_complete"] = "https://elsewhere.example/device"
    shown = hublogin.HubLogin().start()
    assert "connection" not in shown["error"] and "hf auth login" in shown["error"]
    assert "address" in caplog.text and "elsewhere" not in caplog.text


@pytest.mark.parametrize("code", ["<b>hi</b>", "", None, "A" * 60])
def test_an_odd_code_is_not_shown(server, code):
    server.info["user_code"] = code
    shown = hublogin.HubLogin().start()
    assert shown["state"] == "failed" and shown["user_code"] is None


def test_no_answer_to_the_first_question_is_a_failure_that_can_be_tried_again(server):
    login = hublogin.HubLogin()
    request, server.request = server.request, lambda: (_ for _ in ()).throw(OSError("offline"))
    assert login.start()["state"] == "failed"
    server.request = request
    assert login.start()["state"] == "waiting"


@pytest.mark.parametrize(
    ("code", "state"),
    [("access_denied", "denied"), ("expired_token", "expired"), ("other", "failed")],
)
def test_denied_and_expired_codes_are_told_apart(server, code, state):
    server.error = DeviceError(code)
    login = hublogin.HubLogin()
    login.start()
    assert reached(login, "denied", "expired", "failed")["state"] == state
    assert not server.saved


def test_cancel_saves_nothing(server):
    login = hublogin.HubLogin()
    login.start()
    assert server.asked.wait(5)
    login.cancel()
    assert login.status()["state"] == "idle"
    threads_gone()
    assert not server.saved


def test_an_approval_that_comes_after_cancel_is_not_saved(server):
    """The library only looks at a cancel between two answers of Hugging Face."""
    server.ignores_cancel = True
    login = hublogin.HubLogin()
    login.start()
    assert server.asked.wait(5)
    login.cancel()
    server.approved.set()
    threads_gone()
    assert not server.saved and login.status()["state"] == "idle"


def test_an_old_sign_in_cannot_end_a_new_one(server):
    server.ignores_cancel = True
    login = hublogin.HubLogin()
    login.start()
    login.cancel()
    server.info["user_code"] = "WXYZ-9999"
    assert login.start()["user_code"] == "WXYZ-9999"
    server.approved.set()
    reached(login, "done")
    threads_gone()
    assert len(server.saved) == 1


def test_cancel_while_the_code_is_asked_for(server):
    """Pressed before the code is there: the code that comes later is dropped."""
    asked, answer = threading.Event(), threading.Event()

    def slow():
        asked.set()
        answer.wait(5)
        return dict(INFO)

    server.request = slow
    login = hublogin.HubLogin()
    starting = threading.Thread(target=login.start)
    starting.start()
    assert asked.wait(5)
    assert login.status()["state"] == "starting"
    login.cancel()
    answer.set()
    starting.join(5)
    assert login.status()["state"] == "idle"
    assert not server.asked.wait(0.05)


def test_second_start_shows_the_same_code(server):
    login = hublogin.HubLogin()
    first = login.start()
    second = login.start()
    assert second["user_code"] == first["user_code"] and server.requested == 1


def test_saving_cannot_be_cancelled_and_a_silent_server_does_not_hold_it(server, monkeypatch):
    monkeypatch.setattr(hublogin, "SAVE_TIMEOUT_S", 0.3)
    release = threading.Event()
    server.save = lambda answer: release.wait(30) and ("oauth-me", "me")
    login = hublogin.HubLogin()
    login.start()
    server.approved.set()
    reached(login, "saving")
    login.cancel()
    assert login.status()["state"] == "saving"
    before = login.generation
    assert reached(login, "failed")["error"]
    assert login.generation > before, "it may have been saved: the account must be asked again"
    release.set()


# --- where it is not offered


def test_old_client_shows_the_command(monkeypatch):
    monkeypatch.setattr(hublogin, "_client", lambda: None)
    login = hublogin.HubLogin()
    assert "hf auth login" in login.status()["sign_in_problem"]
    with pytest.raises(Refused, match="hf auth login"):
        login.start()


def test_changed_library_falls_back_to_the_command(monkeypatch):
    """The sign-in functions are not public: a later version may rename or change them."""
    device = pytest.importorskip("huggingface_hub.utils._oauth_device")
    assert hublogin._client() is not None
    with monkeypatch.context() as m:
        m.setattr(device, "poll_device_token", lambda info: None)  # no way to cancel
        assert hublogin._client() is None
    with monkeypatch.context() as m:
        m.delattr(device, "request_device_code")
        assert hublogin._client() is None


def test_environment_token_cannot_be_changed_here(server, monkeypatch):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    monkeypatch.setenv("HF_TOKEN", "hf_env")
    login = hublogin.HubLogin()
    now = login.status()
    assert "HF_TOKEN" in now["sign_in_problem"] and "HF_TOKEN" in now["sign_out_problem"]
    for change in (login.start, login.sign_out):
        with pytest.raises(Refused, match="HF_TOKEN"):
            change()
    assert saved_logins() == ["mine"] and not server.requested


@pytest.mark.parametrize(
    ("name", "value"), [("HF_DEBUG", True), ("ENDPOINT", "https://hub.example")]
)
def test_not_with_a_client_that_prints_secrets_or_asks_elsewhere(server, monkeypatch, name, value):
    monkeypatch.setattr(hf.constants, name, value)
    with pytest.raises(Refused):
        hublogin.HubLogin().start()
    assert not server.requested


# --- running transfers


def test_sign_in_waits_for_running_transfers(server):
    busy = [True]
    login = hublogin.HubLogin(busy=lambda: busy[0])
    with pytest.raises(Refused, match="finish"):
        login.start()
    busy[0] = False
    login.start()
    busy[0] = True  # an upload began while the code waited
    server.approved.set()
    ended = reached(login, "failed")
    assert "finish" in ended["error"] and not server.saved


def test_records_that_cannot_be_read_do_not_leave_a_sign_in_open(server):
    """A full disk or a locked file: better no change than one under a running upload."""
    broken = []

    def busy():
        if broken:
            raise OSError("no space left")
        return False

    login = hublogin.HubLogin(busy=busy)
    login.start()
    broken.append(True)
    server.approved.set()
    assert reached(login, "failed")["error"] and not server.saved
    with pytest.raises(Refused):
        login.start()


def test_sign_out_waits_for_running_transfers(hf_home):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    with pytest.raises(Refused, match="finish"):
        hublogin.HubLogin(busy=lambda: True).sign_out()
    assert saved_logins() == ["mine"]


# --- signing out (the library's own code)


def test_sign_out_removes_only_the_active_login(hf_home):
    write_logins({"mine": {"hf_token": "hf_a"}, "work": {"hf_token": "hf_b"}}, "hf_a")
    login = hublogin.HubLogin()
    assert login.status()["sign_out_problem"] is None
    before = login.generation
    login.sign_out()
    assert saved_logins() == ["work"]
    assert not Path(hf.constants.HF_TOKEN_PATH).exists()
    assert login.generation > before and hf_home.forgotten


@pytest.mark.parametrize(
    "logins",
    [
        {},
        {"other": {"hf_token": "hf_b"}},
        {"one": {"hf_token": "hf_a"}, "two": {"hf_token": "hf_a"}},
    ],
)
def test_a_login_without_a_clear_name_is_not_touched(logins):
    """Without a name the library would delete every login of this computer."""
    write_logins(logins, "hf_a")
    login = hublogin.HubLogin()
    assert "hf auth logout" in login.status()["sign_out_problem"]
    with pytest.raises(Refused):
        login.sign_out()
    assert saved_logins() == list(logins)
    assert Path(hf.constants.HF_TOKEN_PATH).read_text() == "hf_a"


def test_a_damaged_login_file_is_not_touched():
    Path(hf.constants.HF_TOKEN_PATH).write_text("hf_a")
    Path(hf.constants.HF_STORED_TOKENS_PATH).write_bytes(b"\xff\xfe no sections \x00")
    login = hublogin.HubLogin()
    assert "hf auth logout" in login.status()["sign_out_problem"]
    assert hublogin.valid_until() is None


def test_signed_out_already():
    with pytest.raises(Refused):
        hublogin.HubLogin().sign_out()


def test_sign_out_works_without_git(monkeypatch):
    from huggingface_hub import _login

    def no_git():
        raise FileNotFoundError("git")

    monkeypatch.setattr(_login, "unset_git_credential", no_git)
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    hublogin.HubLogin().sign_out()
    assert saved_logins() == [] and not Path(hf.constants.HF_TOKEN_PATH).exists()


def test_a_sign_out_that_did_not_happen_is_not_reported_as_one(monkeypatch):
    def broken(name):
        raise OSError("hf_a")

    monkeypatch.setattr(hf, "logout", broken)
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    with pytest.raises(Refused) as refused:
        hublogin.HubLogin().sign_out()
    assert "hf_a" not in str(refused.value)


def test_no_sign_out_while_a_code_waits(server):
    write_logins({"mine": {"hf_token": "hf_a"}}, "hf_a")
    login = hublogin.HubLogin()
    login.start()
    with pytest.raises(Refused, match="[Cc]ancel"):
        login.sign_out()
    login.cancel()
    login.sign_out()
    assert login.status()["state"] == "idle"


# --- how long a login lasts


def test_how_long_the_active_login_is_valid(monkeypatch):
    assert hublogin.valid_until() is None
    write_logins(
        {"a": {"hf_token": "hf_a", "expires_at": "1800000000"}, "b": {"hf_token": "hf_b"}}, "hf_a"
    )
    assert hublogin.valid_until() == 1800000000
    renewed = {"hf_token": "hf_a", "expires_at": "1800000000", "refresh_token": "hf_r"}
    write_logins({"a": renewed}, "hf_a")
    day = 24 * 3600
    assert hublogin.valid_until() == 1800000000 - day, "the client replaces it a day before"
    write_logins({"a": {"hf_token": "hf_a"}, "b": {"hf_token": "hf_b"}}, "hf_a")
    Path(hf.constants.HF_TOKEN_PATH).write_text("hf_b\n")
    assert hublogin.valid_until() is None, "an access token without an end"
    write_logins({"a": {"hf_token": "hf_a", "expires_at": "soon"}}, "hf_a")
    assert hublogin.valid_until() is None
    write_logins({"a": {"hf_token": "hf_a", "expires_at": "1800000000"}}, "hf_a")
    monkeypatch.setenv("HF_TOKEN", "hf_env")
    assert hublogin.valid_until() is None, "the variable is used, not the saved login"


# --- the real client, only its network replaced


class Net:
    """Answers the client's two addresses like the server does."""

    def __init__(self) -> None:
        self.approved = False
        self.ended = None
        self.asked = 0

    def post(self, url, data=None, timeout=None, **kw):
        if url.endswith("/oauth/device"):
            return self.reply({**INFO, "interval": 0.01})
        self.asked += 1
        assert data["device_code"] == DEVICE_CODE
        if self.ended:
            return self.reply({"error": self.ended, "error_description": " ".join(SECRETS)}, 400)
        if not self.approved:
            return self.reply({"error": "authorization_pending"}, 400)
        return self.reply({"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 7200})

    @staticmethod
    def reply(body, status=200):
        return SimpleNamespace(
            status_code=status, json=lambda: body, text=str(body), raise_for_status=lambda: None
        )


@pytest.fixture
def net(monkeypatch):
    device = pytest.importorskip("huggingface_hub.utils._oauth_device")
    net = Net()
    monkeypatch.setattr(device, "get_session", lambda: net)
    monkeypatch.setattr(device, "hf_raise_for_status", lambda response: None)
    monkeypatch.setattr("huggingface_hub.hf_api.whoami", lambda token=None: {"name": "me"})
    yield net
    net.ended = "expired_token"
    threads_gone()


def test_the_real_client_signs_in_beside_other_logins(net, caplog):
    caplog.set_level(logging.DEBUG)
    write_logins({"work": {"hf_token": "hf_b"}}, "hf_b")
    login = hublogin.HubLogin()
    shown = login.start()
    assert shown["state"] == "waiting" and shown["user_code"] == "ABCD-1234"
    net.approved = True
    assert reached(login, "done", "failed")["user"] == "me"
    assert saved_logins() == ["oauth-me", "work"], "the other login stays"
    assert Path(hf.constants.HF_TOKEN_PATH).read_text() == ACCESS
    assert hublogin.valid_until() == pytest.approx(time.time() + 7200 - 24 * 3600, abs=60)
    login.sign_out()
    assert saved_logins() == ["work"]
    text = str(login.status()) + caplog.text
    assert not [secret for secret in SECRETS if secret in text]


@pytest.mark.parametrize(
    ("ended", "state"), [("access_denied", "denied"), ("expired_token", "expired")]
)
def test_the_real_client_tells_denied_from_expired(net, ended, state):
    net.ended = ended
    login = hublogin.HubLogin()
    login.start()
    shown = reached(login, "denied", "expired", "failed")
    assert shown["state"] == state and not saved_logins()


def test_the_real_client_can_be_cancelled(net):
    login = hublogin.HubLogin()
    login.start()
    login.cancel()
    net.approved = True
    threads_gone()
    assert not saved_logins() and login.status()["state"] == "idle"


# --- the tests themselves


def test_no_test_can_reach_the_login_of_this_computer():
    """In a fresh process, as at the start of a test run: only ``conftest`` has been loaded."""
    code = (
        "import tests.conftest as c, huggingface_hub.constants as h;"
        "print(all(p.startswith(c._ROOT) for p in (h.HF_TOKEN_PATH, h.HF_STORED_TOKENS_PATH)))"
    )
    env = {**os.environ, "HF_HOME": "/real/login", "HF_TOKEN_PATH": "/real/login/token"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert out.stdout.strip() == "True", out.stderr

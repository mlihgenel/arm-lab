"""Sign this computer in to Hugging Face with a short code, and out again.

No token passes through arm-lab: ``huggingface_hub`` asks for the code, receives the token from
Hugging Face and saves it, as ``hf auth login`` does. The panel gets the code, the page to approve
it on and what became of it. Error texts of the client may repeat a token, so only their type is
logged. Clients without this sign-in (0.35, which LeRobot 0.4 uses) get the command to run instead.
"""

from __future__ import annotations

import configparser
import inspect
import logging
import os
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from armlab import hub
from armlab.jobs import Store, runner_alive
from armlab.jobs.manager import Refused
from armlab.training import RunStore

log = logging.getLogger(__name__)

HUB = "https://huggingface.co"
PAGES = (f"{HUB}/", "https://hf.co/")  # Hugging Face gives its short address, which leads to HUB
SAVE_TIMEOUT_S = 60.0  # the client asks Hugging Face whose token it is before it saves it
RENEWED_BEFORE_S = 24 * 3600  # how long before its end the client renews a login
USER_CODE = re.compile(r"[A-Za-z0-9-]{4,32}")
HUB_JOBS = ("hub_push", "import_hub", "pull_model")
OPEN = ("starting", "waiting", "saving")
WAIT_FOR_TRANSFERS = "Wait for running uploads, downloads and training starts to finish first."


class _NotUnderstood(Exception):
    """An answer of Hugging Face that must not be shown. The text is our own, safe to log."""


class _Cancelled(Exception):
    """Ends the client's polling; it has no other way to be stopped."""


@dataclass
class _Attempt:
    state: str = "starting"
    user_code: str | None = None
    url: str | None = None
    ends: float = 0.0  # monotonic
    user: str | None = None
    error: str | None = None


def _client() -> Any:
    """The client's sign-in functions. They are not its public API: None when they are missing
    or no longer work as expected."""
    try:
        from huggingface_hub._login import _save_oauth_token
        from huggingface_hub.utils._oauth_device import poll_device_token, request_device_code

        if "on_pending" not in inspect.signature(poll_device_token).parameters:
            return None
    except (ImportError, TypeError, ValueError):
        return None
    return SimpleNamespace(
        request=request_device_code, poll=poll_device_token, save=_save_oauth_token
    )


def _environment_problem() -> str | None:
    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        if os.getenv(name, "").strip():
            return f"{socket.gethostname()} uses the {name} variable. Change the login there."
    return None


def sign_in_problem() -> str | None:
    """Why the panel cannot sign in on this computer, and what to do instead."""
    if problem := _environment_problem():
        return problem
    if _client() is None:
        return f"On {socket.gethostname()}, run `hf auth login`, then press Refresh."
    from huggingface_hub import constants

    if constants.HF_DEBUG:  # prints the body of a request
        return "HF_DEBUG is on and would print the login. Start arm-lab without it."
    if constants.ENDPOINT.rstrip("/") != HUB:
        return f"Signing in works only with {HUB}. Start arm-lab without HF_ENDPOINT."
    return None


def _active() -> tuple[str | None, dict[str, str]]:
    """Name and fields of the saved login in use. No name when it is not known for certain."""
    try:
        from huggingface_hub import constants

        token = Path(constants.HF_TOKEN_PATH).read_text(encoding="utf-8").strip()
        saved = configparser.ConfigParser(interpolation=None)
        saved.read(constants.HF_STORED_TOKENS_PATH, encoding="utf-8")
        found = [(n, dict(saved.items(n))) for n in saved.sections()]
    except (ImportError, OSError, UnicodeDecodeError, configparser.Error):
        return None, {}
    found = [(n, fields) for n, fields in found if token and fields.get("hf_token") == token]
    return found[0] if len(found) == 1 else (None, {})


def _signed_in() -> bool:
    try:
        from huggingface_hub import constants
    except ImportError:
        return False
    return Path(constants.HF_TOKEN_PATH).exists()


def sign_out_problem() -> str | None:
    if problem := _environment_problem():
        return problem
    if not _signed_in():
        return "Not signed in."
    if _active()[0] is None:  # without a name the client deletes every login of this computer
        return (
            "This login has no name of its own in the saved logins. To remove every saved login of "
            f"{socket.gethostname()}, run `hf auth logout` there."
        )
    return None


def valid_until() -> float | None:
    """Until when the token in use is good for certain; None when it does not end or that is not
    known, as for access tokens. A login that renews itself gets a new token a day before its end,
    and whether the old one goes on working is not documented."""
    if _environment_problem():
        return None
    fields = _active()[1]
    try:
        end = float(fields["expires_at"])
    except (KeyError, ValueError):
        return None
    return end - RENEWED_BEFORE_S if fields.get("refresh_token") else end


def in_use(jobs: Store | None) -> bool:
    """Whether a background job or the start of a training uses the login now. A command in a
    terminal is not seen."""
    for job in jobs.list() if jobs is not None else ():
        if job["kind"] in HUB_JOBS and (
            job["state"] == "queued" or (job["state"] == "running" and runner_alive(job))
        ):
            return True
    with RunStore().lock() as free:
        return not free


class HubLogin:
    """One sign-in at a time, for the whole agent. ``busy``: whether something uses the login."""

    def __init__(self, busy: Callable[[], bool] = lambda: False) -> None:
        self._busy = busy
        self._lock = threading.Lock()  # never held while waiting for the network or the disk
        self._attempt: _Attempt | None = None
        self.generation = 0  # moves when the login of this computer may have changed

    def _used(self) -> bool:
        try:
            return self._busy()
        except OSError as exc:  # not known: then the login stays as it is
            log.warning("cannot tell whether the login is in use (%s)", type(exc).__name__)
            return True

    def status(self) -> dict[str, Any]:
        shown = self._shown()
        return dict(shown, sign_in_problem=sign_in_problem(), sign_out_problem=sign_out_problem())

    def _shown(self) -> dict[str, Any]:
        with self._lock:
            now = self._attempt or _Attempt(state="idle")
            waiting = now.state == "waiting"
            return {
                "state": now.state,
                "user_code": now.user_code if waiting else None,
                "url": now.url if waiting else None,
                "expires_in": max(0, round(now.ends - time.monotonic())) if waiting else None,
                "user": now.user,
                "error": now.error,
            }

    def _move(self, attempt: _Attempt, before: str, state: str, **known: Any) -> bool:
        """False when the attempt was cancelled meanwhile: then nothing more may come of it."""
        with self._lock:
            if self._attempt is not attempt or attempt.state != before:
                return False
            attempt.state = state
            for name, value in known.items():
                setattr(attempt, name, value)
            return True

    def start(self) -> dict[str, Any]:
        """Ask for a code, or show the one that is waiting."""
        problem = sign_in_problem()
        busy = self._used()
        with self._lock:
            running = self._attempt is not None and self._attempt.state in OPEN
            if not running:
                if problem or busy:
                    raise Refused(problem or WAIT_FOR_TRANSFERS)
                attempt = self._attempt = _Attempt()
        if running:
            return self.status()
        client = _client()
        try:
            info = hub._within(client.request)
            url, code = info["verification_uri_complete"], info["user_code"]
            if not isinstance(url, str) or not url.startswith(PAGES):
                raise _NotUnderstood("the address is not one of Hugging Face")
            if not isinstance(code, str) or not USER_CODE.fullmatch(code):
                raise _NotUnderstood("the code does not look like one")
            ends = time.monotonic() + float(info["expires_in"])
        except _NotUnderstood as exc:
            log.warning("the sign-in answer of Hugging Face was refused: %s", exc)
            error = (
                "This version does not understand the answer of Hugging Face. "
                f"Run `hf auth login` on {socket.gethostname()} instead."
            )
            self._move(attempt, "starting", "failed", error=error)
            return self.status()
        except Exception as exc:
            log.warning("Hugging Face gave no sign-in code (%s)", type(exc).__name__)
            error = "Hugging Face gave no code. Check the connection and try again."
            self._move(attempt, "starting", "failed", error=error)
            return self.status()
        if self._move(attempt, "starting", "waiting", user_code=code, url=url, ends=ends):
            threading.Thread(
                target=self._wait, args=(attempt, client, info), name="hub-sign-in", daemon=True
            ).start()
        return self.status()

    def _wait(self, attempt: _Attempt, client: Any, info: dict[str, Any]) -> None:
        def pending() -> None:
            if attempt.state != "waiting":
                raise _Cancelled

        try:
            answer = client.poll(info, on_pending=pending)
        except _Cancelled:
            return
        except Exception as exc:
            code = getattr(exc, "error_code", None)
            if code == "access_denied":
                state, error = "denied", None
            elif code == "expired_token":
                state, error = "expired", None
            else:
                state, error = "failed", "Signing in did not work. Try again."
            if self._move(attempt, "waiting", state, error=error):
                log.warning("the sign-in to Hugging Face ended: %s (%s)", state, type(exc).__name__)
            return
        # Changing the account under an upload would break it.
        if self._used():
            self._move(attempt, "waiting", "failed", error=f"Not signed in. {WAIT_FOR_TRANSFERS}")
            return
        if not self._move(attempt, "waiting", "saving"):
            return
        try:
            _, user = hub._within(lambda: client.save(answer), SAVE_TIMEOUT_S)
        except Exception as exc:
            log.warning("the Hugging Face login could not be saved (%s)", type(exc).__name__)
            error = "Approved, but the login could not be saved on this computer. Try again."
            self._changed()
            self._move(attempt, "saving", "failed", error=error)
            return
        log.info("signed in to Hugging Face")
        self._changed()
        self._move(attempt, "saving", "done", user=user)

    def _changed(self) -> None:
        with self._lock:
            self.generation += 1

    def cancel(self) -> None:
        """Forget the code. One that is approved later is not saved; one being saved goes on."""
        with self._lock:
            if self._attempt is not None and self._attempt.state != "saving":
                self._attempt.state = "cancelled"
                self._attempt = None

    def sign_out(self) -> None:
        """Remove the login in use from this computer. Other saved logins stay."""
        problem = sign_out_problem() or (WAIT_FOR_TRANSFERS if self._used() else None)
        with self._lock:
            if self._attempt is not None and self._attempt.state in OPEN:
                problem = problem or "Cancel the sign-in first."
        if problem:
            raise Refused(problem)
        from huggingface_hub import logout

        name = _active()[0]
        if name is None:  # changed since the check above
            raise Refused("The login changed meanwhile. Press Refresh and try again.")
        try:
            logout(name)
        except Exception as exc:  # it ends with git's saved password: git may not be there
            log.warning("signing out of Hugging Face: %s", type(exc).__name__)
        self._changed()
        if _signed_in():
            raise Refused("The login could not be removed from this computer.")
        log.info("signed out of Hugging Face")
        with self._lock:
            if self._attempt is not None and self._attempt.state not in OPEN:
                self._attempt = None

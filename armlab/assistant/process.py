"""The assistant is a process of its own: its packages never meet those of LeRobot, and when it
breaks the arm goes on. It talks in lines of JSON (docs/protocol.md). It dies with the agent,
because it ends when nobody holds its stdin any more."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import queue
import subprocess
import threading
from collections.abc import Callable
from typing import Any

from armlab.jobs import mask

log = logging.getLogger(__name__)

# Nothing else of the environment goes in, above all no token of Hugging Face.
VARIABLES = (
    *("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL"),
    *("HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"),
)
START_S = 30.0
CLOSE_S = 2.0
LONGEST_LINE = 64 * 1024 * 1024


class Process:
    """Everything here belongs to the event loop, except the three threads at its pipes."""

    def __init__(
        self,
        command: list[str],
        start: dict[str, Any],
        heard: Callable[[dict[str, Any]], None],
        gone: Callable[[Process], None],
    ) -> None:
        self._command = command
        self._heard, self._gone = heard, gone
        self._secrets = [start[name] for name in ("key", "agent_key") if start.get(name)]
        self._out: queue.SimpleQueue[dict[str, Any] | None] = queue.SimpleQueue()
        self._ready: asyncio.Future[None] | None = None
        self._child: subprocess.Popen[bytes] | None = None
        self.ended = self._unwanted = False
        self.send(type="start", **start)  # the first line, whatever is said while it starts

    async def open(self) -> None:
        """OSError when it does not start or does not say that it is ready."""
        self._loop = asyncio.get_running_loop()
        self._ready = self._loop.create_future()
        names = {name.upper() for name in VARIABLES}
        env = {k: v for k, v in os.environ.items() if k.upper() in names}
        try:
            await asyncio.to_thread(self._spawn, env | {"PYTHONUTF8": "1"})
            if self._unwanted:
                raise OSError("it is not wanted any more")
            for work in (self._write, self._read, self._log):
                threading.Thread(target=work, args=(self._child,), daemon=True).start()
            await asyncio.wait_for(self._ready, START_S)
        except TimeoutError:
            self.kill()
            raise OSError("it does not answer") from None
        except asyncio.CancelledError:  # nobody would end it later
            self.kill()
            raise

    def _spawn(self, env: dict[str, str]) -> None:
        pipe = subprocess.PIPE
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._child = child = subprocess.Popen(
            self._command, stdin=pipe, stdout=pipe, stderr=pipe, env=env, creationflags=flags
        )
        if self._unwanted:  # it was ended while it began: ``kill`` may not have seen it
            child.kill()
            child.communicate()

    def send(self, **message: Any) -> None:
        """``message`` belongs to a thread from now on: a long chat takes a while to write."""
        self._out.put(message)

    def hide(self, text: str) -> str:
        """Something may repeat the keys that the process was given."""
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return mask(text)

    def kill(self) -> None:
        self._unwanted = True
        if self._child is not None:
            with contextlib.suppress(OSError):
                self._child.kill()
        self._out.put(None)

    def close(self) -> None:
        """It gets a moment to close its connections. Waits for it: not in the event loop."""
        self._unwanted = True
        self._out.put(None)
        if self._child is not None:
            try:
                self._child.wait(CLOSE_S)
            except subprocess.TimeoutExpired:
                self.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._child.wait(CLOSE_S)

    # ------------------------------------------------------------------ threads

    def _write(self, child: subprocess.Popen[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            while (message := self._out.get()) is not None:
                child.stdin.write(json.dumps(message).encode() + b"\n")
                child.stdin.flush()
        with contextlib.suppress(OSError):
            child.stdin.close()

    def _read(self, child: subprocess.Popen[bytes]) -> None:
        try:
            while line := child.stdout.readline(LONGEST_LINE):
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("not an object")
                self._tell(self._take, message)
        except (ValueError, OSError, RecursionError) as exc:
            log.warning("the assistant said something that is not JSON: %s", type(exc).__name__)
            with contextlib.suppress(OSError):
                child.kill()
        code = child.wait()
        self._out.put(None)
        self._tell(self._end, code)

    def _log(self, child: subprocess.Popen[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            while line := child.stderr.readline(2000):
                log.info("assistant: %s", self.hide(line.decode("utf-8", "replace").rstrip()))

    def _tell(self, what: Callable[[Any], None], about: Any) -> None:
        with contextlib.suppress(RuntimeError):  # the agent is ending: its loop is closed
            self._loop.call_soon_threadsafe(what, about)

    # ------------------------------------------------------------------ in the loop

    def _take(self, message: dict[str, Any]) -> None:
        if not self._ready.done():
            if message.get("type") == "ready":
                self._ready.set_result(None)
                return
        try:
            self._heard(message)
        except Exception as exc:  # whatever it is: only this process ends
            # Without its words: they can be anything, also a key.
            log.warning("the assistant said something wrong: %s", type(exc).__name__)
            self.kill()

    def _end(self, code: int) -> None:
        self.ended = True
        if not self._ready.done():
            self._ready.set_exception(OSError(f"it ended with {code}"))
            return
        self._gone(self)

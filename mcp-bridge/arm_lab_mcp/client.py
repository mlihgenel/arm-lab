"""Direct requests to the local agent. Never use proxies or follow redirects."""

import asyncio
import http.client
import ipaddress
import json
import os
import select
import socket
import threading
import time
from contextlib import suppress
from urllib.parse import urlsplit

# Longer than every tool of the agent takes; dataset_compare has 300 seconds. An app that wants to
# wait less cancels the call.
ANSWER_TIMEOUT = 330
CATALOG_TIMEOUT = 10  # an app gives a server some seconds to begin
INTERRUPTED = (
    "arm-lab did not answer in time. The call may still have been carried out: "
    "look before you repeat it."
)
OFFLINE = 'arm-lab is not running. Start it with "make start" or "armlab open".'
SILENT = "arm-lab does not answer. Look at its window, or start it again."
INVALID = "Check that ARMLAB_URL points to an up-to-date arm-lab agent."


class AgentError(Exception):
    pass


class UnknownTool(AgentError):
    pass


class Waiting:
    """One call, seen from both sides: the thread that waits and the task that may give up."""

    def __init__(self):
        self.sock = None
        self.gone = False


class Agent:
    def __init__(self):
        self._key = os.environ.get("ARMLAB_KEY", "").strip()
        if not self._key or not self._key.isascii() or not self._key.isprintable():
            raise SystemExit("Set ARMLAB_KEY to a key from Settings in arm-lab.")
        try:
            url = urlsplit(os.environ.get("ARMLAB_URL", "http://127.0.0.1:8000"))
            host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
            address = ipaddress.ip_address(host)
            if (
                not address.is_loopback
                or "%" in host
                or url.scheme != "http"
                or url.username is not None
                or url.path not in ("", "/")
                or url.query
                or url.fragment
                or url.port == 0
            ):
                raise ValueError
        except ValueError:
            raise SystemExit("Set ARMLAB_URL to an HTTP loopback address.") from None
        self.host = str(address)
        self.port = url.port or 80
        self.url = f"http://{url.netloc}"

        self._lock = threading.Lock()
        self._active = set()
        self._closed = False

    def close(self):
        # Wake blocking reads before asyncio shuts down its thread pool.
        with self._lock:
            self._closed = True
            for sock in self._active:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

    def _wait(self, sock, waiting, limit):
        """Until the answer begins. It looks by itself whether anybody still waits: on Windows a
        shutdown of the socket does not wake a read of it."""
        end = time.monotonic() + limit
        while not select.select([sock], [], [], min(0.2, max(0, end - time.monotonic())))[0]:
            if self._closed or (waiting is not None and waiting.gone):
                raise AgentError(INTERRUPTED)
            if time.monotonic() >= end:
                raise TimeoutError

    def _request(self, body, waiting=None):
        """``waiting`` gets the socket, so that whoever gives up can close it."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
        headers = {"Authorization": f"Bearer {self._key}"}
        sock = None
        try:
            conn.connect()
            sock = conn.sock
            with self._lock:
                if self._closed:
                    raise AgentError(INTERRUPTED)
                self._active.add(sock)
                if waiting is not None:
                    if waiting.gone:
                        raise AgentError(INTERRUPTED)
                    waiting.sock = sock
            limit = CATALOG_TIMEOUT if body is None else ANSWER_TIMEOUT
            sock.settimeout(limit)
            if body is None:
                conn.request("GET", "/api/assistant/tools", headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                # What is too large is refused before all of it is sent: the answer is there.
                with suppress(BrokenPipeError, ConnectionResetError):
                    conn.request("POST", "/api/assistant/call", json.dumps(body), headers)
            self._wait(sock, waiting, limit)
            response = conn.getresponse()
            if response.status not in (200, 400, 401, 403, 413, 429):
                raise AgentError(INVALID)
            data = json.loads(response.read())
            if not isinstance(data, dict) or self._key in json.dumps(data, ensure_ascii=False):
                raise AgentError(INVALID)
            if response.status != 200 or data.get("ok") is False:
                error = data.get("error")
                known = UnknownTool if data.get("code") == "unknown_tool" else AgentError
                raise known(error if isinstance(error, str) else INVALID)
            return data
        except (OSError, http.client.HTTPException):
            late = SILENT if body is None else INTERRUPTED
            raise AgentError(OFFLINE if sock is None else late) from None
        except (ValueError, RecursionError):
            raise AgentError(INVALID) from None
        finally:
            with self._lock:
                self._active.discard(sock)
            conn.close()

    async def tools(self):
        data = await asyncio.to_thread(self._request, None)
        if not isinstance(data.get("instructions"), str) or not isinstance(data.get("tools"), list):
            raise AgentError(INVALID)
        return data

    async def call(self, name, arguments):
        """When it is cancelled the connection is closed: the agent then stops what it moves."""
        waiting = Waiting()
        body = {"name": name, "arguments": arguments}
        try:
            return await asyncio.to_thread(self._request, body, waiting)
        except asyncio.CancelledError:
            with self._lock:
                waiting.gone = True
                if waiting.sock in self._active:
                    with suppress(OSError):
                        waiting.sock.shutdown(socket.SHUT_RDWR)
            raise

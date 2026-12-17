"""``armlab open --web``: a start page on this computer that opens a device's panel.

It lists the same choices as the terminal menu (``armlab.cli.launcher.choices``) and opens them
with the same code (``local_launch``, ``remote.open_connection``). The page never sends a path,
a command or a port: only the id of a listed choice. It controls no arm and has no WebSocket.

The launcher owns what it opened itself (an SSH tunnel, a local setup page) and closes it on
Close, Exit or Ctrl-C. An agent that was already running is never stopped. A tunnel to an agent
that is recording is not closed from here: when the last panel goes away the agent discards
the episode in progress.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from armlab import paths
from armlab.cli.launch_common import LaunchError
from armlab.jobs import mask, mask_paths
from armlab.web.sessions import BROWSER_HEADER, TAB_HEADER, PanelSessions, loopback_host

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MAX_BODY_BYTES = 4 * 1024
SETUP_START_TIMEOUT_S = 30.0
POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
)


def choice_id(kind: str, name: str) -> str:
    return f"{kind}:{name}"


@dataclass
class Connection:
    """What the launcher opened and must close again."""

    choice: str
    label: str
    kind: str
    stack: contextlib.ExitStack = field(default_factory=contextlib.ExitStack)
    remote: object | None = None  # remote.RemoteReady while a tunnel is open
    port: int | None = None  # the local agent or setup page port


class Controller:
    """One operation at a time. Every open goes through the shared launch code."""

    def __init__(self, agent_port: int | None = None) -> None:
        self._agent_port = agent_port
        self._lock = threading.Lock()
        self.current: Connection | None = None

    # ---------------------------------------------------------------- listing

    def listing(self) -> dict:
        from armlab.cli import launcher

        items = launcher.choices()
        rows = [
            {
                "id": choice_id(c.kind, c.name),
                "kind": c.kind,
                "label": c.label,
                # Device files are shown by name only: the page is not told local paths.
                "detail": mask_paths(c.detail, paths.config_dir()) if c.kind != "local" else "",
                "source": c.source,
            }
            for c in items
        ]
        current = self.current
        return {
            "choices": rows,
            "current": None
            if current is None
            else {"id": current.choice, "label": current.label, "alive": self._alive(current)},
        }

    @staticmethod
    def _alive(connection: Connection) -> bool:
        remote = connection.remote
        if remote is not None:
            return remote.tunnel.poll() is None  # type: ignore[attr-defined]
        setup = getattr(connection, "process", None)
        return setup is None or setup.poll() is None

    def _find(self, wanted: str):
        from armlab.cli import launcher

        for c in launcher.choices():
            if choice_id(c.kind, c.name) == wanted:
                return c
        raise LaunchError("That choice is not in the list any more. Reload the page.", 2)

    # ---------------------------------------------------------------- open/close

    def open(self, wanted: str) -> dict:
        if not self._lock.acquire(blocking=False):
            raise LaunchError("Another choice is being opened. Wait for it.", 409)
        try:
            chosen = self._find(wanted)
            current = self.current
            if current is not None and current.choice == wanted and self._alive(current):
                return {"url": self._fresh_link(current), "label": current.label}
            if current is not None:
                self._close(current)
            connection = Connection(wanted, chosen.label, chosen.kind)
            try:
                url = self._open(chosen, connection)
            except BaseException:
                connection.stack.close()
                raise
            self.current = connection
            return {"url": url, "label": chosen.label}
        finally:
            self._lock.release()

    def _open(self, chosen, connection: Connection) -> str:
        from armlab.cli import launcher, panel

        if chosen.kind in (launcher.LOCAL, launcher.DEMO):
            device = (
                str(paths.BUILTIN_DEVICES / "mock.yaml")
                if chosen.kind == launcher.DEMO
                else chosen.detail
            )
            with launcher.local_launch(device, self._agent_port) as ready:
                connection.port = ready.port
                return panel.panel_url(ready.port)
        if chosen.kind == launcher.SETUP:
            return self._open_setup(connection)
        from armlab.cli import remote

        args = argparse.Namespace(
            host=chosen.name,
            remote_env=None,
            device=None,
            port=None,
            local_port=None,
            no_start=False,
            stop_on_exit=False,
            no_browser=True,
            setup=False,
        )
        ready = connection.stack.enter_context(remote.open_connection(args, web=True))
        connection.remote = ready
        return ready.url

    def _open_setup(self, connection: Connection) -> str:
        """A setup page on this computer, owned by the launcher (``armlab setup --web``)."""
        from armlab import oscompat
        from armlab.cli import panel
        from armlab.cli.daemon import status_json
        from armlab.config import DEFAULT_PORT

        port = self._agent_port or DEFAULT_PORT
        if status_json(port) is not None or not oscompat.port_free(port):
            raise LaunchError(f"Port {port} is in use. Stop what runs there or pass --port.")
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from armlab.cli import main; sys.exit(main(sys.argv[1:]))",
                "setup",
                "--web",
                "--no-open",
                "--exit-when-closed",
                "--port",
                str(port),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        connection.process = process  # type: ignore[attr-defined]
        connection.port = port
        connection.stack.callback(_stop_child, process)
        deadline = time.monotonic() + SETUP_START_TIMEOUT_S
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise LaunchError("The setup page could not start. Run `armlab setup --web`.")
            try:
                return panel.panel_url(port)
            except (OSError, ValueError):
                time.sleep(0.2)
        raise LaunchError("The setup page did not answer. Run `armlab setup --web`.")

    def _fresh_link(self, connection: Connection) -> str:
        """A new one-time link for what is already open (a link works only once)."""
        from armlab.cli import panel

        if connection.remote is not None:
            from armlab.cli import remote

            ready = connection.remote
            return remote._pair_remote(ready.spec, ready.tunnel, web=True)  # type: ignore[attr-defined]
        assert connection.port is not None
        return panel.panel_url(connection.port)

    def _recording(self, connection: Connection) -> bool | None:
        """Only a tunnel matters: a local agent keeps running whatever the launcher does."""
        if connection.remote is None or not self._alive(connection):
            return False
        from armlab.cli import remote

        try:
            probe = remote.probe_remote(connection.remote.spec, web=True)  # type: ignore[attr-defined]
        except LaunchError:
            return None
        return probe.get("recording")

    def _close(self, connection: Connection) -> None:
        recording = self._recording(connection)
        if recording is not False:
            raise LaunchError(
                "The remote agent is recording (or its state could not be read). Its tunnel is "
                "left open: closing it would discard the episode. Finish the recording first.",
                409,
            )
        connection.stack.close()
        if self.current is connection:
            self.current = None

    def close(self) -> None:
        if not self._lock.acquire(blocking=False):
            raise LaunchError("Another choice is being opened. Wait for it.", 409)
        try:
            if self.current is not None:
                self._close(self.current)
        finally:
            self._lock.release()

    def shutdown(self) -> None:
        """On exit: release what the launcher owns. The agents themselves keep running."""
        current, self.current = self.current, None
        if current is not None:
            current.stack.close()


def _stop_child(process: subprocess.Popen) -> None:
    with contextlib.suppress(OSError):
        if process.stdin is not None:
            process.stdin.close()  # the setup page exits when its stdin closes
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


# -------------------------------------------------------------------- web app


def create_launcher_app(controller: Controller, sessions: PanelSessions) -> FastAPI:
    app = FastAPI(title="arm-lab launcher", docs_url=None, redoc_url=None)
    app.state.request_exit = None

    def answer(data: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})

    async def body(request: Request) -> dict:
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "launcher.html",
            headers={"Cache-Control": "no-store", "Content-Security-Policy": POLICY},
        )

    @app.post("/api/session")
    async def start_session(request: Request) -> JSONResponse:
        host = request.headers["host"]
        cookie_name = sessions.cookie_name(host)
        cookie = request.cookies.get(cookie_name, "")
        code = (await body(request)).get("ticket")
        if code is not None:
            cookie = sessions.pair(code, host, cookie) if isinstance(code, str) else None
        browser = sessions.browser(cookie, host) if cookie else None
        if browser is None or (
            code is None
            and not secrets.compare_digest(
                request.headers.get(BROWSER_HEADER, "").encode(), browser.proof.encode()
            )
        ):
            return answer({"error": "Open a fresh link with armlab open --web."}, 401)
        token = sessions.new_tab(browser)
        if token is None:
            return answer({"error": "too many tabs"}, 429)
        response = answer({"tab": token, "proof": browser.proof})
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/api")
        return response

    def failed(exc: LaunchError) -> JSONResponse:
        status = exc.code if exc.code in (409,) else 400
        return answer({"error": mask(str(exc))}, status)

    @app.get("/api/choices")
    async def list_choices() -> JSONResponse:
        try:
            return answer(await run_in_threadpool(controller.listing))
        except ValueError as exc:
            return answer({"error": mask(str(exc))}, 400)

    @app.post("/api/open")
    async def open_choice(request: Request) -> JSONResponse:
        wanted = (await body(request)).get("id")
        if not isinstance(wanted, str) or len(wanted) > 200:
            return answer({"error": "choose an entry from the list"}, 400)
        try:
            return answer(await run_in_threadpool(controller.open, wanted))
        except LaunchError as exc:
            return failed(exc)
        except (OSError, ValueError) as exc:
            log.warning("open %s failed: %s", wanted, type(exc).__name__)
            return answer({"error": "Opening failed. See the launcher terminal."}, 400)

    @app.post("/api/close")
    async def close_choice() -> JSONResponse:
        try:
            await run_in_threadpool(controller.close)
        except LaunchError as exc:
            return failed(exc)
        return answer({"ok": True})

    @app.post("/api/exit")
    async def exit_launcher() -> JSONResponse:
        try:
            await run_in_threadpool(controller.close)
        except LaunchError as exc:
            return failed(exc)
        if app.state.request_exit is not None:
            app.state.request_exit()
        return answer({"ok": True})

    def refusal(scope: Scope) -> JSONResponse | None:
        request = Request(scope)
        host = request.headers.get("host")
        if not host or not loopback_host(host):
            return answer({"error": "forbidden: not this computer"}, 403)
        path = request.url.path
        if not path.startswith("/api/"):
            return None
        origin = request.headers.get("origin")
        if request.method != "GET" and origin != f"http://{host.lower()}":
            return answer({"error": "forbidden: launcher origin required"}, 403)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            return answer({"error": "forbidden: launcher origin required"}, 403)
        if path == "/api/session":
            return None
        browser = sessions.browser(request.cookies.get(sessions.cookie_name(host), ""), host)
        if browser is None or sessions.tab(request.headers.get(TAB_HEADER, ""), browser) is None:
            return answer({"error": "Open a fresh link with armlab open --web."}, 401)
        return None

    class Gate:
        """Loopback host, exact origin, pairing and a small body, before any route runs."""

        def __init__(self, inner: ASGIApp) -> None:
            self.inner = inner

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.inner(scope, receive, send)
                return
            refused = refusal(scope)
            if refused is None:
                length = dict(scope.get("headers") or []).get(b"content-length", b"0")
                if not length.isdigit() or int(length) > MAX_BODY_BYTES:
                    refused = answer({"error": "request too large"}, 413)
            if refused is not None:
                await refused(scope, receive, send)
                return

            received = 0

            async def limited() -> Message:
                nonlocal received
                message = await receive()
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    raise ValueError("request body too large")
                return message

            async def with_headers(message: Message) -> None:
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)
                    headers["X-Content-Type-Options"] = "nosniff"
                    headers["Cross-Origin-Resource-Policy"] = "same-origin"
                    headers["Referrer-Policy"] = "no-referrer"
                await send(message)

            await self.inner(scope, limited, with_headers)

    app.add_middleware(Gate)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


# -------------------------------------------------------------------- command


def serve(args: argparse.Namespace) -> int:
    import socket

    import uvicorn

    from armlab.agent.__main__ import _agent_server

    sessions = PanelSessions()
    controller = Controller(args.port)
    app = create_launcher_app(controller, sessions)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":
        # As uvicorn does: a port left in TIME_WAIT by the last run is free again. (On Windows
        # this option would let another program take a port that is in use.)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", args.web_port or 0))
    except OSError:
        sock.close()
        print(f"error: port {args.web_port} is in use; pass another --web-port", file=sys.stderr)
        return 1
    port = sock.getsockname()[1]
    visible = f"127.0.0.1:{port}"
    link = f"http://{visible}/#pair={sessions.issue(visible)}"

    def on_started() -> None:
        print(f"arm-lab start page: http://{visible}/  (Ctrl-C or Exit closes what it opened)")
        if args.no_browser:
            print(f"One-time link (expires in 90 seconds): {link}", flush=True)
        else:
            import webbrowser

            threading.Thread(target=webbrowser.open, args=(link,), daemon=True).start()

    server = _agent_server(
        uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=2),
        on_started,
    )
    app.state.request_exit = lambda: setattr(server, "should_exit", True)
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    finally:
        controller.shutdown()
        sessions.clear()
        sock.close()
    return 0

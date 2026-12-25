"""``armlab open``: the device list on this computer, which opens a device's panel in its tab.

It lists the same choices as the terminal menu (``armlab.cli.launcher.choices``) and opens them
with the same code (``local_launch``, ``remote.open_connection``). The page never sends a path,
a command or a port: only the id of a listed choice. It controls no arm and has no WebSocket.

The launcher owns the SSH tunnel it opened and closes it on Close, Exit or Ctrl-C. Agents keep
running, except that choosing another device on this computer stops an idle agent whose arms are
disconnected. A tunnel to an agent
that is recording is not closed from here: when the last panel goes away the agent discards
the episode in progress.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import secrets
import sys
import threading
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


def page_label(choice) -> str:
    """The terminal label without the part that is a heading on the page."""
    from armlab.cli import launcher

    if choice.kind == launcher.DEMO:
        return "Demo with mock arms"
    name = choice.label.split(" · ", 1)[-1]
    return "Set up a device" if choice.kind == launcher.SETUP else name


@dataclass
class Connection:
    """What the launcher opened and must close again."""

    choice: str
    label: str
    kind: str
    stack: contextlib.ExitStack = field(default_factory=contextlib.ExitStack)
    remote: object | None = None  # remote.RemoteReady while a tunnel is open


class Controller:
    """One operation at a time. Every open goes through the shared launch code."""

    def __init__(
        self,
        agent_port: int | None = None,
        *,
        web_port: int | None = None,
        auto: str | None = None,
        mock_setup: bool = False,
    ) -> None:
        self._agent_port = agent_port
        self._web_port = web_port  # goes into panel links, so "Change device" can come back
        self._auto = auto  # opened by the page itself, once
        self._mock_setup = mock_setup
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
                "label": page_label(c),
                # Device files are shown by name only: the page is not told local paths.
                "detail": mask_paths(c.detail, paths.config_dir()) if c.kind != "local" else "",
                "source": c.source,
            }
            for c in items
        ]
        current = self.current
        open_now = None
        if current is not None:
            # After a first setup the open choice is the device that was saved.
            chosen = launcher.current_choice(*current.choice.split(":", 1), items)
            open_now = {
                "id": choice_id(chosen.kind, chosen.name) if chosen else None,
                "label": chosen.label if chosen else current.label,
                "kind": current.kind,
                "alive": self._alive(current),
            }
        auto, self._auto = self._auto, None
        if auto not in [row["id"] for row in rows]:
            auto = None
        last = launcher.last_choice()
        return {
            "choices": rows,
            "current": open_now,
            "auto": auto,
            "last": choice_id(last.kind, last.name) if last else None,
        }

    @staticmethod
    def _alive(connection: Connection) -> bool:
        remote = connection.remote
        return remote is None or remote.tunnel.poll() is None  # type: ignore[attr-defined]

    def _find(self, wanted: str):
        from armlab.cli import launcher

        for c in launcher.choices():
            if choice_id(c.kind, c.name) == wanted:
                return c
        raise LaunchError("That choice is not in the list any more. Reload the page.", 2)

    # ---------------------------------------------------------------- open/close

    def open(self, wanted: str, *, switch: bool = True) -> dict:
        """``switch``: the user clicked this choice, so an idle agent of another local device may
        be stopped for it. Opening the last device by itself never stops anything."""
        from armlab.cli import launcher

        if not self._lock.acquire(blocking=False):
            raise LaunchError("Another choice is being opened. Wait for it.", 409)
        try:
            chosen = self._find(wanted)
            current = self.current
            if (
                current is not None
                and current.remote is not None
                and current.choice == wanted
                and self._alive(current)
            ):
                return {"url": self._link(self._fresh_link(current)), "label": current.label}
            if current is not None:
                self._close(current)
            connection = Connection(wanted, chosen.label, chosen.kind)
            try:
                url = self._link(self._open(chosen, connection, switch))
            except launcher.OtherDevice as exc:
                connection.stack.close()
                raise LaunchError(
                    f"{exc.device!r} is running on this computer. "
                    + (
                        "Disconnect its arms in its panel, then choose again."
                        if switch
                        else "Choose a device to switch."
                    )
                ) from exc
            except BaseException:
                connection.stack.close()
                raise
            self.current = connection
            launcher.remember(chosen.kind, chosen.name)
            return {"url": url, "label": chosen.label}
        finally:
            self._lock.release()

    def _link(self, url: str) -> str:
        return url if self._web_port is None else f"{url}&launcher={self._web_port}"

    def _open(self, chosen, connection: Connection, switch: bool) -> str:
        from armlab.cli import launcher, panel

        if chosen.kind != launcher.REMOTE:
            device = {
                launcher.DEMO: str(paths.BUILTIN_DEVICES / "mock.yaml"),
                launcher.SETUP: None,  # the agent itself starts in setup when there is no device
            }.get(chosen.kind, chosen.detail)
            with launcher.local_launch(
                device,
                self._agent_port,
                setup=chosen.kind == launcher.SETUP,
                switch=switch,
                mock_setup=self._mock_setup,
            ) as ready:
                return panel.panel_url(ready.port)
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

    def _fresh_link(self, connection: Connection) -> str:
        """A new one-time link through the tunnel that is already open (a link works only once)."""
        from armlab.cli import remote

        ready = connection.remote
        return remote._pair_remote(
            ready.spec,  # type: ignore[attr-defined]
            ready.tunnel,  # type: ignore[attr-defined]
            web=True,
            allow_setup="mode" in ready.probe,  # type: ignore[attr-defined]
        )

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
            return answer({"error": "Run armlab open again for a fresh link."}, 401)
        token = sessions.new_tab(browser)
        if token is None:
            return answer({"error": "too many tabs"}, 429)
        response = answer({"tab": token, "proof": browser.proof})
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/api")
        return response

    def failed(exc: LaunchError) -> JSONResponse:
        status = exc.code if exc.code in (409,) else 400
        return answer({"error": mask(mask_paths(str(exc), paths.config_dir()))}, status)

    @app.get("/api/choices")
    async def list_choices() -> JSONResponse:
        try:
            return answer(await run_in_threadpool(controller.listing))
        except ValueError as exc:
            return answer({"error": mask(str(exc))}, 400)

    @app.post("/api/open")
    async def open_choice(request: Request) -> JSONResponse:
        asked = await body(request)
        wanted = asked.get("id")
        if not isinstance(wanted, str) or len(wanted) > 200:
            return answer({"error": "choose an entry from the list"}, 400)
        try:
            switch = asked.get("auto") is not True
            return answer(await run_in_threadpool(controller.open, wanted, switch=switch))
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
            return answer({"error": "Run armlab open again for a fresh link."}, 401)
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
    from armlab.cli import launcher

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
    last = None if args.web or args.choose else launcher.last_choice()
    sessions = PanelSessions()
    controller = Controller(
        args.port,
        web_port=port,
        auto=choice_id(last.kind, last.name) if last else None,
        mock_setup=args.mock_setup,
    )
    app = create_launcher_app(controller, sessions)
    visible = f"127.0.0.1:{port}"
    link = f"http://{visible}/#pair={sessions.issue(visible)}"

    def on_started() -> None:
        if last is not None:
            print(f"Opening {last.label}. Another device: Change device, or armlab open --choose.")
        print(
            "Keep this terminal open. Ctrl-C closes the device list and any SSH tunnel it opened;"
        )
        print("agents keep running (stop the one on this computer with armlab stop).")
        if args.no_browser:
            print(f"One-time link (expires in 90 seconds): {link}", flush=True)
        else:
            import webbrowser

            threading.Thread(target=webbrowser.open, args=(link,), daemon=True).start()

    server = _agent_server(
        uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=2),
        on_started,
        release=lambda: None,  # the list holds no arm
        stop=lambda: None,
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

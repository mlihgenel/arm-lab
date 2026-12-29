"""FastAPI app: REST commands, status WebSocket and the static UI (docs/protocol.md).

The app talks to the hardware worker only through the duck-typed ``WorkerLike`` protocol.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import contextlib
import dataclasses
import functools
import hashlib
import json
import logging
import mimetypes
import re
import secrets
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from armlab import (
    evaluation,
    hfjobs,
    hub,
    hublogin,
    modelload,
    policykinds,
    policymodels,
    targets,
    training,
    trainruns,
)
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.assistant.room import Refused as AssistantRefused
from armlab.assistant.scenes import MadeBy
from armlab.cli.daemon import STOP_TOKEN_HEADER
from armlab.config import DeviceConfig, SafetyConfig
from armlab.dataset_revision import commit_id
from armlab.datasetsummary import DatasetSummary
from armlab.jobs import DatasetBusy, busy_dataset, mask, mask_job
from armlab.jobs.manager import JobManager, Refused, ReviewAgain
from armlab.protocol import (
    SCHEMA_VERSION,
    WS_NONCE_MAX_DIGITS,
    WS_PING_PREFIX,
    WS_PONG_PREFIX,
    WS_RTT_INTERVAL_S,
    Ack,
    Command,
    CommandType,
    ErrorCode,
    ErrorMsg,
    PendingCommand,
    RobotDescription,
    StatusSnapshot,
)
from armlab.recording import DatasetConflict
from armlab.replay import ReplayUnsupported
from armlab.robots import SO101
from armlab.setupmode import Wizard, WizardError
from armlab.sim import gripperview, scenefile
from armlab.sim import settings as sim_settings
from armlab.sim.scene import SCENES
from armlab.sim.scene3d import describe
from armlab.sim.scenefile import SceneError
from armlab.sim.scenestore import SceneConflict, SceneNotFound, SceneStore
from armlab.takepreview import pack
from armlab.targets import load_targets, targets_file
from armlab.web import assistant, chat, episodes, live, page, simepisodes, simexam
from armlab.web.doctor import DoctorCache
from armlab.web.mergecheck import MergeCheck
from armlab.web.scenechecks import SceneCheck
from armlab.web.sessions import (
    BROWSER_HEADER,
    PANEL_HEADER,
    PANEL_PROTOCOL,
    SUBPROTOCOL,
    TAB_HEADER,
    PanelSessions,
    Tab,
    loopback_host,
)

STATIC_DIR = Path(__file__).parent / "static"
# Requests carry small JSON. Without a limit, one unauthenticated 400 MiB body grew the agent by
# 290 MB and stalled the control loop for 290 ms; pairing needs far less than the rest.
MAX_BODY_BYTES = 64 * 1024
SMALL_BODY_BYTES = 4 * 1024
TRAINING_LOOK_S = 300.0  # between two looks for trainings that other computers started
TRAINING_REFRESH_S = 30.0  # without a network each training would wait on its own
SMALL_BODY_PATHS = frozenset({"/api/session", "/api/pairing"})


class BodyLimit:
    """Refuse a request body above its limit (413) before the application sees any of it.

    Bodies are small JSON, so the whole body is read here (counting chunked bodies too) and
    handed to the application unchanged."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = SMALL_BODY_BYTES if scope["path"] in SMALL_BODY_PATHS else MAX_BODY_BYTES
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = limit + 1
                if declared > limit:
                    await _too_large(send)
                    return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":  # the client went away
                return
            body += message.get("body", b"")
            if len(body) > limit:
                await _too_large(send)
                return
            if not message.get("more_body", False):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()  # later calls wait for the disconnect, as before

        await self.app(scope, replay, send)


async def _too_large(send) -> None:
    body = json.dumps({"ok": False, "error": "request body too large"}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"connection", b"close")],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _parse_json(raw: bytes) -> Any:
    """``json.loads`` whose only failure is ValueError (deep nesting raised RecursionError: 500)."""
    try:
        return json.loads(raw)
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None


# Windows reads MIME types from the registry, where .js is sometimes text/plain; with nosniff
# (below) the browser would then refuse to run the panel's scripts. Python also lacks some of
# these on its own (.mjs, .glb, .woff2 depend on the version and the OS).
MIME_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".png": "image/png",
    ".json": "application/json",
    ".glb": "model/gltf-binary",
    ".woff2": "font/woff2",
    ".wasm": "application/wasm",
}
for _ext, _type in MIME_TYPES.items():
    mimetypes.add_type(_type, _ext)
PUSH_INTERVAL_S = 0.1  # WS status push period (~10 Hz)
CMD_TIMEOUT_S = 2.0  # max wait for the worker to answer a command
COMMAND_HISTORY_SIZE = 256
log = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}
IMMUTABLE = "public, max-age=31536000, immutable"
NO_FRAME_DETAIL = "No camera image (not connected or frame is stale)."
PREVIEW_OFF_DETAIL = "Live preview is off or the camera is not connected."
MJPEG_BOUNDARY = "frame"
NO_BUILD = (
    '<!doctype html><html lang="en"><title>arm-lab</title><h1>The panel is not compiled</h1>'
    "<p>This copy of arm-lab comes without the files of the panel. To make them, run "
    "<code>npm ci &amp;&amp; npm run build</code> in <code>web/</code> and reload this page.</p>"
    '<p>Until then, <a href="/old">open the old panel</a>.</p>'
    '<script src="/static/js/nobuild.js"></script></html>'
)
# A browser opens at most six connections to one address and each stream keeps one. The rest stay
# free for requests: with six streams the browser held back POST /api/estop.
MJPEG_PER_BROWSER = 4
TOO_MANY_STREAMS_DETAIL = "The live view is open in other tabs. Close one to see it here."
# The stream sleeps until the encoder announces a new frame (no per-client polling: a 5 ms poll
# cost ~18 % of a Jetson Orin core per viewer). This is only the longest sleep, so mode changes and
# disconnects are still noticed.
MJPEG_POLL_S = 0.1
MJPEG_IDLE_TIMEOUT_S = 3.0  # end the stream if no new frame arrives for this long


class WorkerLike(Protocol):
    def submit(self, cmd: Command) -> concurrent.futures.Future[Ack | ErrorMsg]: ...
    def request_stop(self, cmd_id: str) -> concurrent.futures.Future[Ack | ErrorMsg]: ...
    def request_estop(self, cmd_id: str) -> concurrent.futures.Future[Ack | ErrorMsg]: ...
    def snapshot(self) -> StatusSnapshot: ...
    def set_clients(self, n: int) -> None: ...
    def client_gone(self) -> None: ...
    def datasets(self) -> list[dict]: ...
    def delete_dataset(
        self, name: str, dataset_id: str | None = None
    ) -> Path: ...  # moves it to the trash
    def job_params(self, kind: str, dataset: str | None, params: dict) -> dict: ...
    def public_config(self) -> dict: ...
    def camera_jpeg(self) -> bytes | None: ...
    def take_preview(self, token: str | None) -> tuple[list[float], list[bytes]] | None: ...

    def preview_latest(self) -> tuple[int, bytes] | None: ...  # (seq, jpeg) of the live preview

    def preview_active(self) -> bool: ...  # camera connected and preview mode != off
    def preview_subscribe(self, callback: Callable[[], None]) -> Callable[[], None]: ...
    def extra_preview_latest(self, camera: str) -> tuple[int, bytes] | None: ...

    def extra_preview_subscribe(
        self, camera: str, *, width: int, fps: int, callback: Callable[[], None]
    ) -> Callable[[], None]: ...

    def live_pose(self) -> dict[str, dict] | None: ...  # of a simulated arm and its objects


# ---------------------------------------------------------------- request origin
# The agent listens on loopback, but a web page open in the user's browser can still reach it:
# - cross-site requests: a "simple" POST (text/plain body, no preflight) runs a command even
#   though the page cannot read the answer, and any page may open a WebSocket;
# - DNS rebinding: a site whose name resolves to 127.0.0.1 is then same-origin with the agent.
# So every request must name a loopback host, and a request that changes something (POST, the
# WebSocket) must come from the panel's own origin when the client sends one. Browsers always
# send Origin on such requests; command line tools (curl, `armlab stop`) send none.
def origin_problem(host: str | None, origin: str | None, changes_state: bool) -> str | None:
    """Why a request must be refused, or None. ``host`` and ``origin`` are the raw headers."""
    if not host or not loopback_host(host):
        return f"host {host!r} is not this computer"
    if changes_state and origin is not None and origin.lower() != f"http://{host.lower()}":
        return f"origin {origin!r} is not the panel"
    return None


async def _socket_tab(
    ws: WebSocket, sessions: PanelSessions | None
) -> tuple[Tab | None, str] | None:
    """The tab that opens a WebSocket and its token, or None when it was refused (and closed).
    Every WebSocket of the panel passes here. Without sessions (route tests) the tab is None."""
    problem = origin_problem(ws.headers.get("host"), ws.headers.get("origin"), True)
    if problem:
        log.warning("refused WebSocket: %s", problem)
        await ws.close(code=1008)  # before accept: the handshake gets HTTP 403
        return None
    if sessions is None:
        return None, ""
    host = ws.headers["host"]
    browser = sessions.browser(ws.cookies.get(sessions.cookie_name(host), ""), host)
    protocols = ws.scope["subprotocols"]
    if (
        ws.headers.get("origin") == f"http://{host.lower()}"
        and len(protocols) == 2
        and protocols[0] == SUBPROTOCOL
    ):
        tab = sessions.tab(protocols[1], browser)
        if tab is not None:
            return tab, protocols[1]
    await ws.close(code=1008)
    return None


def _json(model_or_dict: Any, status: int = 200) -> JSONResponse:
    if isinstance(model_or_dict, ErrorMsg):
        model_or_dict = model_or_dict.model_copy(update={"message": mask(model_or_dict.message)})
    content = (
        model_or_dict.model_dump(mode="json")
        if hasattr(model_or_dict, "model_dump")
        else model_or_dict
    )
    return JSONResponse(content, status_code=status, headers=_NO_STORE)


def _error(cmd_id: str, cmd: str, code: ErrorCode, message: str = "") -> ErrorMsg:
    return ErrorMsg(id=cmd_id, cmd=cmd, code=code, message=message)


def _command_result(
    fut: concurrent.futures.Future[Ack | ErrorMsg], cmd: Command
) -> Ack | ErrorMsg | PendingCommand:
    if not fut.done():
        return PendingCommand(id=cmd.id, cmd=cmd.type.value)
    if fut.cancelled():
        return _error(cmd.id, cmd.type.value, ErrorCode.CANCELLED, "Command was not executed.")
    try:
        return fut.result()
    except Exception as exc:
        return _error(cmd.id, cmd.type.value, ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")


async def _wait_tracked(fut: concurrent.futures.Future[Ack | ErrorMsg]) -> None:
    # Waiting must not implicitly cancel the worker future. Only an explicit cancel can
    # distinguish a command still in the queue from one already executing.
    wrapped = asyncio.wrap_future(fut)
    wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
    done, _ = await asyncio.wait({wrapped}, timeout=CMD_TIMEOUT_S)
    if not done:
        fut.cancel()


async def _await_future(
    fut: concurrent.futures.Future[Ack | ErrorMsg], cmd_id: str, cmd: str
) -> Ack | ErrorMsg:
    try:
        return await asyncio.wait_for(asyncio.wrap_future(fut), timeout=CMD_TIMEOUT_S)
    except TimeoutError:
        fut.cancel()
        return _error(cmd_id, cmd, ErrorCode.INTERNAL, "timeout")
    except Exception as exc:  # worker failed the future
        return _error(cmd_id, cmd, ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")


async def _dispatch(worker: WorkerLike, cmd: Command) -> Ack | ErrorMsg:
    """Route a validated command: stop/estop use the fast path, the rest the normal queue."""
    try:
        if cmd.type is CommandType.STOP:
            fut = worker.request_stop(cmd.id)
        elif cmd.type is CommandType.ESTOP:
            fut = worker.request_estop(cmd.id)
        else:
            fut = worker.submit(cmd)
    except Exception as exc:
        return _error(cmd.id, cmd.type.value, ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")
    return await _await_future(fut, cmd.id, cmd.type.value)


LOOP_LAG_INTERVAL_S = 0.1
LOOP_LAG_LOG_MS = 150


async def _watch_event_loop_lag() -> None:
    """Log when the asyncio loop is blocked (requests, MJPEG and /ws all stall together)."""
    while True:
        t = time.perf_counter()
        await asyncio.sleep(LOOP_LAG_INTERVAL_S)
        lag_ms = (time.perf_counter() - t - LOOP_LAG_INTERVAL_S) * 1000
        if lag_ms > LOOP_LAG_LOG_MS:
            log.warning("event loop stall: %.0f ms", lag_ms)


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    task = asyncio.create_task(_watch_event_loop_lag())
    if (assistant := getattr(app.state, "assistant", None)) is not None:
        assistant.open()
    try:
        yield
    finally:
        task.cancel()
        for name in ("merge_check", "scene_check", "clips", "dataset_summary"):
            if (check := getattr(app.state, name, None)) is not None:
                check.close()
        if (assistant := getattr(app.state, "assistant", None)) is not None:
            await assistant.close()
        app.state.hub_login.cancel()  # a code approved after this saves nothing
        if app.state.panel_sessions is not None:
            app.state.panel_sessions.clear()


def content_security_policy(html: str) -> str:
    """What the old panel's page may load: only the agent's own files. The one inline script is the
    import map for the 3D view, allowed by its hash. Alpine evaluates its attributes, hence
    'unsafe-eval'; it also sets inline styles."""
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
        for body in re.findall(
            r'<script type="importmap">(.*?)</script>', html.replace("\r\n", "\n"), re.S
        )
    ]
    return _policy(" ".join(["script-src 'self' 'unsafe-eval'", *hashes]))


def compiled_security_policy() -> str:
    """The panel of web/ is compiled: it needs neither inline scripts nor 'unsafe-eval'."""
    return "; ".join(
        [
            _policy("script-src 'self'"),
            "media-src 'self' blob:",  # episode clips, fetched with the tab's credential
        ]
    )


def _policy(scripts: str) -> str:
    return "; ".join(
        [
            "default-src 'self'",
            scripts,
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "font-src 'self'",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",  # no other page may frame the emergency stop and controls
        ]
    )


def _add_settings_routes(app: FastAPI, runtime: AgentRuntime) -> None:
    from armlab import recording, settings

    async def answer(call, request=None):
        try:
            args = ()
            if request is not None:
                body = _parse_json(await request.body())
                if not isinstance(body, dict):
                    raise ValueError
                args = (body,)
            return _json({"ok": True, **await run_in_threadpool(call, *args)})
        except (settings.Conflict, RuntimeConflict) as exc:
            return _json({"ok": False, "error": str(exc)}, 409)
        except FileExistsError:
            return _json({"ok": False, "error": "A dataset with this name already exists."}, 409)
        except FileNotFoundError:
            return _json({"ok": False, "error": "The entry no longer exists."}, 404)
        except (ValueError, OverflowError):
            return _json({"ok": False, "error": "Check the settings and selected folders."}, 400)
        except OSError:
            return _json({"ok": False, "error": "Could not access the local files."}, 409)

    @app.get("/api/settings")
    async def get_settings():
        return await answer(runtime.read_settings)

    @app.post("/api/sim")
    async def set_sim(request: Request):
        def switch(body):
            if body.keys() != {"sim"} or not isinstance(body["sim"], bool):
                raise ValueError("sim must be true or false")
            return runtime.set_sim(body["sim"])

        return await answer(switch, request)

    @app.post("/api/target")
    async def switch_target(request: Request) -> JSONResponse:
        """Park, let go and change to the other arm; how far it is stands in the status."""
        try:
            body = _parse_json(await request.body())
        except ValueError:
            body = None
        if (
            not isinstance(body, dict)
            or body.keys() - {"scene", "undo"} != {"to", "leave"}
            or not isinstance(body.get("scene", ""), str)
            or not isinstance(body.get("undo", ""), str)
            or ("undo" in body and (body.get("to") != "sim" or "scene" in body))
            or body["to"] not in ("sim", "real")
            or body["leave"] not in ("rest", "release", None)
        ):
            error = "to: sim or real; leave: rest, release, null; scene: a name, or left out"
            return _json({"ok": False, "error": error}, 400)
        try:
            found = await run_in_threadpool(
                runtime.switch_target,
                body["to"],
                body["leave"],
                body.get("scene"),
                undo=body.get("undo"),
            )
        except RuntimeConflict as exc:
            code = getattr(exc, "code", "unavailable")
            return _json({"ok": False, "error": str(exc), "code": code}, 409)
        return _json({"ok": True, "switch": found}, 202)

    @app.post("/api/settings/device")
    async def save_device(request: Request):
        def save(body):
            if body.keys() != {"changes", "revision"}:
                raise ValueError
            return runtime.save_settings(body["changes"], body["revision"])

        return await answer(save, request)

    @app.post("/api/settings/training")
    async def save_training(request: Request):
        def save(body):
            if body.keys() - {"max_job_usd", "revision", "confirm_increase"}:
                raise ValueError
            return runtime.save_training_limit(
                body.get("max_job_usd"), body.get("revision"), body.get("confirm_increase")
            )

        return await answer(save, request)

    def same_trash(root: Path, seen: str, held: int | None = None) -> None:
        if seen != settings.folder_token(root, held):
            raise RuntimeConflict("The dataset folder changed. Look at its trash again.")

    def seen_root(worker, seen) -> Path:
        """The folder in use, when it is the one whose trash was on the page: another folder can
        hold an entry of the same name."""
        root = Path(worker.device.datasets.write_root).expanduser().resolve()
        if not isinstance(seen, str) or not seen:
            raise ValueError
        same_trash(root, seen)
        return root

    @app.post("/api/trash/restore")
    async def restore(request: Request):
        def move(body):
            if body.keys() != {"entry", "root"}:
                raise ValueError
            with runtime.operation() as worker:
                root = seen_root(worker, body["root"])
                _, name, _ = settings.trash_entry(root, body["entry"])
                if not runtime.jobs:
                    raise RuntimeConflict("Restore requires a managed agent.")
                with runtime.jobs.exclusive(name, thorough=True) as free:
                    if not free or (worker.recording_dataset() or "").casefold() == name.casefold():
                        raise RuntimeConflict("The dataset is busy.")
                    if (root / name).is_symlink():
                        raise FileExistsError
                    recording.restore_dataset(root, body["entry"])
                    return {"name": name}

        return await answer(move, request)

    @app.post("/api/trash/empty")
    async def empty(request: Request):
        def delete(body):
            entries = body.get("entries")
            if body.keys() != {"entries", "root"} or not isinstance(entries, list):
                raise ValueError
            with runtime.operation() as worker:
                root = seen_root(worker, body["root"])
                for entry in entries:
                    settings.trash_entry(root, entry)
                chosen = list(dict.fromkeys(entries))
                check = functools.partial(same_trash, root, body["root"])
                return {"deleted": recording.empty_trash(root, chosen, check)}

        return await answer(delete, request)


def _add_login_routes(
    app: FastAPI, login: hublogin.HubLogin, sessions: PanelSessions | None
) -> None:
    """Sign-in to Hugging Face with a code. No request or answer carries a token."""

    async def answer(call: Callable[[], dict | None]) -> JSONResponse:
        try:
            return _json({"ok": True, **(await run_in_threadpool(call) or {})})
        except Refused as exc:
            return _json({"ok": False, "error": str(exc)}, 409)

    @app.get("/api/hub/login")
    async def login_status(request: Request) -> JSONResponse:
        shown = await run_in_threadpool(login.status)
        if sessions is not None and not sessions.controls(request.state.panel_tab):
            shown.update(user_code=None, url=None)  # who approves the code chooses the account
        return _json(shown)

    @app.post("/api/hub/login")
    async def login_start() -> JSONResponse:
        return await answer(login.start)

    @app.post("/api/hub/login/cancel")
    async def login_cancel() -> JSONResponse:
        login.cancel()
        return await answer(login.status)

    @app.post("/api/hub/logout")
    async def logout() -> JSONResponse:
        return await answer(login.sign_out)


def _add_setup_routes(app: FastAPI, runtime: AgentRuntime) -> None:
    """The first-run wizard (setup mode only). Reads need a paired tab; every POST needs the
    operator's tab, like any other change (see ``refusal``)."""

    async def body_of(request: Request) -> dict:
        mode = runtime.mode_info()
        if not mode["setup"] or mode["transitioning"]:
            raise RuntimeConflict("The agent is not ready for setup requests.")
        try:
            body = _parse_json(await request.body())
        except ValueError:
            raise WizardError("the request is not valid JSON") from None
        if not isinstance(body, dict):
            raise WizardError("the request must be a JSON object")
        return body

    async def answer(call, *args) -> JSONResponse:
        try:
            return _json({"ok": True, **(await run_in_threadpool(call, *args))})
        except RuntimeConflict as exc:
            return _json({"ok": False, "error": str(exc)}, 409)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)

    async def wizard_answer(method, *args) -> JSONResponse:
        return await answer(runtime.wizard_call, method, *args)

    def bad_stops(body: dict) -> JSONResponse | None:
        """``stops``: how many stops the panel knew of when the person pressed."""
        stops = body.get("stops")
        if stops is None or (isinstance(stops, int) and not isinstance(stops, bool)):
            return None
        return _json({"ok": False, "error": "stops must be a whole number"}, 400)

    @app.post("/api/setup/begin")
    async def setup_begin() -> JSONResponse:
        return await answer(runtime.begin_setup)

    @app.post("/api/setup/cancel")
    async def setup_cancel() -> JSONResponse:
        return await answer(runtime.cancel_setup)

    @app.get("/api/setup/ports")
    async def setup_ports() -> JSONResponse:
        return await wizard_answer("state")

    @app.post("/api/setup/ports/identify")
    async def setup_identify(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await wizard_answer("identify", str(body.get("role", "")), str(body.get("step", "")))

    @app.post("/api/setup/ports/choose")
    async def setup_choose(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        follower, leader = str(body.get("follower", "")), str(body.get("leader", ""))
        return await wizard_answer("choose", follower, leader)

    @app.post("/api/setup/ports/reset")
    async def setup_reset() -> JSONResponse:
        return await wizard_answer("reset_ports")

    @app.get("/api/setup/cameras")
    async def setup_cameras() -> JSONResponse:
        return await wizard_answer("cameras")

    @app.post("/api/setup/cameras/find")
    async def setup_find_cameras() -> JSONResponse:
        return await wizard_answer("find_cameras")

    @app.post("/api/setup/camera/preview")
    async def setup_preview(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await wizard_answer("preview", body)

    @app.get("/api/setup/calibration")
    async def setup_calibration() -> JSONResponse:
        return await wizard_answer("calibration")

    @app.post("/api/setup/calibration/dirs")
    async def setup_add_calibration_dir(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await wizard_answer("add_calibration_dir", body.get("path", ""))

    @app.post("/api/setup/calibration/check")
    async def setup_check_calibration(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await wizard_answer("check_calibration", str(body.get("role", "")))

    @app.get("/api/setup/calibration/span")
    async def setup_calibration_span(follower_id: str = "", leader_id: str = "") -> JSONResponse:
        return await wizard_answer("calibration_span", follower_id, leader_id)

    @app.get("/api/setup/devices")
    async def setup_devices() -> JSONResponse:
        return await wizard_answer("devices")

    @app.post("/api/setup/calibrate/start")
    async def setup_calibrate_start(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        attempt = body.get("attempt")
        if attempt is not None and not isinstance(attempt, str):
            return _json({"ok": False, "error": "attempt must be a string"}, 400)
        if wrong := bad_stops(body):
            return wrong
        return await wizard_answer(
            "calibrate_start", str(body.get("role", "")), attempt, body.get("stops")
        )

    async def attempt_of(request: Request) -> str | None | JSONResponse:
        """The optional `attempt` of a request whose body may be empty, or the refusal."""
        raw = await request.body()
        if not raw.strip():
            return None
        mode = runtime.mode_info()
        if not mode["setup"] or mode["transitioning"]:
            raise RuntimeConflict("The agent is not ready for setup requests.")
        try:
            body = _parse_json(raw)
        except ValueError:
            return _json({"ok": False, "error": "the request is not valid JSON"}, 400)
        if not isinstance(body, dict):
            return _json({"ok": False, "error": "the request must be a JSON object"}, 400)
        raw_attempt = body.get("attempt")
        if raw_attempt is not None and not isinstance(raw_attempt, str):
            return _json({"ok": False, "error": "attempt must be a string"}, 400)
        return raw_attempt

    @app.post("/api/setup/calibrate/home")
    async def setup_calibrate_home(request: Request) -> JSONResponse:
        attempt = await attempt_of(request)
        if isinstance(attempt, JSONResponse):
            return attempt
        return await wizard_answer("calibrate_home", attempt)

    @app.post("/api/setup/calibrate/finish")
    async def setup_calibrate_finish(request: Request) -> JSONResponse:
        attempt = await attempt_of(request)
        if isinstance(attempt, JSONResponse):
            return attempt
        return await wizard_answer("calibrate_finish", attempt)

    @app.post("/api/setup/calibrate/save")
    async def setup_calibrate_save(request: Request) -> JSONResponse:
        attempt = await attempt_of(request)
        if isinstance(attempt, JSONResponse):
            return attempt
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await wizard_answer(
            "calibrate_save", str(body.get("id", "")), body.get("overwrite") is True, attempt
        )

    @app.post("/api/setup/calibrate/cancel")
    async def setup_calibrate_cancel(request: Request) -> JSONResponse:
        attempt = await attempt_of(request)
        if isinstance(attempt, JSONResponse):
            return attempt
        return await wizard_answer("calibrate_cancel", "Cancelled", attempt)

    @app.get("/api/setup/calibrate/status")
    async def setup_calibrate_status(
        attempt: str | None = None, stops: int | None = None
    ) -> JSONResponse:
        return await wizard_answer("calibrate_status", attempt, stops)

    @app.post("/api/setup/calibration/write")
    async def setup_write_calibration(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        sha256 = body.get("sha256")
        if sha256 is not None and not isinstance(sha256, str):
            return _json({"ok": False, "error": "sha256 must be a string"}, 400)
        if wrong := bad_stops(body):
            return wrong
        return await wizard_answer(
            "write_calibration_file",
            str(body.get("role", "")),
            str(body.get("id", "")),
            None if body.get("path") is None else str(body["path"]),
            sha256,
            body.get("stops"),
        )

    @app.post("/api/setup/save")
    async def setup_save(request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
        except WizardError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        return await answer(runtime.save, body)


def _add_job_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager) -> None:
    def reply(status: int, **body) -> JSONResponse:
        if "error" in body:
            body["error"] = mask_job(body["error"], {}, jobs.store.folder)
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    @app.get("/api/jobs")
    async def list_jobs(limit: int = 50) -> JSONResponse:
        records = await run_in_threadpool(jobs.store.list)
        fields = ("id", "kind", "dataset", "state", "progress", "phase", "message", "created_at")
        visible = []
        for record in records[: max(1, limit)]:
            row = {}
            for key in fields:
                value = record.get(key)
                row[key] = (
                    mask_job(value, record, jobs.store.folder) if isinstance(value, str) else value
                )
            # the parts of a result the panel needs: upload commit, or exam round
            result = record.get("result")
            row["revision"] = (
                commit_id(result.get("revision")) if isinstance(result, dict) else None
            )
            round_id = result.get("round") if isinstance(result, dict) else None
            row["round"] = round_id if isinstance(round_id, str) else None
            # and the one part of a request: which dataset to open; never its path or target
            params = record.get("params")
            dataset_id = params.get("dataset_id") if isinstance(params, dict) else None
            row["dataset_id"] = dataset_id if isinstance(dataset_id, str) else None
            # what a merge is made of, by name
            names = params.get("names") if isinstance(params, dict) else None
            names = names if isinstance(names, list) else []
            row["sources"] = [name for name in names if isinstance(name, str)] or None
            visible.append(row)
        return reply(200, jobs=visible)

    async def job_request(request: Request) -> tuple[str, str | None, dict]:
        try:
            body = _parse_json(await request.body())
            if not isinstance(body, dict) or body.keys() - {
                "kind",
                "dataset",
                "dataset_id",
                "params",
            }:
                raise ValueError
            kind, dataset, params = body["kind"], body.get("dataset"), body.get("params", {})
            if not isinstance(kind, str) or not isinstance(params, dict):
                raise TypeError
            if "dataset_id" in params:
                raise ValueError
            if "dataset_id" in body:
                if not isinstance(body["dataset_id"], str) or not body["dataset_id"]:
                    raise ValueError
                params["dataset_id"] = body["dataset_id"]
            return kind, dataset, params
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("body must be {kind, dataset, params}") from exc

    @app.post("/api/jobs/preview")
    async def preview_job(request: Request) -> JSONResponse:
        try:
            kind, dataset, params = await job_request(request)
            inspect = {"ssh_send": targets.preview, "hub_push": hub.preview}.get(kind)
            if inspect is None or "approval" in params:
                return reply(400, error="select a transfer to preview")

            def preview():
                with runtime.operation() as worker:
                    return inspect(worker.job_params(kind, dataset, params))

            return reply(200, plan=await run_in_threadpool(preview))
        except (RuntimeError, OSError, ValueError) as exc:
            return reply(409, error=str(exc))
        except ImportError:
            return reply(503, error="The transfer dependency is missing on the robot computer.")

    @app.post("/api/jobs")
    async def submit_job(request: Request) -> JSONResponse:
        try:
            kind, dataset, params = await job_request(request)

            def submit() -> dict:
                with runtime.operation() as worker:
                    options = worker.job_params(kind, dataset, params)
                    if kind == "hub_push" and "approval" in options:
                        jobs.ensure_ready()  # before hashing and asking the Hub
                        approval = options["approval"]
                        try:
                            current = hub.preview(options)
                        except (RuntimeError, OSError, ValueError, ImportError):
                            raise ReviewAgain(
                                "Could not confirm account or destination — review again"
                            ) from None
                        if current["approval"] != approval:
                            raise ReviewAgain("The account or destination changed — review again")
                    return jobs.submit(kind, dataset, options)

            record = await run_in_threadpool(submit)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except ReviewAgain as exc:
            return reply(409, error=str(exc), review=True)
        except (Refused, DatasetConflict, RuntimeConflict) as exc:
            return reply(409, error=str(exc))
        return reply(202, id=record["id"])

    @app.post("/api/sim/episodes")
    async def make_episodes(request: Request) -> JSONResponse:
        """Simulated episodes of a scene, made by a job without a person."""
        try:
            body = _parse_json(await request.body())
            kinds = {"name": str, "scene": str, "episodes": int, "variation": str}
            if not isinstance(body, dict) or body.keys() - {"seed"} != kinds.keys():
                raise ValueError("body must be {name, scene, episodes, variation, seed?}")
            for key, kind in {**kinds, "seed": int}.items():
                if key in body and type(body[key]) is not kind:
                    raise ValueError(f"{key} must be a {'whole number' if kind is int else 'text'}")
            record = await run_in_threadpool(
                simepisodes.start, runtime, jobs, request.scope["server"][1], **body
            )
        except simepisodes.Missing as exc:
            return reply(503, error=str(exc))
        except (ValueError, OSError) as exc:
            return reply(400, error=str(exc))
        except (Refused, DatasetBusy, RuntimeConflict) as exc:
            return reply(409, error=str(exc))
        return reply(202, id=record["id"])

    merge_check = app.state.merge_check = MergeCheck()

    @app.post("/api/datasets/merge/check")
    async def check_merge(request: Request) -> JSONResponse:
        def check(body: dict) -> dict:
            jobs.ensure_ready()
            with runtime.operation() as worker:
                params = worker.job_params("merge_check", None, body)
            for name in params["names"]:
                if busy_dataset(Path(name).name, jobs.store):
                    raise Refused(f"another job or command is working on {name!r}")
            return merge_check.run(params)

        try:
            body = _parse_json(await request.body())
            if not isinstance(body, dict):
                raise ValueError("body must be {datasets}")
            return reply(200, plan=await run_in_threadpool(check, body))
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (Refused, DatasetConflict, RuntimeConflict) as exc:
            return reply(409, error=str(exc))
        except ImportError as exc:
            return reply(503, error=f"merging needs LeRobot's packages ({exc})")

    @app.get("/api/jobs/{job_id}/log")
    async def job_log(job_id: str, tail: int = 200) -> JSONResponse:
        try:
            text = await run_in_threadpool(jobs.store.log_tail, job_id, max(1, min(tail, 1000)))
        except KeyError:
            return reply(404, error="no such job")
        return reply(200, log=text)

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> JSONResponse:
        try:
            await run_in_threadpool(jobs.cancel, job_id)
        except KeyError:
            return reply(404, error="no such job")
        except Refused as exc:
            return reply(409, error=str(exc))
        return reply(202)


def _add_import_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager) -> None:
    import threading
    from collections import OrderedDict

    from armlab import dataset_import as imports
    from armlab.jobs.import_hub import parse

    reviewed = OrderedDict()
    review_lock = threading.Lock()

    def reply(status, **data):
        return JSONResponse(dict(ok=status < 300, **data), status_code=status, headers=_NO_STORE)

    def handle(body, action):
        with runtime.operation() as worker:
            device = worker.device
            spec = runtime.device_spec()
            generation = runtime.generation
            ds_gen = runtime.datasets_generation
        if action == "folders":
            roots = imports.allowed_roots(device)
            if body.keys() - {"path"}:
                raise ValueError
            return reply(
                200,
                **imports.list_folders(Path(body["path"]) if body.get("path") else None, roots),
            )
        start = action == "start"
        fields = {"name", "approval"} if start else set()
        if not fields.issubset(body):
            raise ValueError
        keys = body.keys() - fields
        if body.get("source") == "folder" and keys == {"source", "path"} and body["path"]:
            source = imports.Source(
                "folder", imports.permitted(Path(body["path"]), imports.allowed_roots(device))
            )
        elif body.get("source") == "hub" and keys in (
            {"source", "repo_id"},
            {"source", "repo_id", "revision"},
        ):
            source = parse(body["repo_id"], body.get("revision"))
        else:
            raise ValueError
        key = (generation, source)
        cfg = device.datasets
        root = Path(cfg.write_root).expanduser().resolve()
        if start:
            jobs.ensure_ready()
            try:
                imports.check_target(root, body["name"])
            except ValueError as exc:
                return reply(409 if str(exc) == imports.TAKEN else 400, error=str(exc))
            with review_lock:
                entry = reviewed.get((key, body["approval"]))
            if entry is None:
                raise ReviewAgain("Review the source before adding it.")
            reviewed_ds_gen, pinned = entry
            if reviewed_ds_gen != ds_gen:
                raise ReviewAgain("The dataset folder changed. Review it again.")
            source = pinned
        try:
            plan = imports.inspect(source, root, read_roots=cfg.read_roots)
        except PermissionError:
            raise
        except (ValueError, OSError, RuntimeError) as exc:
            if start:
                raise ReviewAgain("The source changed. Review it again.") from exc
            return reply(
                409,
                error=str(exc) if isinstance(exc, ValueError) else "Cannot read this dataset.",
            )
        if not start:
            pinned = source
            if source.kind == "hub":
                pinned = imports.Source("hub", repo_id=source.repo_id, revision=plan["revision"])
            with review_lock:
                reviewed[key, plan["approval"]] = (ds_gen, pinned)
                if len(reviewed) > 128:
                    reviewed.popitem(last=False)
            return reply(200, plan=plan)
        if body["approval"] != plan["approval"]:
            raise ReviewAgain("The source changed. Review it again.")
        if plan["problems"]:
            raise Refused(plan["problems"][0])
        params = dict(
            name=body["name"],
            write_root=str(root),
            device=spec,
            approval=plan["approval"],
        )
        if source.kind == "hub":
            params.update(repo_id=source.repo_id, revision=source.revision)
        else:
            params["path"] = str(source.path)
        with runtime.operation() as current:
            if current is not worker or runtime.generation != generation:
                raise ReviewAgain("The device changed. Review it again.")
            if runtime.datasets_generation != ds_gen:
                raise ReviewAgain("The dataset folder changed. Review it again.")
            record = jobs.submit("import_" + source.kind, body["name"], params)
        return reply(202, id=record["id"])

    async def answer(request, action):
        try:
            body = _parse_json(await request.body())
            if not isinstance(body, dict) or not all(
                isinstance(v, str) and chr(0) not in v for v in body.values()
            ):
                raise ValueError
            return await run_in_threadpool(handle, body, action)
        except ImportError:
            return reply(409, error="Install the Hugging Face dependency on the agent computer.")
        except imports.OutsideRoots:
            return reply(403, error="Choose a folder in your home folder or on a connected drive.")
        except PermissionError:
            import sys

            error = "You do not have permission to read this folder."
            if sys.platform == "darwin":
                error = (
                    "macOS does not let arm-lab read this folder. Allow it in System Settings "
                    "→ Privacy & Security → Files and Folders."
                )
            return reply(403, error=error)
        except (FileNotFoundError, NotADirectoryError):
            return reply(404, error="Folder not found.")
        except ReviewAgain as exc:
            return reply(409, error=str(exc), review=True)
        except (Refused, RuntimeConflict) as exc:
            return reply(409, error=str(exc))
        except (ValueError, TypeError):
            return reply(400, error="Invalid import request.")
        except (OSError, RuntimeError):
            return reply(409, error="Cannot read this dataset.")

    @app.post("/api/import/folders")
    async def folders(request: Request):
        return await answer(request, "folders")

    @app.post("/api/import/preview")
    async def preview_import(request: Request):
        return await answer(request, "preview")

    @app.post("/api/import")
    async def start_import(request: Request):
        return await answer(request, "start")


def _arm_kind(device: DeviceConfig) -> str:
    return "sim" if device.is_sim else "mock" if device.is_mock else "real"


def _datasets_or_none(runtime: AgentRuntime) -> list[dict]:
    try:
        return runtime.datasets()
    except (RuntimeConflict, RuntimeError, OSError):
        return []


def _add_model_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager) -> None:
    """Trained models that this arm can run. Only the control thread moves the arm: these routes
    fetch a model, hand its process to the worker, and note how a try went."""

    def reply(status: int, **body) -> JSONResponse:
        if "error" in body:
            body["error"] = mask_job(body["error"], {}, jobs.store.folder)
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    async def answer(call: Callable[[], dict], status: int = 200) -> JSONResponse:
        try:
            return reply(status, **await run_in_threadpool(call))
        except KeyError:
            return reply(404, error="no such model")
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (Refused, RuntimeConflict, RuntimeError, OSError) as exc:
            return reply(409, error=str(exc))

    def downloads() -> dict[str, dict]:
        """The newest download of each model."""
        found: dict[str, dict] = {}
        for record in jobs.store.list():
            if record["kind"] == "pull_model":
                found.setdefault(str((record.get("params") or {}).get("id")), record)
        return found

    def listed() -> dict:
        with runtime.operation() as worker:
            device = worker.device
        rows, pulled = [], downloads()
        sets = _datasets_or_none(runtime) if device.is_sim else []
        for run_id, run in modelload.trained().items():
            found, job = modelload.here(run), pulled.get(run_id)
            problems = policymodels.device_problems(found, device) if found else []
            rows.append(
                {
                    "id": run_id,
                    "dataset": run["dataset"],
                    "steps": run["spec"]["steps"],
                    "finished_at": run["finished_at"],
                    "downloaded": found is not None,
                    "problem": problems[0] if problems else None,
                    "calibration_known": not found or found["calibration"] is not None,
                    "gripper_turn": modelload.gripper_turn(run, sets) if found else None,
                    "job": job
                    and {
                        **{k: job.get(k) for k in ("id", "state", "progress")},
                        "message": mask_job(job.get("message") or "", job, jobs.store.folder),
                    },
                    "tries": policymodels.tries(run_id),
                }
            )
        if policymodels.has_practice(device):
            rows.append(
                {
                    "id": policymodels.PRACTICE,
                    "dataset": None,
                    "steps": None,
                    "finished_at": None,
                    "downloaded": True,
                    "problem": None,
                    "calibration_known": True,
                    "gripper_turn": None,
                    "job": None,
                    "tries": policymodels.tries(policymodels.PRACTICE),
                }
            )
        hidden = evaluation.hidden()  # read last: a try is in its round before it is here
        for row in rows:
            row["tries"] = [t for t in row["tries"] if t.get("id") not in hidden]
        return {"models": rows}

    def download(run_id: str) -> dict:
        return {"job": modelload.download(jobs, run_id)}

    def load(run_id: str) -> dict:
        modelload.load(runtime, jobs, run_id)
        return {}

    def unload() -> dict:
        with runtime.operation() as worker:
            worker.set_model(None)
        return {}

    def note(run_id: str, body: Any) -> dict:
        if not isinstance(body, dict) or body.keys() != {"attempt", "worked"}:
            raise ValueError("body must be {attempt, worked}")
        if not isinstance(body["attempt"], str) or not isinstance(body["worked"], bool):
            raise ValueError("body must be {attempt, worked}")
        with runtime.operation() as worker:
            snap = worker.snapshot()
            policy, target = snap.policy, _arm_kind(worker.device)
        if policy.model != run_id or policy.attempt != body["attempt"]:
            raise Refused("Only the last run can be noted.")
        if policy.attempt_by is not None:
            raise Refused("An AI app started this run: it does not count as a try.")
        if policy.attempt_trying or snap.sim_scene_trying:
            raise Refused("This run was on a temporary table: it does not count as a try.")
        end = policy.attempt_end
        policymodels.note(run_id, body["attempt"], body["worked"], policy.attempt_s, end, target)
        return {}

    @app.get("/api/models")
    async def list_models() -> JSONResponse:
        return await answer(listed)

    @app.post("/api/models/unload")
    async def unload_model() -> JSONResponse:
        return await answer(unload)

    @app.post("/api/models/{run_id}/download")
    async def download_model(run_id: str) -> JSONResponse:
        return await answer(lambda: download(run_id), 202)

    @app.post("/api/models/{run_id}/load")
    async def load_model(run_id: str) -> JSONResponse:
        return await answer(lambda: load(run_id))

    @app.post("/api/models/{run_id}/try")
    async def note_try(run_id: str, request: Request) -> JSONResponse:
        raw = await request.body()
        return await answer(lambda: note(run_id, _parse_json(raw)))


def _add_evaluation_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager) -> None:
    """Rounds of tries. The browser starts each run with the same commands as a free try; these
    routes keep the plan and the results, and check that a result belongs to the try it is for."""

    def reply(status: int, **body) -> JSONResponse:
        if "error" in body:
            body["error"] = mask_job(body["error"], {}, jobs.store.folder)
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    async def answer(call: Callable[[], dict], status: int = 200) -> JSONResponse:
        try:
            return reply(status, **await run_in_threadpool(call))
        except KeyError as exc:
            missing = "model" if str(exc.args[0]).startswith("model ") else "round"
            return reply(404, error=f"There is no such {missing}.")
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"])
            why = first["msg"].removeprefix("Value error, ")
            return reply(400, error=f"{where}: {why}" if where else why)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (Refused, RuntimeConflict, RuntimeError, OSError) as exc:
            return reply(409, error=str(exc))

    def shown(round_: evaluation.Round) -> dict:
        rep = evaluation.report(round_)
        if round_.start_area is not None:
            x_bounds, y_bounds = round_.start_area
            fixed_start = x_bounds[0] == x_bounds[1] and y_bounds[0] == y_bounds[1]
            has_start_at = any(t.start_at is not None for t in evaluation.counted(round_).values())
            rep = {
                **rep,
                "fixed_start": fixed_start,
                "areas": None
                if (fixed_start or not has_start_at)
                else {
                    mid: evaluation.by_area(round_, x_bounds, y_bounds, model=mid)
                    for mid in round_.models
                },
            }
        return {"round": round_.model_dump(mode="json"), "report": rep}

    def fields(body: Any, allowed: set[str]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("the body must be an object")
        if extra := sorted(body.keys() - allowed):
            raise ValueError(f"unknown field: {extra[0]}")
        return body

    def scene_of(worker) -> dict[str, Any] | None:
        if not worker.device.is_sim:
            return None
        snap = worker.snapshot()
        if snap.sim_scene_trying:
            raise Refused("Keep the scene or put it back before a round.")
        if snap.sim_scene_id is None:
            return None
        return {
            "name": snap.sim_scene,
            "scene_id": snap.sim_scene_id,
            "gripper_turn": snap.sim_gripper_turn,
        }

    def listed() -> dict:
        rounds, broken = evaluation.rounds()
        return {
            "rounds": [
                {
                    **r.model_dump(
                        mode="json",
                        include={"id", "title", "target", "by", "final", "created_at", "closed_at"},
                    ),
                    "models": len(r.models),
                    "model_names": None
                    if (r.blind and not r.closed_at)
                    else [r.names[m] for m in r.models],
                    "done": len(evaluation.counted(r)),
                    "total": len(r.plan),
                    "results": evaluation.results(r),
                }
                for r in rounds
            ],
            "broken": broken,
        }

    def create(body: Any) -> dict:
        wanted = {"title", "models", "places", "seconds", "look_every_s", "blind"}
        values = fields(body, wanted)
        with runtime.operation() as worker:
            device, scene = worker.device, scene_of(worker)
        if device.is_sim and scene is None:
            raise Refused("Connect the simulated arm first: a round belongs to its scene.")
        known, names = modelload.trained(), {}
        models = values.get("models")
        for model in models if isinstance(models, list) else []:
            if not isinstance(model, str):
                raise ValueError("models must be ids")
            if model == policymodels.PRACTICE and policymodels.has_practice(device):
                names[model] = "Practice model"
            elif model in known:
                run = known[model]
                names[model] = f"{run['dataset']} · {run['spec']['steps']} steps"
            else:
                raise KeyError(f"model {model}")
        spec = evaluation.RoundSpec(**values, target=_arm_kind(device), scene=scene, names=names)
        return shown(evaluation.create(spec))

    def note(round_id: str, body: Any) -> dict:
        round_ = evaluation.read(round_id)
        if round_.by == "exam":
            raise Refused("This round is tested by itself and cannot be changed.")
        values = dict(fields(body, {"n", "attempt", "worked", "why", "note", "auto"}))
        n = values.pop("n", None)
        if type(n) is not int or not 0 <= n < len(round_.plan):
            raise ValueError("The round has no such try.")
        for name, fits in (("worked", (bool, type(None))), ("auto", (bool,))):
            if not isinstance(values.get(name, False), fits):
                raise ValueError(f"{name} must be true or false")
        if values.get("auto") and round_.target != "sim":
            raise ValueError("Only the simulation can say whether a try worked.")
        attempt, model = values.get("attempt"), round_.plan[n].model
        before = next((t for t in round_.tries if t.attempt == attempt), None)
        if before is not None:  # a correction: the agent may have forgotten that run
            measured = before.model_dump(include={"seconds", "end", "seed"})
        else:
            with runtime.operation() as worker:
                policy = worker.snapshot().policy
                target, scene = _arm_kind(worker.device), scene_of(worker)
            if attempt is None or policy.attempt != attempt or policy.model != model:
                raise Refused("Only the last run can be noted.")
            if policy.attempt_trial != f"{round_id}/{n}":
                raise Refused("That run was not made for this try of the round.")
            if target != round_.target:
                raise Refused("The round was made for another arm.")
            wanted = round_.scene and round_.scene.model_dump()
            if values.get("worked") is not None and scene != wanted:
                raise Refused("The scene is not the one of the round, so the try cannot count.")
            measured = {
                "seconds": policy.attempt_s,
                "end": policy.attempt_end,
                "seed": policy.attempt_seed,
            }
        result = evaluation.TryResult(**values, **measured)
        round_ = evaluation.note(round_id, n, result)
        policymodels.note(
            model, result.attempt, result.worked, result.seconds, result.end, round_.target
        )
        return shown(round_)

    def close(round_id: str) -> dict:
        round_ = evaluation.read(round_id)
        if round_.by == "exam":
            raise Refused("This round is tested by itself and cannot be closed here.")
        return shown(evaluation.close(round_id))

    @app.get("/api/evaluations")
    async def list_evaluations() -> JSONResponse:
        return await answer(listed)

    @app.post("/api/evaluations")
    async def create_evaluation(request: Request) -> JSONResponse:
        raw = await request.body()
        return await answer(lambda: create(_parse_json(raw)), 201)

    @app.post("/api/evaluations/exam")
    async def create_exam(request: Request) -> JSONResponse:
        """Queue an automatic simulation exam for one or two trained models."""
        try:
            body = fields(
                _parse_json(await request.body()),
                {"models", "scene", "places", "seconds", "look_every_s", "final"},
            )
            models, scene = body.get("models"), body.get("scene")
            if not isinstance(models, list) or not isinstance(scene, str) or not scene:
                raise ValueError("models and scene are required")
            record = await run_in_threadpool(
                simexam.start,
                runtime,
                jobs,
                request.scope["server"][1],
                models=models,
                scene=scene,
                places=body.get("places", 20),
                seconds=body.get("seconds"),
                look_every_s=body.get("look_every_s"),
                final=body.get("final", False),
            )
        except simexam.Missing as exc:
            return reply(503, error=str(exc))
        except KeyError as exc:
            missing = "model" if str(exc.args[0]).startswith("model ") else "round"
            return reply(404, error=f"There is no such {missing}.")
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (Refused, RuntimeConflict, RuntimeError, OSError) as exc:
            return reply(409, error=str(exc))
        return reply(202, id=record["id"])

    @app.get("/api/evaluations/{round_id}")
    async def read_evaluation(round_id: str) -> JSONResponse:
        return await answer(lambda: shown(evaluation.read(round_id)))

    @app.post("/api/evaluations/{round_id}/try")
    async def note_evaluation(round_id: str, request: Request) -> JSONResponse:
        raw = await request.body()
        return await answer(lambda: note(round_id, _parse_json(raw)))

    @app.post("/api/evaluations/{round_id}/close")
    async def close_evaluation(round_id: str) -> JSONResponse:
        return await answer(lambda: close(round_id))


def _add_scene_routes(app: FastAPI, runtime: AgentRuntime) -> None:
    """The simulated scenes: files of the user beside the built-in ones. They need no arm."""

    @app.get("/api/scene3d/{name}")
    async def scene3d(name: str, revision: str | None = None) -> JSONResponse:
        def drawn() -> dict[str, Any]:
            # What the simulation has, although the file may have been changed since. In setup
            # mode there is none.
            setup = runtime.mode_info()["setup"]
            with contextlib.nullcontext() if setup else runtime.operation() as worker:
                arm = getattr(worker, "follower", None)
                used = getattr(arm, "scene_file", None) if worker is not None else None
                trying = bool(getattr(arm, "scene_trying", False)) if worker is not None else False
                running = (
                    used
                    if getattr(arm, "scene_name", None) == name
                    and (revision is not None or not trying)
                    else None
                )
            file = (
                running
                if running is not None
                else (None if name in SCENES else SceneStore().get(name))
            )
            if revision is not None and (file is None or scenefile.revision(file) != revision):
                raise SceneConflict("The scene changed meanwhile.")
            return describe(name, file)

        try:
            return _json(await run_in_threadpool(drawn))
        except SceneNotFound as exc:
            return _json({"ok": False, "error": str(exc)}, 404)
        except SceneConflict as exc:
            return _json({"ok": False, "error": str(exc)}, 409)
        except SceneError as exc:
            return _json({"ok": False, "error": str(exc)}, 422)

    @app.get("/api/scenes")
    async def scenes() -> JSONResponse:
        def read() -> list[dict[str, Any]]:
            rows = SceneStore().list()
            makers = MadeBy().all(rows)
            turn = sim_settings.gripper_turn(runtime.entry)
            return [
                {
                    **dataclasses.asdict(row),
                    "check": row.check and gripperview.shown(row.check, turn),
                    "made_by": makers.get(row.name),
                }
                for row in rows
            ]

        return _json({"scenes": await run_in_threadpool(read)})

    scene_check = app.state.scene_check = SceneCheck()

    @app.post("/api/scenes/check")
    async def check_scene(request: Request) -> JSONResponse:
        """A scene that need not be saved yet."""

        def check(body: Any) -> dict[str, Any]:
            if not isinstance(body, dict) or body.keys() != {"scene"}:
                raise ValueError("body must be {scene}")
            scene = scenefile.validate(body["scene"])
            report = scene_check.run({"scene": scenefile.content(scene)})
            try:
                SceneStore().keep_check(scenefile.revision(scene), report)
            except OSError as exc:
                log.warning("the check of a scene could not be kept: %s", exc)
            return gripperview.shown(report, sim_settings.gripper_turn(runtime.entry))

        try:
            report = await run_in_threadpool(check, _parse_json(await request.body()))
            return _json({"ok": True, "report": report})
        except ValueError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        except Refused as exc:
            return _json({"ok": False, "error": str(exc)}, 409)
        except ImportError:
            return _json({"ok": False, "error": "Checking a scene needs MuJoCo."}, 503)

    @app.get("/api/scenes/{name}")
    async def scene(name: str) -> JSONResponse:
        def read() -> dict[str, Any]:
            found = SceneStore().get(name)
            revision, builtin = scenefile.revision(found), name in SCENES
            return {
                "name": name,
                "builtin": builtin,
                "scene": scenefile.content(found),
                "revision": revision,
                "made_by": None if builtin else MadeBy().of(name, revision),
            }

        return await answer(read, unreadable=422)

    @app.post("/api/scenes/{name}/save")
    async def save_scene(name: str, request: Request) -> JSONResponse:
        raw = await request.body()

        def save() -> dict[str, Any]:
            body = _parse_json(raw)
            if not isinstance(body, dict) or body.keys() != {"scene", "expected"}:
                raise ValueError("body must be {scene, expected}")
            expected = body["expected"]
            if not isinstance(expected, str | None):
                raise ValueError("expected must be a revision or null")
            revision = SceneStore().save(name, scenefile.validate(body["scene"]), expected)
            return {"ok": True, "revision": revision}

        return await answer(save)

    @app.post("/api/scenes/{name}/copy")
    async def copy_scene(name: str) -> JSONResponse:
        def copy() -> dict[str, Any]:
            new, revision = SceneStore().copy_free(name)
            return {"ok": True, "name": new, "revision": revision}

        return await answer(copy, unreadable=422)

    @app.post("/api/scenes/{name}/trash")
    async def trash_scene(name: str) -> JSONResponse:
        def trash() -> dict[str, Any]:
            SceneStore().trash(name)
            return {"ok": True}

        return await answer(trash)

    async def answer(work: Callable[[], dict[str, Any]], unreadable: int = 400) -> JSONResponse:
        try:
            return _json(await run_in_threadpool(work))
        except SceneNotFound as exc:
            return _json({"ok": False, "error": str(exc)}, 404)
        except SceneConflict as exc:
            return _json({"ok": False, "code": "changed", "error": f"{exc}."}, 409)
        except SceneError as exc:
            return _json({"ok": False, "error": str(exc)}, unreadable)
        except ValueError as exc:
            return _json({"ok": False, "error": str(exc)}, 400)
        except OSError as exc:
            why = exc.strerror or str(exc)
            return _json({"ok": False, "error": f"The scene folder cannot be used: {why}."}, 500)


def _add_replay_routes(app: FastAPI, runtime: AgentRuntime) -> None:
    """Hand a recorded episode to the worker. Reading it is slow and stays off its thread; only
    ``replay_home`` and ``replay_start`` move the arm."""

    def reply(status: int, **body) -> JSONResponse:
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    async def answer(call: Callable[[WorkerLike], None]) -> JSONResponse:
        def run() -> None:
            with runtime.operation() as worker:
                call(worker)

        try:
            await run_in_threadpool(run)
        except ReplayUnsupported as exc:
            return reply(409, error=str(exc), code=ErrorCode.UNSUPPORTED.value)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (RuntimeError, OSError) as exc:
            return reply(409, error=str(exc))
        return reply(200)

    @app.post("/api/replay/load")
    async def load_replay(request: Request) -> JSONResponse:
        try:
            body = _parse_json(await request.body())
        except ValueError:
            return reply(400, error="body is not valid JSON")
        if (
            not isinstance(body, dict)
            or body.keys() != {"dataset", "dataset_id", "episode"}
            or not isinstance(body["dataset"], str)
            or not isinstance(body["dataset_id"], str)
        ):
            return reply(400, error="body must be {dataset, dataset_id, episode}")
        return await answer(
            lambda worker: worker.load_replay(body["dataset"], body["dataset_id"], body["episode"])
        )

    @app.post("/api/replay/unload")
    async def unload_replay() -> JSONResponse:
        return await answer(lambda worker: worker.unload_replay())


def _add_training_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager) -> None:
    """Trainings on Hugging Face Jobs. They run elsewhere: the agent only starts and asks."""

    def reply(status: int, **body) -> JSONResponse:
        if "error" in body:
            body["error"] = mask_job(body["error"], {}, jobs.store.folder)
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    async def answer(call: Callable[[], dict], status: int = 200) -> JSONResponse:
        try:
            return reply(status, **await run_in_threadpool(call))
        except KeyError:
            return reply(404, error="no such training")
        except ReviewAgain as exc:
            return reply(409, error=str(exc), review=True)
        except (Refused, DatasetConflict, RuntimeConflict, hfjobs.JobsError) as exc:
            return reply(409, error=str(exc))
        except ValueError as exc:
            return reply(400, error=str(exc))
        except trainruns.MaybeStarted as exc:
            return reply(500, error=str(exc))
        except (RuntimeError, OSError) as exc:
            return reply(409, error=str(exc))

    asked: dict[str, float] = {}  # when each unfinished training was last asked about

    # Trainings of other computers: when they were looked for, and how many could not be read.
    look: dict[str, Any] = {"at": None, "unknown": 0}

    def shown(runs: Iterable[dict]) -> dict:
        due = look["at"] is None or time.monotonic() - look["at"] > TRAINING_LOOK_S
        runs = [trainruns.public(run) for run in runs]
        return {"runs": runs, "look": due, "unknown": look["unknown"]}

    def listed() -> list[dict]:
        """The newest ones, and older ones that are still open (they cost money) or left a model."""

        def kept(run: dict) -> bool:
            model = run["output_state"] == "verified" or run.get("checkpoint_step")
            return bool(model) or trainruns.needs_refresh(run)

        return [r for n, r in enumerate(training.RunStore().list()) if n < 50 or kept(r)]

    async def training_request(request: Request, *more: str) -> dict:
        body = _parse_json(await request.body())
        if not isinstance(body, dict):
            raise ValueError
        extra = body.keys() - {"options", *more, *(("card",) if more else ())}
        if not {"options", *more} <= body.keys() or extra not in (
            {"dataset"},
            {"dataset", "dataset_id"},
            {"parent"},
            {"dataset", "parent"},
            {"dataset", "dataset_id", "parent"},
        ):
            raise ValueError
        parent = body.get("parent", "0" * 12)
        if not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f]{12}", parent):
            raise ValueError
        if not isinstance(body["options"], dict) or not isinstance(body.get("dataset_id", ""), str):
            raise ValueError
        return body

    def dataset_path(body: dict) -> Path | None:
        jobs.ensure_ready()  # not while a recording runs
        if "dataset" not in body:  # goes on with the data of its parent, from the Hub
            return None
        params = {"dataset_id": body["dataset_id"]} if body.get("dataset_id") else {}
        with runtime.operation() as worker:
            return Path(worker.job_params("train", body["dataset"], params)["path"])

    @app.get("/api/training")
    async def list_trainings() -> JSONResponse:
        return await answer(lambda: shown(listed()))

    @app.get("/api/training/hardware")
    async def training_hardware() -> JSONResponse:
        def read() -> dict:
            flavors = sorted(hfjobs.hardware(), key=lambda f: f.usd_per_minute)
            return {
                "hardware": [
                    {
                        "name": f.name,
                        "title": f.title,
                        "vram": f.vram,
                        "usd_per_hour": f"{f.usd_per_minute * 60:.2f}",
                        "available": f.available,
                    }
                    for f in flavors
                ],
                "max_job_usd": str(training.load_limits().max_job_usd),
                "defaults": trainruns.Options().model_dump(),
            }

        return await answer(read)

    @app.post("/api/training/preview")
    async def preview_training(request: Request) -> JSONResponse:
        try:
            body = await training_request(request)
        except ValueError:
            return reply(400, error="body must be {options} with dataset, parent or both")

        def preview() -> dict:
            path = dataset_path(body)
            return {"plan": trainruns.preview(path, body["options"], body.get("parent"))}

        return await answer(preview)

    @app.post("/api/training/start")
    async def start_training(request: Request) -> JSONResponse:
        try:
            body = await training_request(request, "approval")
            approval, card = body["approval"], body.get("card")
            if not isinstance(approval, str) or not re.fullmatch(r"[0-9a-f]{64}", approval):
                raise ValueError
            if card is not None and (
                not isinstance(card, dict)
                or card.keys() != {"chat", "id"}
                or not all(isinstance(value, str) for value in card.values())
            ):
                raise ValueError
        except ValueError:
            return reply(400, error="review the training before approving it")
        made: dict[str, Any] = {"run": None, "reply": None}

        def start() -> dict:
            path = dataset_path(body)
            of = {"card": card["id"]} if card else {}
            run = trainruns.start(path, body["options"], approval, body.get("parent"), **of)
            log.info("training %s started: %s", run["id"], run["state"])
            made["run"] = run["id"]
            return {"run": trainruns.public(run)}

        async def begin() -> tuple[Any, str | None]:
            made["reply"] = await answer(start, 202)
            if made["run"] is not None:
                return "started", made["run"]
            return ("starting" if made["reply"].status_code >= 500 else None), None

        if card is None:
            return await answer(start, 202)
        source = body.get("dataset_id") if "dataset" in body else None, body.get("parent")
        try:
            await app.state.assistant.room.train(card["chat"], card["id"], source, begin)
        except AssistantRefused as exc:
            return reply(409, error=str(exc), code=exc.code)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except KeyError:
            return reply(404, error="This chat is no longer there.")
        except OSError as exc:
            return reply(500, error=f"Nothing was started: {exc.strerror or 'disk error'}.")
        return made["reply"]

    @app.post("/api/training/refresh")
    async def refresh_trainings(request: Request) -> JSONResponse:
        raw = await request.body()
        try:
            body = _parse_json(raw) if raw else {}
        except ValueError:
            body = None
        if not isinstance(body, dict) or body.keys() - {"look"}:
            return reply(400, error="invalid request")
        others = body.get("look", True)
        if not isinstance(others, bool):
            return reply(400, error="invalid request")

        def refresh() -> dict:
            until = time.monotonic() + TRAINING_REFRESH_S
            due = look["at"] is None or time.monotonic() - look["at"] > TRAINING_LOOK_S
            if others and due:
                look["at"] = time.monotonic()
                try:
                    look["unknown"] = trainruns.discover()
                except (Refused, hfjobs.JobsError, OSError) as exc:  # those here still count
                    log.info("trainings of other computers: %s", type(exc).__name__)
            runs = {run["id"]: run for run in listed()}
            waiting = [i for i, run in runs.items() if trainruns.needs_refresh(run)]
            for run_id in sorted(waiting, key=lambda i: asked.get(i, 0.0)):
                try:
                    runs[run_id] = trainruns.refresh(run_id)
                except (KeyError, OSError) as exc:  # the others can still be asked about
                    log.warning("training %s: %s", run_id, type(exc).__name__)
                asked[run_id] = time.monotonic()
                if asked[run_id] >= until:
                    break
            return shown(runs.values())

        return await answer(refresh)

    @app.get("/api/training/{run_id}/log")
    async def training_log(run_id: str, tail: int = 200) -> JSONResponse:
        return await answer(lambda: {"log": trainruns.log_tail(run_id, tail)})

    @app.get("/api/training/{run_id}/metrics")
    async def training_metrics(run_id: str) -> JSONResponse:
        return await answer(lambda: trainruns.metrics(run_id))

    @app.get("/api/training/{run_id}/model")
    async def training_model(run_id: str) -> JSONResponse:
        return await answer(lambda: {"model": trainruns.model(run_id)})

    @app.post("/api/training/{run_id}/cancel")
    async def cancel_training(run_id: str) -> JSONResponse:
        return await answer(lambda: {"run": trainruns.public(trainruns.cancel(run_id))})


def create_app(
    worker: WorkerLike | AgentRuntime,
    *,
    ping_timeout_s: float = SafetyConfig().client_ping_timeout_s,  # browsers throttle timers
    stop_token: str | None = None,
    jobs: JobManager | None = None,
    sessions: PanelSessions | None,
    setup: Wizard | None = None,
    doctor_report: Callable[[], dict] | None = None,
) -> FastAPI:
    """Build the local API. The agent supplies sessions; isolated route tests can use None.

    The shutdown key is separate from panel pairing. The agent sets request_exit after binding.
    """
    runtime = worker if isinstance(worker, AgentRuntime) else AgentRuntime(worker, wizard=setup)
    worker = runtime
    jobs = jobs if jobs is not None else runtime.jobs
    app = FastAPI(title="arm-lab", docs_url=None, redoc_url=None, lifespan=_lifespan)

    @app.exception_handler(RuntimeConflict)
    async def mode_conflict(request: Request, exc: RuntimeConflict) -> JSONResponse:
        return _json({"ok": False, "error": str(exc)}, 409)

    app.state.request_exit = None
    app.state.panel_sessions = sessions
    clients = 0
    commands: dict[uuid.UUID, tuple[Command, concurrent.futures.Future[Ack | ErrorMsg]]] = {}

    panel_headers = {
        "Cache-Control": "no-cache",
        "Content-Security-Policy": compiled_security_policy(),
    }

    @app.get("/")
    def index() -> HTMLResponse:
        """The panel, read on every request: an update needs no restart of the agent."""
        try:
            built = (STATIC_DIR / "app" / "index.html").read_text(encoding="utf-8")
        except FileNotFoundError:
            return HTMLResponse(NO_BUILD, status_code=503, headers=panel_headers)
        return HTMLResponse(built, headers=panel_headers)

    old = page.render()
    old_policy = content_security_policy(old)

    @app.get("/old")
    async def old_panel() -> HTMLResponse:
        """The panel from before the compiled one. It stays for one release."""
        return HTMLResponse(old, headers={**_NO_STORE, "Content-Security-Policy": old_policy})

    @app.get("/next")
    async def next_panel() -> RedirectResponse:
        """Where the panel was while it was being built. The browser keeps the fragment, and with
        it the page and a pairing ticket. Not remembered by the browser (307, no-store)."""
        return RedirectResponse("/", status_code=307, headers=_NO_STORE)

    @app.get("/api/robot")
    async def robot() -> JSONResponse:
        described = {**dataclasses.asdict(SO101), "can": sorted(SO101.can)}
        return _json(RobotDescription.model_validate(described))

    @app.get("/api/policy-kinds")
    async def list_policy_kinds() -> JSONResponse:
        return _json(
            {
                "ok": True,
                "kinds": [
                    {"name": item.name, "title": item.title} for item in policykinds.KINDS.values()
                ],
            }
        )

    _add_scene_routes(app, runtime)
    app.state.assistant = assistant.add_routes(app, runtime, jobs)

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return _json(
            {
                "panel_protocol": PANEL_PROTOCOL if sessions is not None else None,
                **runtime.mode_info(),  # `connect --setup` checks it reached the setup page
            }
        )

    def operator_changed(was_live: bool) -> None:
        assert sessions is not None
        operator = sessions.operator
        live = operator is not None and sessions.controls(operator)
        if live != was_live:
            worker.set_clients(int(live))
            if not live:
                worker.client_gone()

    @app.post("/api/pairing")
    async def issue_ticket(request: Request) -> JSONResponse:
        if sessions is None or not sessions.local(
            request.headers.get(PANEL_HEADER, ""), request.headers.get("origin")
        ):
            return _json({"error": "local panel key required"}, 403)
        try:
            host = _parse_json(await request.body())["host"]
        except (ValueError, TypeError, KeyError):
            host = None
        if not isinstance(host, str) or not loopback_host(host):
            return _json({"error": "a loopback browser host is required"}, 400)
        return _json({"panel_protocol": PANEL_PROTOCOL, "ticket": sessions.issue(host)})

    @app.post("/api/session")
    async def start_session(request: Request) -> JSONResponse:
        host = request.headers["host"]
        if sessions is None or request.headers.get("origin") != f"http://{host.lower()}":
            return _json({"error": "panel origin required"}, 403)
        cookie_name = sessions.cookie_name(host)
        cookie = request.cookies.get(cookie_name, "")
        try:
            code = _parse_json(await request.body()).get("ticket")
        except (ValueError, AttributeError):
            return _json({"error": "invalid pairing request"}, 400)
        if code is not None:
            cookie = sessions.pair(code, host, cookie) if isinstance(code, str) else None
        browser = sessions.browser(cookie, host) if cookie else None
        if browser is None:
            return _json({"error": "Open a fresh link with armlab panel or armlab connect."}, 401)
        if code is None and not secrets.compare_digest(
            request.headers.get(BROWSER_HEADER, "").encode(), browser.proof.encode()
        ):
            return _json({"error": "Open a fresh link with armlab panel or armlab connect."}, 401)
        token = sessions.new_tab(browser)
        if token is None:
            return _json({"error": "too many panel tabs"}, 429)
        response = _json({"tab": token, "proof": browser.proof})
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/api")
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/ws")
        return response

    @app.post("/api/session/take")
    async def take_control(request: Request) -> JSONResponse:
        tab: Tab = request.state.panel_tab
        assert sessions is not None
        if worker.snapshot().worker_stale:
            return _json({"error": "The control worker is unresponsive."}, 503)
        operator = sessions.operator
        live = operator is not None and sessions.controls(operator)
        if not sessions.take(tab):
            return _json({"error": "Another panel has control, or this tab is disconnected."}, 409)
        operator_changed(live)
        return _json({"ok": True})

    @app.post("/api/session/release")
    async def release_control(request: Request) -> JSONResponse:
        assert sessions is not None
        if not sessions.controls(request.state.panel_tab):
            return _json({"error": "This tab does not have control."}, 403)
        sessions.operator = None
        operator_changed(True)
        return _json({"ok": True})

    @app.get("/api/status")
    async def status() -> JSONResponse:
        return _json(worker.snapshot())

    @app.get("/api/benchmark/samples")
    async def benchmark_samples(after: int = Query(0, ge=0)) -> JSONResponse:
        def read() -> JSONResponse:
            reader = getattr(worker, "benchmark_samples", None)
            if reader is None:
                return _json(
                    {
                        "generation": getattr(worker, "generation", 0),
                        "next_seq": after,
                        "dropped": 0,
                        "rss_current_mb": None,
                        "rss_peak_mb": None,
                        "samples": [],
                    }
                )
            return _json(reader(after))

        return await run_in_threadpool(read)

    if doctor_report is not None:
        doctor_cache = DoctorCache(doctor_report)
        doctor_generation = runtime.generation

        def current_doctor() -> DoctorCache:
            nonlocal doctor_cache, doctor_generation
            generation = runtime.generation
            if generation != doctor_generation:
                doctor_cache = DoctorCache(doctor_report)
                doctor_generation = generation
            return doctor_cache

        @app.get("/api/doctor")
        async def cached_doctor() -> JSONResponse:
            return _json(current_doctor().snapshot())

        @app.post("/api/doctor")
        async def run_doctor() -> JSONResponse:
            cache = current_doctor()
            result = await cache.run()
            active = current_doctor()
            return _json(result if active is cache else active.snapshot())

    @app.post("/api/shutdown")
    async def shutdown(request: Request) -> JSONResponse:
        given = request.headers.get(STOP_TOKEN_HEADER, "")
        request_exit = app.state.request_exit
        if (
            not stop_token
            or request_exit is None
            or not secrets.compare_digest(given.encode(), stop_token.encode())
        ):
            return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
        log.info("shutdown requested by `armlab stop`")
        request_exit()
        return JSONResponse({"ok": True}, status_code=202)

    @app.post("/api/cmd")
    async def cmd(request: Request) -> JSONResponse:
        cmd_id = uuid.uuid4().hex
        try:
            body = _parse_json(await request.body())
        except ValueError:
            return _json(_error(cmd_id, "", ErrorCode.SCHEMA, "body is not valid JSON"))
        if not isinstance(body, dict):
            return _json(_error(cmd_id, "", ErrorCode.SCHEMA, "body must be a JSON object"))
        name = str(body.get("type", ""))
        if body.get("v", SCHEMA_VERSION) != SCHEMA_VERSION:
            return _json(_error(cmd_id, name, ErrorCode.VERSION, "unsupported schema version"))
        body = {**body, "id": cmd_id}  # the server owns ids
        try:
            command = Command.model_validate(body)
        except ValidationError as exc:
            msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return _json(_error(cmd_id, name, ErrorCode.SCHEMA, msg))
        if "assistant" in command.args:  # only a tool that waits for the end may say who asks
            return _json(
                _error(cmd_id, name, ErrorCode.SCHEMA, "args.assistant is not for clients")
            )
        for option in ("without_leader", "undo_release"):
            if option in command.args:
                return _json(
                    _error(cmd_id, name, ErrorCode.SCHEMA, f"args.{option} is not for clients")
                )
        safety_command = command.type in (CommandType.STOP, CommandType.ESTOP)
        if not safety_command and worker.snapshot().worker_stale:
            return _json(
                _error(cmd_id, name, ErrorCode.BUSY, "The control worker is unresponsive.")
            )
        if (
            sessions is not None
            and not safety_command
            and not sessions.controls(request.state.panel_tab)
        ):
            return _json({"error": "Take control in this tab first."}, 403)
        if "request_id" not in body or safety_command:
            return _json(await _dispatch(worker, command))

        try:
            request_id = uuid.UUID(str(body["request_id"]))
        except ValueError:
            return _json(_error(cmd_id, name, ErrorCode.SCHEMA, "invalid request_id"))
        prior = commands.get(request_id)
        if prior is not None:
            previous, fut = prior
            if previous.type != command.type or previous.args != command.args:
                return _json(_error(cmd_id, name, ErrorCode.SCHEMA, "request_id already used"))
            return _json(_command_result(fut, previous))
        if len(commands) >= COMMAND_HISTORY_SIZE:
            oldest_done = next((key for key, (_, fut) in commands.items() if fut.done()), None)
            if oldest_done is None:
                return _json(_error(cmd_id, name, ErrorCode.BUSY, "Command queue is full."))
            del commands[oldest_done]
        try:
            fut = worker.submit(command)
        except Exception as exc:
            return _json(_error(cmd_id, name, ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}"))
        commands[request_id] = (command, fut)
        await _wait_tracked(fut)
        return _json(_command_result(fut, command))

    @app.get("/api/cmd/{request_id}")
    async def command_result(request_id: uuid.UUID) -> JSONResponse:
        entry = commands.get(request_id)
        if entry is None:
            return _json({"detail": "Command result not found."}, status=404)
        command, fut = entry
        return _json(_command_result(fut, command))

    @app.post("/api/estop")
    async def estop() -> JSONResponse:
        return _json(await _dispatch(worker, Command(type=CommandType.ESTOP)))

    @app.post("/api/stop")
    async def stop() -> JSONResponse:
        return _json(await _dispatch(worker, Command(type=CommandType.STOP)))

    dataset_summary = app.state.dataset_summary = DatasetSummary(
        recording=runtime.recording_dataset
    )

    @app.get("/api/datasets/summary")
    async def datasets_summary() -> JSONResponse:
        try:
            rows = await run_in_threadpool(worker.datasets)
        except RuntimeConflict as exc:
            return _json({"error": str(exc)}, 409)
        return _json(await run_in_threadpool(dataset_summary.summarize, rows))

    @app.get("/api/datasets")
    async def datasets() -> JSONResponse:
        # disk scan: keep it off the event loop (it would stall /ws and the camera stream)
        try:
            rows = await run_in_threadpool(worker.datasets)
        except RuntimeConflict as exc:
            return _json({"error": str(exc)}, 409)
        return _json(
            {
                "datasets": [
                    {**row, "hub": hub.dataset_url(row["hub"])} if "hub" in row else row
                    for row in rows
                ]
            }
        )

    @app.post("/api/datasets/{name:path}/hub-check")
    async def check_dataset_hub(name: str, dataset_id: str | None = None) -> JSONResponse:
        def check():
            with runtime.operation() as owner:
                rows = [
                    row
                    for row in owner.datasets()
                    if row["name"] == name
                    and (dataset_id is None or row["dataset_id"] == dataset_id)
                ]
                if (
                    len(rows) != 1
                    or rows[0].get("linked")
                    or rows[0].get("recording_status") == "in_progress"
                ):
                    raise DatasetConflict("Select a closed dataset in its original folder")
                return hub.remote_status(Path(rows[0]["path"]))

        try:
            return _json(await run_in_threadpool(check))
        except (RuntimeError, OSError, ValueError):
            return _json(
                {"error": "Could not check this dataset. Refresh the list and try again."}, 409
            )

    @app.post("/api/datasets/{name}/delete")
    async def delete_dataset(name: str, dataset_id: str | None = None) -> JSONResponse:
        def reply(status: int, **body) -> JSONResponse:
            return JSONResponse({"ok": status == 200, **body}, status_code=status)

        try:
            moved = await run_in_threadpool(worker.delete_dataset, name, dataset_id)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except FileNotFoundError:
            return reply(404, error="no such dataset in the writable folder")
        except RuntimeError as exc:
            return reply(409, error=str(exc))
        except OSError as exc:
            return reply(500, error=f"could not move the dataset: {exc}")
        log.info("dataset %s moved to the trash: %s", name, moved)
        return reply(200, moved_to=str(moved))

    if jobs is not None:
        _add_job_routes(app, runtime, jobs)
        _add_import_routes(app, runtime, jobs)
        _add_training_routes(app, runtime, jobs)
        _add_model_routes(app, runtime, jobs)
        _add_evaluation_routes(app, runtime, jobs)
    app.state.clips = episodes.add_routes(app, runtime)
    _add_replay_routes(app, runtime)
    _add_setup_routes(app, runtime)
    _add_settings_routes(app, runtime)

    login = hublogin.HubLogin(lambda: hublogin.in_use(jobs.store if jobs is not None else None))
    app.state.hub_login = login
    _add_login_routes(app, login, sessions)

    account_lock = asyncio.Lock()
    account_cache = None
    checked = 0.0
    account_of = 0  # the login that the answer is about

    @app.get("/api/hub")
    async def hub_identity(refresh: bool = False) -> JSONResponse:
        nonlocal account_cache, account_of, checked
        requested = time.monotonic()
        async with account_lock:
            if (
                account_cache is None
                or account_of != login.generation
                or requested - checked >= 30
                or (refresh and requested >= checked)  # the clock may not have moved yet
            ):
                account_of = login.generation
                account_cache = await run_in_threadpool(hub.account)
                checked = time.monotonic()
            return _json(account_cache)

    @app.get("/api/targets")
    async def list_targets() -> JSONResponse:
        try:
            targets = await run_in_threadpool(load_targets)
        except (OSError, ValueError) as exc:
            return _json({"targets": [], "error": mask_job(str(exc), {}, targets_file().parent)})
        return _json({"targets": [{"name": n, "ssh": t.ssh} for n, t in targets.items()]})

    @app.get("/api/config")
    async def config() -> JSONResponse:
        return _json(worker.public_config())

    @app.get("/api/camera/snapshot.jpg")
    async def camera_snapshot() -> Response:
        try:
            jpeg = await run_in_threadpool(worker.camera_jpeg)
        except RuntimeConflict as exc:
            return _json({"detail": str(exc)}, status=409)
        except Exception as exc:
            return _json({"detail": f"{type(exc).__name__}: {exc}"}, status=500)
        if jpeg is None:
            return _json({"detail": NO_FRAME_DETAIL}, status=503)
        return Response(content=jpeg, media_type="image/jpeg", headers=_NO_STORE)

    @app.get("/api/record/take")
    async def take_preview(token: str | None = None) -> Response:
        """The pictures of the take that waits for a decision (see takepreview.pack)."""

        def read() -> bytes | None:
            found = worker.take_preview(token)
            return None if found is None else pack(*found)

        try:
            data = await run_in_threadpool(read)
        except RuntimeConflict as exc:
            return _json({"ok": False, "error": str(exc)}, 409)
        if data is None:
            return _json({"ok": False, "error": "This take does not wait any more."}, 409)
        return Response(content=data, media_type="application/octet-stream", headers=_NO_STORE)

    camera_streams: Counter[str] = Counter()  # by browser cookie

    @app.get("/api/camera.mjpg")
    async def camera_stream(request: Request) -> Response:
        owner = runtime.preview_owner()
        if owner is None:
            return _json({"detail": PREVIEW_OFF_DETAIL}, status=503)
        host = request.headers["host"]
        cookie = "" if sessions is None else request.cookies.get(sessions.cookie_name(host), "")
        if camera_streams[cookie] >= MJPEG_PER_BROWSER:
            return _json({"detail": TOO_MANY_STREAMS_DETAIL}, status=503)

        async def frames():
            if camera_streams[cookie] >= MJPEG_PER_BROWSER:
                return  # several were asked for at once; the page tries again
            loop = asyncio.get_running_loop()
            new_frame = asyncio.Event()
            unsubscribe = owner.preview_subscribe(lambda: loop.call_soon_threadsafe(new_frame.set))
            camera_streams[cookie] += 1
            try:
                async for part in _frames(new_frame):
                    yield part
            finally:
                unsubscribe()
                camera_streams[cookie] -= 1
                if not camera_streams[cookie]:
                    del camera_streams[cookie]

        async def _frames(new_frame: asyncio.Event):
            last_seq = -1
            idle_since = time.monotonic()
            while runtime.is_preview_owner(owner) and owner.preview_active():
                if sessions is not None and sessions.browser(cookie, host) is None:
                    return
                if await request.is_disconnected():
                    return
                latest = owner.preview_latest()
                if latest is not None and latest[0] != last_seq:
                    last_seq, jpeg = latest
                    idle_since = time.monotonic()
                    yield (
                        b"--" + MJPEG_BOUNDARY.encode() + b"\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n"
                    )
                elif time.monotonic() - idle_since > MJPEG_IDLE_TIMEOUT_S:
                    return  # camera stalled: end the stream, the page retries
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(new_frame.wait(), MJPEG_POLL_S)
                new_frame.clear()

        return StreamingResponse(
            frames(),
            media_type=f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
            headers=_NO_STORE,
        )

    @app.websocket("/ws/live")
    async def live_endpoint(ws: WebSocket) -> None:
        entry = await _socket_tab(ws, sessions)
        if entry is None:
            return
        tab, token = entry

        def allowed() -> bool:
            return sessions is None or (
                tab is not None and sessions.tab(token, tab.browser) is not None
            )

        # Neither counted in `tab.sockets` nor touched: only `/ws` keeps control of the arm.
        await ws.accept(subprotocol=SUBPROTOCOL if tab is not None else None)
        await live.serve_live(ws, runtime, allowed=allowed)

    @app.websocket("/ws/chat")
    async def chat_endpoint(ws: WebSocket) -> None:
        entry = await _socket_tab(ws, sessions)
        if entry is None:
            return
        tab, token = entry

        def allowed() -> bool:
            return sessions is None or (
                tab is not None and sessions.tab(token, tab.browser) is not None
            )

        await ws.accept(subprotocol=SUBPROTOCOL if tab is not None else None)
        await chat.serve_chat(ws, app.state.assistant.room, allowed)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        nonlocal clients
        entry = await _socket_tab(ws, sessions)
        if entry is None:
            return
        tab, token = entry
        await ws.accept(subprotocol=SUBPROTOCOL if tab is not None else None)
        if sessions is None:
            clients += 1
            worker.set_clients(clients)
        else:
            assert tab is not None
            live = sessions.controls(tab)
            tab.sockets += 1
            sessions.touch(tab)
            if not live and sessions.controls(tab):
                worker.set_clients(1)
        last_seen = time.monotonic()
        last_pong = -float("inf")
        send_lock = asyncio.Lock()  # serialize status and pong frames on this socket only

        why = "client closed"

        async def reader() -> None:
            nonlocal last_seen, last_pong, why
            try:
                while True:
                    text = await ws.receive_text()  # any frame counts as a heartbeat
                    last_seen = time.monotonic()
                    if last_seen - last_pong < WS_RTT_INTERVAL_S:
                        continue
                    match = re.fullmatch(
                        rf"{WS_PING_PREFIX}([0-9]{{1,{WS_NONCE_MAX_DIGITS}}})", text
                    )
                    if match is not None:
                        async with send_lock:
                            await ws.send_text(f"{WS_PONG_PREFIX}{match[1]}")
                        last_pong = time.monotonic()
            except WebSocketDisconnect as exc:
                why = f"client closed (code {exc.code})"
            except Exception as exc:
                why = f"receive failed: {type(exc).__name__}: {exc}"

        reader_task = asyncio.create_task(reader())
        try:
            while not reader_task.done():
                if time.monotonic() - last_seen > ping_timeout_s:
                    why = f"no ping for {ping_timeout_s:g} s (ping timeout)"
                    break
                snapshot = worker.snapshot()
                if sessions is None:
                    async with send_lock:
                        await ws.send_text(snapshot.model_dump_json())
                else:
                    assert tab is not None
                    if sessions.tab(token, tab.browser) is None:
                        break
                    sessions.touch(tab)
                    async with send_lock:
                        await ws.send_json(
                            {
                                **snapshot.model_dump(mode="json"),
                                "operator": sessions.controls(tab),
                                "control_free": sessions.operator is None
                                or not sessions.controls(sessions.operator),
                            }
                        )
                await asyncio.sleep(PUSH_INTERVAL_S)
        except Exception as exc:
            why = f"send failed: {type(exc).__name__}: {exc}"  # client vanished mid-send
        finally:
            log.info("WebSocket ended: %s", why)
            reader_task.cancel()
            if sessions is None:
                clients -= 1
                worker.set_clients(clients)
                if clients == 0:
                    worker.client_gone()
            else:
                assert tab is not None
                live = sessions.controls(tab)
                tab.sockets -= 1
                if live:
                    operator_changed(live)
            # The reader can now be sending a pong. Let cancellation release its socket lock
            # before closing, without delaying the client-gone safety path above.
            with contextlib.suppress(asyncio.CancelledError):
                await reader_task
            try:
                await ws.close()
            except Exception:
                pass

    def refusal(request: Request) -> Response | None:
        """The answer for a request that must not reach the app (None: let it through)."""
        changes_state = request.method not in ("GET", "HEAD", "OPTIONS")
        problem = origin_problem(
            request.headers.get("host"), request.headers.get("origin"), changes_state
        )
        if problem:
            log.warning("refused %s %s: %s", request.method, request.url.path, problem)
            return JSONResponse({"ok": False, "error": f"forbidden: {problem}"}, status_code=403)
        path = request.url.path
        if path in assistant.PATHS:  # for a program with a key of its own, never for a browser
            return app.state.assistant.refusal(request)
        if (
            sessions is None
            or not path.startswith("/api/")
            or path in ("/api/health", "/api/pairing", "/api/session", "/api/shutdown")
        ):
            return None
        origin = request.headers.get("origin")
        if (
            path == "/api/status"
            and not changes_state
            and sessions.local(request.headers.get(PANEL_HEADER, ""), origin)
        ):
            return None
        host = request.headers["host"]
        browser = sessions.browser(request.cookies.get(sessions.cookie_name(host), ""), host)
        if browser is None:
            return _json({"error": "Pair this browser with the agent first."}, 401)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            return _json({"error": "panel origin required"}, 403)
        tab = sessions.tab(request.headers.get(TAB_HEADER, ""), browser)
        request.state.panel_tab = tab
        if changes_state:
            if origin != f"http://{host.lower()}" or tab is None:
                return _json({"error": "panel tab required"}, 403)
            if path not in (
                "/api/cmd",
                "/api/estop",
                "/api/stop",
                "/api/chat/stop",
                "/api/session/take",
                "/api/doctor",
            ):
                if not sessions.controls(tab):
                    return _json({"error": "Take control in this tab first."}, 403)
        elif path not in ("/api/camera.mjpg", "/api/camera/snapshot.jpg") and tab is None:
            return _json({"error": "panel tab required"}, 403)
        return None

    class SameOriginGate:
        """Origin, host and session checks in front of every HTTP request (pure ASGI: a
        BaseHTTPMiddleware copies every chunk of the camera stream through a task group)."""

        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                refused = refusal(Request(scope))
                if refused is not None:
                    await refused(scope, receive, send)
                    return
            await self.app(scope, receive, send)

    class SecurityHeaders:
        """Other sites cannot even show the camera stream in an <img>; no MIME type guessing;
        no stale cache for the API or the scripts."""

        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            path = scope["path"]
            started = False
            named_by_content = path.startswith("/static/app/assets/")

            async def send_with_headers(message: Message) -> None:
                nonlocal started
                if message["type"] == "http.response.start":
                    started = True
                    headers = MutableHeaders(scope=message)
                    headers["Cross-Origin-Resource-Policy"] = "same-origin"
                    headers["X-Content-Type-Options"] = "nosniff"
                    if path.startswith("/api/"):
                        headers["Cache-Control"] = "no-store"
                    elif path.startswith("/static/"):
                        # revalidate (cheap 304 via ETag): a UI update is never served stale
                        # except the compiled panel's files, whose names change with their content
                        kept = named_by_content and message["status"] in (200, 304)
                        headers["Cache-Control"] = IMMUTABLE if kept else "no-cache"
                await send(message)

            try:
                await self.app(scope, receive, send_with_headers)
            except Exception:
                if started:
                    raise
                # Otherwise the server's own 500 would go out without these headers.
                log.exception("unhandled error in %s %s", scope.get("method"), path)
                error = JSONResponse({"ok": False, "error": "internal error"}, status_code=500)
                await error(scope, receive, send_with_headers)

    # Each one added later wraps the earlier ones: gate (innermost), body limit, headers (outer),
    # so a refused or oversized request carries the headers too.
    app.add_middleware(SameOriginGate)
    app.add_middleware(BodyLimit)
    app.add_middleware(SecurityHeaders)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app

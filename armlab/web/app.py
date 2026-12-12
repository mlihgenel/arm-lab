"""FastAPI app: REST commands, status WebSocket and the static UI (docs/protocol.md).

The app talks to the hardware worker only through the duck-typed ``WorkerLike`` protocol.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import contextlib
import hashlib
import json
import logging
import mimetypes
import re
import secrets
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from armlab import hub
from armlab.cli.daemon import STOP_TOKEN_HEADER
from armlab.jobs.manager import JobManager, Refused
from armlab.protocol import (
    SCHEMA_VERSION,
    Ack,
    Command,
    CommandType,
    ErrorCode,
    ErrorMsg,
    PendingCommand,
    StatusSnapshot,
)
from armlab.recording import DatasetConflict
from armlab.targets import load_targets

STATIC_DIR = Path(__file__).parent / "static"
# Windows reads MIME types from the registry, where .js is sometimes text/plain; with nosniff
# (below) the browser would then refuse to run the panel's scripts. Python also lacks some of
# these on its own (.mjs, .glb, .woff2 depend on the version and the OS).
MIME_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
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
NO_FRAME_DETAIL = "No camera image (not connected or frame is stale)."
PREVIEW_OFF_DETAIL = "Live preview is off or the camera is not connected."
MJPEG_BOUNDARY = "frame"
# The stream sleeps until the encoder announces a new frame (no per-client polling: a 5 ms poll
# cost ~18 % of an Orin core per viewer). This is only the longest sleep, so mode changes and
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

    def preview_latest(self) -> tuple[int, bytes] | None: ...  # (seq, jpeg) of the live preview

    def preview_active(self) -> bool: ...  # camera connected and preview mode != off
    def preview_subscribe(self, callback: Callable[[], None]) -> Callable[[], None]: ...


# ---------------------------------------------------------------- request origin
# The agent listens on loopback, but a web page open in the user's browser can still reach it:
# - cross-site requests: a "simple" POST (text/plain body, no preflight) runs a command even
#   though the page cannot read the answer, and any page may open a WebSocket;
# - DNS rebinding: a site whose name resolves to 127.0.0.1 is then same-origin with the agent.
# So every request must name a loopback host, and a request that changes something (POST, the
# WebSocket) must come from the panel's own origin when the client sends one. Browsers always
# send Origin on such requests; command line tools (curl, `armlab stop`) send none.
LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):  # [::1]:8000
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def origin_problem(host: str | None, origin: str | None, changes_state: bool) -> str | None:
    """Why a request must be refused, or None. ``host`` and ``origin`` are the raw headers."""
    if not host or _host_name(host) not in LOOPBACK_NAMES:
        return f"host {host!r} is not this computer"
    if changes_state and origin is not None and origin.lower() != f"http://{host.lower()}":
        return f"origin {origin!r} is not the panel"
    return None


def _json(model_or_dict: Any, status: int = 200) -> JSONResponse:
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
    except (TimeoutError, asyncio.TimeoutError):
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
    try:
        yield
    finally:
        task.cancel()


def content_security_policy(html: str) -> str:
    """What the panel page may load: only the agent's own files. The one inline script is the
    import map for the 3D view, allowed by its hash. Alpine evaluates its attributes, hence
    'unsafe-eval'; it also sets inline styles."""
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
        for body in re.findall(
            r'<script type="importmap">(.*?)</script>', html.replace("\r\n", "\n"), re.S
        )
    ]
    return "; ".join(
        [
            "default-src 'self'",
            " ".join(["script-src 'self' 'unsafe-eval'", *hashes]),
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


def _add_job_routes(app: FastAPI, worker: WorkerLike, jobs: JobManager) -> None:
    def reply(status: int, **body) -> JSONResponse:
        return JSONResponse({"ok": status < 300, **body}, status_code=status, headers=_NO_STORE)

    @app.get("/api/jobs")
    async def list_jobs(limit: int = 50) -> JSONResponse:
        records = await run_in_threadpool(jobs.store.list)
        return reply(200, jobs=records[: max(1, limit)])

    @app.post("/api/jobs")
    async def submit_job(request: Request) -> JSONResponse:
        try:
            body = json.loads(await request.body())
            kind, dataset, params = body["kind"], body.get("dataset"), body.get("params") or {}
            if not isinstance(kind, str) or not isinstance(params, dict):
                raise TypeError
            if "path" in body or "dataset_id" in params:
                raise ValueError
            if "dataset_id" in body:
                params["dataset_id"] = body["dataset_id"]
        except (ValueError, KeyError, TypeError):
            return reply(400, error="body must be {kind, dataset, params}")

        def submit() -> dict:
            return jobs.submit(kind, dataset, worker.job_params(kind, dataset, params))

        try:
            record = await run_in_threadpool(submit)
        except ValueError as exc:
            return reply(400, error=str(exc))
        except (Refused, DatasetConflict) as exc:
            return reply(409, error=str(exc))
        return reply(202, id=record["id"])

    @app.get("/api/jobs/{job_id}/log")
    async def job_log(job_id: str, tail: int = 200) -> JSONResponse:
        try:
            await run_in_threadpool(jobs.store.get, job_id)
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


def create_app(
    worker: WorkerLike,
    *,
    ping_timeout_s: float = 2.0,
    stop_token: str | None = None,
    jobs: JobManager | None = None,
) -> FastAPI:
    """``stop_token`` enables ``POST /api/shutdown`` (``armlab stop`` on every OS); the agent
    sets ``app.state.request_exit`` to the function that ends the server."""
    app = FastAPI(title="arm-lab", docs_url=None, redoc_url=None, lifespan=_lifespan)
    app.state.request_exit = None
    clients = 0
    commands: dict[uuid.UUID, tuple[Command, concurrent.futures.Future[Ack | ErrorMsg]]] = {}

    policy = content_security_policy((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/")
    async def index() -> FileResponse:
        headers = {**_NO_STORE, "Content-Security-Policy": policy}
        return FileResponse(STATIC_DIR / "index.html", headers=headers)

    @app.get("/api/status")
    async def status() -> JSONResponse:
        return _json(worker.snapshot())

    @app.post("/api/shutdown")
    async def shutdown(request: Request) -> JSONResponse:
        given = request.headers.get(STOP_TOKEN_HEADER, "")
        request_exit = app.state.request_exit
        if not stop_token or request_exit is None or not secrets.compare_digest(given, stop_token):
            return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
        log.info("shutdown requested by `armlab stop`")
        request_exit()
        return JSONResponse({"ok": True}, status_code=202)

    @app.post("/api/cmd")
    async def cmd(request: Request) -> JSONResponse:
        cmd_id = uuid.uuid4().hex
        try:
            body = json.loads(await request.body())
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
        if "request_id" not in body or command.type in (CommandType.STOP, CommandType.ESTOP):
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

    @app.get("/api/datasets")
    async def datasets() -> JSONResponse:
        # disk scan: keep it off the event loop (it would stall /ws and the camera stream)
        return _json({"datasets": await run_in_threadpool(worker.datasets)})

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
        _add_job_routes(app, worker, jobs)

    @app.get("/api/hub")
    async def hub_identity() -> JSONResponse:
        # who this computer is logged in as; never the token itself
        return _json(await run_in_threadpool(hub.identity))

    @app.get("/api/targets")
    async def list_targets() -> JSONResponse:
        try:
            targets = await run_in_threadpool(load_targets)
        except (OSError, ValueError) as exc:
            return _json({"targets": [], "error": str(exc)})
        return _json({"targets": [{"name": n, "ssh": t.ssh} for n, t in targets.items()]})

    @app.get("/api/config")
    async def config() -> JSONResponse:
        return _json(worker.public_config())

    @app.get("/api/camera/snapshot.jpg")
    async def camera_snapshot() -> Response:
        try:
            jpeg = await run_in_threadpool(worker.camera_jpeg)
        except Exception as exc:
            return _json({"detail": f"{type(exc).__name__}: {exc}"}, status=500)
        if jpeg is None:
            return _json({"detail": NO_FRAME_DETAIL}, status=503)
        return Response(content=jpeg, media_type="image/jpeg", headers=_NO_STORE)

    @app.get("/api/camera.mjpg")
    async def camera_stream(request: Request) -> Response:
        if not worker.preview_active():
            return _json({"detail": PREVIEW_OFF_DETAIL}, status=503)

        async def frames():
            loop = asyncio.get_running_loop()
            new_frame = asyncio.Event()
            unsubscribe = worker.preview_subscribe(lambda: loop.call_soon_threadsafe(new_frame.set))
            try:
                async for part in _frames(new_frame):
                    yield part
            finally:
                unsubscribe()

        async def _frames(new_frame: asyncio.Event):
            last_seq = -1
            idle_since = time.monotonic()
            while worker.preview_active():
                if await request.is_disconnected():
                    return
                latest = worker.preview_latest()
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

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        nonlocal clients
        problem = origin_problem(ws.headers.get("host"), ws.headers.get("origin"), True)
        if problem:
            log.warning("refused WebSocket: %s", problem)
            await ws.close(code=1008)  # before accept: the handshake gets HTTP 403
            return
        await ws.accept()
        clients += 1
        worker.set_clients(clients)
        last_seen = time.monotonic()

        why = "client closed"

        async def reader() -> None:
            nonlocal last_seen, why
            try:
                while True:
                    await ws.receive_text()  # any frame counts as a heartbeat
                    last_seen = time.monotonic()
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
                await ws.send_text(worker.snapshot().model_dump_json())
                await asyncio.sleep(PUSH_INTERVAL_S)
        except Exception as exc:
            why = f"send failed: {type(exc).__name__}: {exc}"  # client vanished mid-send
        finally:
            log.info("WebSocket ended: %s", why)
            reader_task.cancel()
            clients -= 1
            worker.set_clients(clients)
            if clients == 0:
                worker.client_gone()
            try:
                await ws.close()
            except Exception:
                pass

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next) -> Response:
        changes_state = request.method not in ("GET", "HEAD", "OPTIONS")
        problem = origin_problem(
            request.headers.get("host"), request.headers.get("origin"), changes_state
        )
        if problem:
            log.warning("refused %s %s: %s", request.method, request.url.path, problem)
            return JSONResponse({"ok": False, "error": f"forbidden: {problem}"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def no_store(request: Request, call_next) -> Response:
        response = await call_next(request)
        # Other sites cannot even show the camera stream in an <img>; no MIME type guessing.
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/"):
            # revalidate (cheap 304 via ETag) so a UI update is never served from a stale cache
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app

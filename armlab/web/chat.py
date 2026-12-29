"""The addresses of the chat (docs/protocol.md). The answer comes over ``/ws/chat`` and not over
HTTP: a browser opens only a few HTTP connections to a server, and E-STOP must never wait for one.
Each message there is the whole state, so a tab that comes later or was slow misses nothing."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from armlab.assistant import episodes
from armlab.assistant.room import Refused, Room

PAUSE_S = 0.1  # between two messages
CHECK_S = 1.0  # how soon a session that has ended is noticed


def add_routes(
    app: FastAPI,
    room: Room,
    read: Callable[[Request], Awaitable[dict[str, Any]]],
    reply: Callable[..., JSONResponse],
) -> None:
    def refuse(why: str, status: int, **more: Any) -> JSONResponse:
        return reply({"ok": False, "error": why, **more}, status)

    async def carried_out(work: Awaitable[dict[str, Any]]) -> JSONResponse:
        try:
            return reply({"ok": True, **await work})
        except Refused as exc:
            return refuse(str(exc), 409, code=exc.code)
        except ValueError as exc:
            return refuse(str(exc), 400)
        except KeyError:
            return refuse("This chat is no longer there.", 404)
        except OSError as exc:
            return refuse(f"It could not be saved: {exc.strerror or 'disk error'}.", 500)

    @app.get("/api/chat")
    async def chat_state() -> JSONResponse:
        return reply(await room.state())

    @app.get("/api/chat/list")
    async def chat_list() -> JSONResponse:
        return reply({"chats": await asyncio.to_thread(room.chats.list)})

    @app.post("/api/chat/message")
    async def chat_message(request: Request) -> JSONResponse:
        async def work() -> dict[str, Any]:
            body = await read(request)
            url = f"http://127.0.0.1:{request.scope['server'][1]}"
            return await room.say(
                body.get("text"), body.get("chat"), url, body.get("sent"), body.get("about")
            )

        return await carried_out(work())

    @app.post("/api/chat/stop")
    async def chat_stop() -> JSONResponse:
        room.stop()
        return reply({"ok": True})

    @app.post("/api/chat/answer")
    async def chat_answer(request: Request) -> JSONResponse:
        async def work() -> dict[str, Any]:
            room.answer((await read(request)).get("answer"))
            return {}

        return await carried_out(work())

    @app.post("/api/chat/{chat_id}/cards/{card_id}")
    async def chat_card(chat_id: str, card_id: str, request: Request) -> JSONResponse:
        async def work() -> dict[str, Any]:
            body = await read(request)
            episodes.port.set(request.scope["server"][1])
            return await room.decide(chat_id, card_id, body.get("outcome"))

        return await carried_out(work())

    @app.post("/api/chat/settings")
    async def chat_settings(request: Request) -> JSONResponse:
        async def work() -> dict[str, Any]:
            await room.change(await read(request))
            return await room.state()

        return await carried_out(work())

    @app.get("/api/chat/{chat_id}")
    async def chat_read(chat_id: str, request: Request) -> JSONResponse:
        async def work() -> dict[str, Any]:
            episodes.port.set(request.scope["server"][1])
            return await room.read(chat_id)

        return await carried_out(work())

    @app.post("/api/chat/{chat_id}/delete")
    async def chat_delete(chat_id: str) -> JSONResponse:
        async def work() -> dict[str, Any]:
            if not await room.delete(chat_id):
                raise KeyError(chat_id)
            return {}

        return await carried_out(work())


async def serve_chat(ws: WebSocket, room: Room, allowed: Callable[[], bool]) -> None:
    """Serve an accepted socket until it closes or its session has ended."""
    changed = room.listen()
    changed.set()

    async def reader() -> None:  # nothing is expected: it only notices the end
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                await ws.receive_text()

    reading = asyncio.create_task(reader())
    try:
        while not reading.done() and allowed():
            waiting = asyncio.ensure_future(changed.wait())
            done, _ = await asyncio.wait(
                {waiting, reading}, timeout=CHECK_S, return_when=asyncio.FIRST_COMPLETED
            )
            waiting.cancel()
            if waiting in done:
                changed.clear()
                await ws.send_json(await room.state())
                await asyncio.sleep(PAUSE_S)
        if not reading.done():
            await ws.close(code=1008)
    except (WebSocketDisconnect, RuntimeError):
        pass  # it closed while something was sent
    finally:
        room.unlisten(changed)
        reading.cancel()

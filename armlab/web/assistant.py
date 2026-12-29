"""The routes of the assistant (docs/protocol.md). ``PATHS`` are for programs with a key of their
own: an AI app, and nothing that runs in a browser. The others are for the panel."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Coroutine
from functools import partial
from typing import Any

import anyio
import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.background import BackgroundTask

from armlab import paths
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import (
    data,
    episodes,
    exams,
    experimenting,
    instructions,
    looks,
    moves,
    proposals,
    scenes,
    screen,
    status,
)
from armlab.assistant.calls import CallLog, Limits
from armlab.assistant.experiments import Experiments
from armlab.assistant.keys import Key, KeyStore
from armlab.assistant.registry import Outcome, Registry, Tool, ToolError
from armlab.assistant.room import Room, Turn
from armlab.assistant.watch import Watch, go_on, watching
from armlab.jobs.manager import JobManager
from armlab.protocol import Command, CommandType, State
from armlab.stills import Stills
from armlab.web import chat, experiments
from armlab.web.mergecheck import MergeCheck
from armlab.web.scenechecks import SceneCheck

log = logging.getLogger(__name__)

TOOLS, CALL = "/api/assistant/tools", "/api/assistant/call"
PATHS = frozenset({TOOLS, CALL})
_NO_STORE = {"Cache-Control": "no-store"}
GONE = "The app went away, so it was ended."
DELETED = "Its key was deleted, so it was ended."
NO_TURN = "The person stopped this, or its turn is over."
NO_KEY = "This key does not work here. A person can make one in the panel, under Settings, AI apps."


def _reply(content: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(content, status_code=status_code, headers=_NO_STORE)


def _refuse(why: str, status_code: int) -> JSONResponse:
    return _reply({"ok": False, "error": why}, status_code)


async def _object(request: Request) -> dict[str, Any]:
    try:
        body = json.loads(await request.body())
    except (ValueError, RecursionError):
        raise ValueError("The request is not valid JSON.") from None
    if not isinstance(body, dict):
        raise ValueError("The request must be an object.")
    return body


def make_tools(
    runtime: AgentRuntime,
    jobs: JobManager | None,
    checker: SceneCheck,
    planner: moves.PlanCheck,
    merger: MergeCheck,
    box: proposals.Proposals,
    stills: Stills,
    live_checker: SceneCheck | None = None,
    lab: Experiments | None = None,
) -> list[Tool]:
    return [
        *status.tools(runtime, jobs),
        *scenes.tools(checker, scenes.MadeBy(), runtime),
        *moves.tools(runtime, jobs, planner, live_checker or checker),
        *data.tools(runtime, jobs, merger),
        *looks.tools(runtime, stills),
        *episodes.tools(runtime, jobs, lab),
        *exams.tools(runtime, jobs, lab),
        *proposals.tools(box, lab),
        *([] if lab is None else experimenting.tools(runtime, jobs, lab)),
        *screen.tools(runtime, jobs),
    ]


async def _while_there(
    request: Request, work: Coroutine[Any, Any, Outcome], deleted: asyncio.Event, why_not: str
) -> Outcome:
    """Cancel ``work`` as soon as the program that asked closes the connection or loses its key."""
    task, gone = asyncio.ensure_future(work), asyncio.ensure_future(request.receive())
    lost = asyncio.ensure_future(deleted.wait())
    try:
        await asyncio.wait({task, gone, lost}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            task.cancel()
            await asyncio.wait({task})
        if task.cancelled():
            why = why_not if deleted.is_set() else GONE
            return Outcome({"ok": False, "error": why}, why)
        return task.result()
    finally:
        task.cancel()
        gone.cancel()
        lost.cancel()


class Assistant:
    def __init__(self, runtime: AgentRuntime, jobs: JobManager | None) -> None:
        self.runtime, self._jobs = runtime, jobs
        folder = paths.state_dir() / "assistant"
        self.keys = KeyStore(folder / "keys.json")
        self.calls = CallLog(folder / "calls.jsonl")
        self.limits = Limits()
        self.proposals = proposals.Proposals(folder / "proposals.json", runtime)
        # Its own ones: they do not end the check of a person.
        scene_check, planner, merger = SceneCheck(), moves.PlanCheck(), MergeCheck()
        live_checker = SceneCheck()
        self.experiments = Experiments(folder / "experiments")
        self.port: int | None = None  # where this agent listens, when it does
        self._watch: Watch | None = None
        self._watching: asyncio.Task[None] | None = None
        stills = Stills(lambda: runtime.recording_dataset() is not None)
        self._checks = (scene_check, planner, merger, stills, live_checker)
        self.registry = Registry(
            make_tools(
                runtime,
                jobs,
                scene_check,
                planner,
                merger,
                self.proposals,
                stills,
                live_checker,
                self.experiments,
            )
        )

        async def stop_arm() -> None:
            await asyncio.wait_for(
                asyncio.wrap_future(runtime.request_stop(Command(type=CommandType.STOP).id)), 5
            )

        stops = lambda: runtime.person_stops  # noqa: E731
        resolve_about = partial(screen.resolve_about, runtime=runtime, jobs=jobs)
        self.room = Room(
            folder,
            self.keys,
            self.registry,
            stops,
            stop_arm,
            self._end_panel,
            resolve_about,
            self.experiments,
            lambda: runtime.person_estops,
        )
        self._reader = anyio.CapacityLimiter(2)  # threads that no tool can take
        self._running: defaultdict[str, set[asyncio.Event]] = defaultdict(set)  # calls by key
        self._told: set[str] = set()  # keys whose too many calls are noted already

    def open(self) -> None:
        """In the event loop, once: from now on experiments go on by themselves."""
        if self._jobs is None:
            return
        watch = self._watch = watching(self.experiments, self._jobs, self.room)

        def url() -> str | None:
            return None if self.port is None else f"http://127.0.0.1:{self.port}"

        self._watching = asyncio.create_task(go_on(watch, self.experiments, self.room, url))

    async def close(self) -> None:
        watching, self._watching = self._watching, None
        if self._watch is not None and watching is not None:
            self._watch.close()
            watching.cancel()
            await asyncio.wait({watching})
        await self.room.close()
        for check in self._checks:
            check.close()

    def refusal(self, request: Request) -> Response | None:
        """In front of ``PATHS``. Host and Origin were compared before; here no Origin is right."""
        if "origin" in request.headers or "sec-fetch-site" in request.headers:
            return _refuse("This address is for programs, not for web pages.", 403)
        scheme, _, secret = request.headers.get("authorization", "").partition(" ")
        key = self.keys.find(secret.strip()) if scheme.lower() == "bearer" else None
        if key is None:
            refused = _refuse(NO_KEY, 401)
            refused.background = BackgroundTask(self._refresh)
            return refused
        request.state.assistant_key = key
        return None

    async def _refresh(self) -> None:
        if self._reader.available_tokens:  # wrong keys must not queue up
            await anyio.to_thread.run_sync(self.keys.refresh, limiter=self._reader)

    async def deleted(self, key: Key) -> Response | None:
        """Another agent of this computer may have deleted the key since this one read the file."""
        there = await anyio.to_thread.run_sync(self.keys.still_there, key, limiter=self._reader)
        return None if there else _refuse(NO_KEY, 401)

    async def call(self, request: Request, body: dict[str, Any]) -> Response:
        key: Key = request.state.assistant_key
        name, arguments = body["name"], body.get("arguments", {})
        if key.via != "panel":
            return await self._call(request, key, name, arguments)
        step = self.room.enter(name, arguments, body.get("seq"), body.get("turn"))
        if step is None:
            return _refuse(NO_TURN, 409)
        outcome = None
        try:
            reply = await self._call(request, key, name, arguments, step["turn"])
            if isinstance(reply, _Answered):
                outcome = reply.outcome
                card = outcome.card
                why = None if card is None else await self.room.show(step, name, arguments, card)
                if why is not None:
                    outcome = Outcome({"ok": False, "error": why}, why)
                    return _reply(outcome.reply)
            else:
                outcome = Outcome(json.loads(reply.body), "")
            return reply
        finally:
            self.room.leave(step, outcome)

    async def _call(
        self, request: Request, key: Key, name: str, arguments: Any, turn: Turn | None = None
    ) -> Response:
        tool = self.registry.tools.get(name)
        if tool is not None and tool.unlimited:  # Stop waits for nothing, not even for the disk
            return self._answer(key, name, await self.registry.call(name, arguments, key))
        if (why := self.limits.enter(key.id)) is not None:
            reply = _refuse(why, 429)
            if key.id not in self._told:  # an app that goes on asking would fill the list
                self._told.add(key.id)
                reply.background = BackgroundTask(self.calls.add, key, _named(tool), False, why)
            return reply
        self._told.discard(key.id)
        deleted = asyncio.Event()
        self._running[key.id].add(deleted)  # before the check: a deletion after it is noticed
        try:
            if (refused := await self.deleted(key)) is not None:
                return refused
            if deleted.is_set():
                return _refuse(NO_KEY, 401) if turn is None else _refuse(NO_TURN, 409)
            asks = () if turn is None else (partial(self._ask, turn, arguments=arguments),)
            work = self.registry.call(name, arguments, key, *asks)
            # In the chat Stop also ends what still waits for a thread. What a thread has begun
            # goes on to its end, and is waited for.
            ends = turn is not None or (tool is not None and tool.moves)
            why = DELETED if turn is None else NO_TURN
            outcome = await (_while_there(request, work, deleted, why) if ends else work)
        finally:
            self._running[key.id].discard(deleted)
            if not self._running[key.id]:
                del self._running[key.id]
            self.limits.leave(key.id)
        return self._answer(key, _named(tool), outcome)

    async def _ask(self, turn: Turn, tool: Tool, *, arguments: Any = None) -> None:
        """The last look before a tool of the chat does something."""
        if tool.moves:
            await self.room.may_move(
                turn, tool.name, lambda: self._permission_is_missing(tool, arguments)
            )
        if not self.room.goes_on(turn):
            raise ToolError(NO_TURN)

    def _permission_is_missing(self, tool: Tool, arguments: Any = None) -> bool:
        """And a person could give it: with a real arm or a locked one the tool says why not."""
        snap = self.runtime.snapshot()
        connects = tool.connects and (
            tool.name != "sim_run_model"
            or (isinstance(arguments, dict) and arguments.get("scene") == "own")
        )
        still = snap.state is State.ESTOP or (snap.state is State.DISCONNECTED and not connects)
        return snap.sim and snap.mode == "run" and not still and not snap.assistant.allowed

    def _end_panel(self) -> None:
        if (key := self.keys.panel()) is not None:
            self.end(key.id)

    def end(self, key_id: str) -> None:
        """What an app moves ends with its key. In the event loop."""
        for deleted in self._running.get(key_id, ()):
            deleted.set()

    def _answer(self, key: Key, tool: str, outcome: Outcome) -> Response:
        ok = outcome.reply["ok"]
        noted = BackgroundTask(self.calls.add, key, tool, ok, outcome.note)  # after the answer
        return _Answered(outcome, noted)


class _Answered(JSONResponse):
    def __init__(self, outcome: Outcome, background: BackgroundTask) -> None:
        super().__init__(outcome.reply, headers=_NO_STORE, background=background)
        self.outcome = outcome


def _named(tool: Tool | None) -> str:
    """What an app calls a tool that is not there can be anything: it is not kept."""
    return "unknown tool" if tool is None else tool.name


def add_routes(app: FastAPI, runtime: AgentRuntime, jobs: JobManager | None) -> Assistant:
    here = Assistant(runtime, jobs)

    @app.get(TOOLS)
    async def assistant_tools(request: Request) -> Response:
        key: Key = request.state.assistant_key
        if (refused := await here.deleted(key)) is not None:
            return refused
        return _reply(
            {
                "instructions": instructions.text(key.access),
                "tools": here.registry.listed(key.access),
            }
        )

    @app.post(CALL)
    async def assistant_call(request: Request) -> Response:
        try:
            body = await _object(request)
        except ValueError as exc:
            return _refuse(str(exc), 400)
        name = body.get("name")
        if not isinstance(name, str):
            return _refuse("The name of a tool is missing.", 400)
        episodes.port.set(request.scope["server"][1])
        return await here.call(request, body)

    @app.get("/api/assistant/keys")
    async def assistant_keys() -> JSONResponse:
        def rows() -> list[dict[str, Any]]:
            return [
                {
                    "id": key.id,
                    "name": key.name,
                    "access": key.access,
                    "pictures": key.pictures,
                    "created_at": key.created_at,
                    "last_used": here.calls.last_used(key.id),
                }
                for key in here.keys.list()
            ]

        try:
            return _reply({"keys": await anyio.to_thread.run_sync(rows)})
        except OSError as exc:
            return _refuse(f"The keys could not be read: {exc.strerror or 'disk error'}.", 500)

    @app.post("/api/assistant/keys")
    async def make_key(request: Request) -> JSONResponse:
        try:
            body = await _object(request)
            name, access = body.get("name"), body.get("access")
            if not isinstance(name, str) or not isinstance(access, str):
                raise ValueError("The name or the permission is missing.")
            key, secret = await anyio.to_thread.run_sync(
                here.keys.make, name, access, body.get("pictures", False)
            )
        except ValueError as exc:
            return _refuse(str(exc), 400)
        except OSError as exc:
            return _refuse(f"The key could not be saved: {exc.strerror or 'disk error'}.", 500)
        log.info("a key for the AI app %r was made (%s)", key.name, key.access)
        return _reply({"ok": True, "id": key.id, "key": secret})

    @app.post("/api/assistant/keys/{key_id}/delete")
    async def delete_key(key_id: str) -> JSONResponse:
        try:
            gone = await anyio.to_thread.run_sync(here.keys.delete, key_id)
        except OSError as exc:
            why = f"The key could not be deleted: {exc.strerror or 'disk error'}. It still works."
            return _refuse(why, 500)
        here.end(key_id)
        return _reply({"ok": True}) if gone else _refuse("This key is no longer there.", 404)

    @app.get("/api/assistant/calls")
    async def assistant_calls() -> JSONResponse:
        return _reply({"calls": await anyio.to_thread.run_sync(here.calls.recent)})

    @app.get("/api/assistant/proposals")
    async def assistant_proposals() -> JSONResponse:
        try:
            return _reply({"proposals": await anyio.to_thread.run_sync(here.proposals.open)})
        except OSError as exc:
            why = f"The suggestions could not be read: {exc.strerror or 'disk error'}."
            return _refuse(why, 500)

    @app.post("/api/assistant/proposals/{proposal_id}/dismiss")
    async def dismiss_proposal(proposal_id: str) -> JSONResponse:
        try:
            gone = await anyio.to_thread.run_sync(here.proposals.dismiss, proposal_id)
        except OSError as exc:
            why = f"The suggestion could not be removed: {exc.strerror or 'disk error'}."
            return _refuse(why, 500)
        return _reply({"ok": True}) if gone else _refuse("It is no longer there.", 404)

    chat.add_routes(app, here.room, _object, _reply)
    experiments.add_routes(app, here.experiments, here.room, _reply)
    return here

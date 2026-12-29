"""The experiments for the panel (docs/protocol.md). The assistant has tools of its own for them:
only a person starts, stops, continues or ends one."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from armlab.assistant.experiments import Experiment, Experiments, NotNow
from armlab.assistant.proposals import named_model
from armlab.assistant.room import Room

log = logging.getLogger(__name__)

INSIDE = {"held", "events", "wakes", "wake_at", "reminded", "looked"}
DAMAGED = "The record of this experiment is damaged."


def _row(one: Experiment) -> dict[str, Any]:
    about = {"id", "goal", "by", "created_at", "started_at", "ended_at", "end", "paused"}
    return {**one.model_dump(mode="json", include=about), "state": one.state}


def shown(one: Experiment) -> dict[str, Any]:
    models = {model for step in one.steps for model in (step.result or {}).get("scores", ())}
    return {
        **one.model_dump(mode="json", exclude=INSIDE),
        "state": one.state,
        "left": one.left(),
        "names": {model: named_model(model) for model in sorted(models)},
    }


def add_routes(
    app: FastAPI, lab: Experiments, room: Room, reply: Callable[..., JSONResponse]
) -> None:
    def refuse(why: str, status: int) -> JSONResponse:
        return reply({"ok": False, "error": why}, status)

    async def answer(work: Callable[[], dict[str, Any]]) -> JSONResponse:
        try:
            return reply({"ok": True, **await asyncio.to_thread(work)})
        except KeyError:
            return refuse("There is no such experiment.", 404)
        except NotNow as exc:
            return refuse(str(exc), 409)
        except ValueError as exc:
            log.warning("an experiment cannot be read: %s", type(exc).__name__)
            return refuse(DAMAGED, 500)
        except OSError as exc:
            return refuse(f"It could not be saved: {exc.strerror or 'disk error'}.", 500)

    @app.get("/api/experiments")
    async def experiments() -> JSONResponse:
        rows, broken = await asyncio.to_thread(lab.all)
        return reply({"experiments": [_row(one) for one in rows], "unreadable": broken})

    @app.get("/api/experiments/{name}")
    async def experiment(name: str) -> JSONResponse:
        return await answer(lambda: {"experiment": shown(lab.get(name))})

    @app.post("/api/experiments/{name}/put_aside")
    async def put_aside(name: str) -> JSONResponse:
        def work() -> dict[str, Any]:
            lab.put_aside(name)
            return {}

        return await answer(work)

    @app.post("/api/experiments/{name}/{what}")
    async def change_experiment(name: str, what: str) -> JSONResponse:
        does: dict[str, Callable[[str], Experiment]] = {
            "start": lab.start,
            "pause": lambda name: lab.pause(name, "stopped"),
            "go_on": lab.go_on,
            "end": lab.stop,
        }
        if what not in does:
            return refuse("This cannot be done with an experiment.", 404)
        made = await answer(lambda: {"experiment": shown(does[what](name))})
        turn = room.turn
        if what in ("pause", "end") and turn is not None and turn.experiment == name:
            room.stop()  # a job that runs goes on: Activity cancels it, Training a training
        return made

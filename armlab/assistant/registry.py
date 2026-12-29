"""The tools, whoever asks: an AI app through MCP now, the chat of the panel later."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any, Literal

import anyio
import anyio.to_thread
from pydantic import BaseModel, ConfigDict, ValidationError

from armlab import paths
from armlab.assistant.keys import Access, Key
from armlab.jobs import mask_paths

log = logging.getLogger(__name__)

# Tools work in threads of their own: an AI app cannot take those of the panel.
THREADS = 4
FAILED = "Something went wrong in arm-lab. The agent log has the details."
caller: ContextVar[str] = ContextVar("caller")  # the name of its key
_agreed: ContextVar[dict[str, Any] | None] = ContextVar("agreed", default=None)
ONLY_LOOK = "This key may only look. A person can make one that may act, under Settings."


class ToolError(Exception):
    """Why a tool did not do it and what to do now, in one sentence for the model."""

    code: str | None = None  # for the program between, when it has to tell this one from others


class UnknownTool(ToolError):
    code = "unknown_tool"


class Changed(ToolError):
    """What was asked for rests on something that a person or an app changed meanwhile."""

    code = "changed"


class Unsure(ToolError):
    """It failed while it began: it may be there all the same."""

    code = "unsure"


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


ONLY_PICTURES = (
    "Pictures of recordings are switched off for this key. A person can make a key that "
    "may see them, under Settings, AI apps."
)
PANEL_PICTURES = (
    "Pictures of recordings are switched off for this chat. A person can switch them on under "
    "Settings, AI apps, Assistant in the panel: Let it see pictures of recordings."
)


@dataclass(frozen=True)
class Picture:
    mime: str
    data: str
    label: str


@dataclass(frozen=True)
class Card:
    """What the assistant of the panel wants to begin, for a person who decides. The same request
    makes an equal card as long as nothing that it rests on has changed."""

    kind: Literal["training", "episodes", "exam", "scene_change", "experiment"]
    title: str
    body: dict[str, Any]
    warnings: tuple[str, ...] = ()  # to know before saying yes; no part of what is agreed to

    def same(self, kept: dict[str, Any]) -> bool:
        """Whether ``kept`` is this card. Another warning does not make it another one."""
        return {"kind": self.kind, "title": self.title, "body": self.body} == {
            name: kept.get(name) for name in ("kind", "title", "body")
        }


def has_agreed() -> bool:
    """Whether this is carried out because a person pressed its card."""
    return _agreed.get() is not None


def is_agreed(card: Card | None, *, required: bool = False) -> None:
    """The last look of a tool that begins something, at exactly what it is about to begin.
    ``Changed``: a person said yes to another card than this one."""
    agreed = _agreed.get()
    if required and agreed is None:
        raise ToolError("A person needs to keep the scene from the card in the panel.")
    if agreed is not None and (card is None or not card.same(agreed)):
        raise Changed("What this is about was changed meanwhile.")


@dataclass(frozen=True)
class Answer:
    result: dict[str, Any]
    link: str | None = None  # where the panel shows it, for example "/#/scenes"
    image: tuple[str, str] | None = None  # its MIME type, and the picture in base64
    note: str = ""  # for the list of calls
    images: tuple[Picture, ...] = ()


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    access: Access
    run: Callable[[Any], Answer | Awaitable[Answer]]  # an ``async def`` runs in the event loop
    read_only: bool = True
    unlimited: bool = False  # not counted and never made to wait: only for Stop
    moves: bool = False  # ends when the app that asked goes away
    connects: bool = False  # it can begin with the simulated arm not connected
    # Hints with which an app may decide whether it asks the person first. They protect nothing.
    destructive: bool = False  # something that was there before can be lost
    idempotent: bool = False  # the same again changes nothing more
    open_world: bool = False  # it also asks a service on the internet
    pictures: bool = False  # sends pictures of recordings
    panel_only: bool = False  # only in the panel chat, never listed or callable over MCP
    # With the key of the panel, ``run`` waits for a person when this gives a card. It checks what
    # ``run`` would check, and begins nothing.
    card: Callable[[Any], Card | None] | None = None


@dataclass(frozen=True)
class Outcome:
    reply: dict[str, Any]
    note: str
    card: Card | None = None


WAITS = {
    "begun": False,
    "next": "A card with this is in the chat now. Nothing has begun: the person decides on the "
    "card, and you hear of it with their next message. Say in one sentence what the card is for.",
}
WARNED = " Then tell each of the warnings in plain words, before they decide."


def _waits(card: Card) -> dict[str, Any]:
    if not card.warnings:
        return WAITS
    return {**WAITS, "next": WAITS["next"] + WARNED, "warnings": [*card.warnings]}


async def _go_on(tool: Tool) -> None:
    pass


def _schema(args: type[BaseModel]) -> dict[str, Any]:
    schema = args.model_json_schema()
    schema.pop("title", None)
    schema.pop("description", None)
    for field in schema["properties"].values():
        field.pop("title", None)
    return schema


def _wrong(exc: ValidationError) -> str:
    told = []
    for error in exc.errors(include_url=False, include_input=False)[:3]:
        where = ".".join(map(str, error["loc"]))
        told.append(f'"{where}": {error["msg"]}' if where else error["msg"])
    return "; ".join(told) + ". Correct the arguments and call it again."


def _hide(value: Any, places: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        return mask_paths(value, *places)
    if isinstance(value, dict):
        return {_hide(key, places): _hide(item, places) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_hide(item, places) for item in value]
    return value


class Registry:
    def __init__(self, tools: Iterable[Tool]) -> None:
        self.tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self.tools:
                raise ValueError(f"two tools are called {tool.name}")
            self.tools[tool.name] = tool
        self._threads = anyio.CapacityLimiter(THREADS)

    def listed(self, access: Access, *, panel: bool = False) -> list[dict[str, Any]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": _schema(tool.args),
                "access": tool.access,
                "read_only": tool.read_only,
                "destructive": tool.destructive,
                "idempotent": tool.read_only or tool.idempotent,
                "open_world": tool.open_world,
            }
            for tool in self.tools.values()
            if (access == "act" or tool.access == "look") and (panel or not tool.panel_only)
        ]

    async def call(
        self, name: str, arguments: Any, key: Key, first: Callable[[Tool], Awaitable[None]] = _go_on
    ) -> Outcome:
        """Never raises: a refusal is an answer that the model can act on. ``first`` can refuse
        with a ToolError or wait, when everything else is right."""
        return await self._answered(name, key.name, self._run(name, arguments, key, first))

    async def approved(self, card: dict[str, Any], by: str) -> Outcome:
        """Carry out what a person approved on the ``card`` that ``by`` asked for, and only that."""
        name = card["tool"]

        async def run() -> Answer:
            tool, args = self._checked(name, card["arguments"])
            _agreed.set(card)
            return await self._carry_out(tool, args)

        return await self._answered(name, by, run())

    async def card(self, name: str, arguments: Any) -> Card | None:
        """As it would be now. ToolError: it could not begin now."""
        tool, args = self._checked(name, arguments)
        if tool.card is None:
            return None
        return await anyio.to_thread.run_sync(tool.card, args, limiter=self._threads)

    async def _answered(self, name: str, by: str, work: Awaitable[Answer | Card]) -> Outcome:
        places = tuple(map(str, (paths.config_dir(), paths.data_dir(), paths.state_dir())))
        try:
            caller.set(by)
            answer = await work
        except ToolError as exc:
            why = _hide(str(exc), places)
            note = why if name in self.tools else "There is no such tool."
            code = {} if exc.code is None else {"code": exc.code}
            return Outcome({"ok": False, "error": why, **code}, note)
        except Exception:
            log.exception("the tool %r of an AI app failed", name)
            return Outcome({"ok": False, "error": FAILED}, FAILED)
        if isinstance(answer, Card):
            shown = {
                "ok": True,
                "result": _waits(answer),
                "link": None,
                "image": None,
                "images": [],
            }
            return Outcome(shown, _hide(f"card: {answer.title}", places), answer)
        reply = {
            "ok": True,
            "result": _hide(answer.result, places),
            "link": answer.link,
            "image": answer.image and {"mime": answer.image[0], "data": answer.image[1]},
            "images": [asdict(picture) for picture in answer.images],
        }
        return Outcome(reply, _hide(answer.note, places))

    async def _run(
        self, name: str, arguments: Any, key: Key, first: Callable[[Tool], Awaitable[None]]
    ) -> Answer | Card:
        tool = self.tools.get(name)
        if tool is None or (tool.panel_only and key.via != "panel"):
            raise UnknownTool(f'There is no tool "{name[:80]}". Ask for the list of tools again.')
        if tool.access == "act" and key.access != "act":
            raise ToolError(ONLY_LOOK)
        if tool.pictures and not key.pictures:
            raise ToolError(PANEL_PICTURES if key.via == "panel" else ONLY_PICTURES)
        tool, args = self._checked(name, arguments)
        if key.via == "panel" and (card := await self.card(name, arguments)) is not None:
            return card
        await first(tool)
        return await self._carry_out(tool, args)

    def _checked(self, name: str, arguments: Any) -> tuple[Tool, Any]:
        tool = self.tools.get(name)
        if tool is None:  # a card of another version
            raise UnknownTool("This arm-lab has no such tool.")
        if not isinstance(arguments, dict):
            raise ToolError("The arguments must be an object.")
        try:
            return tool, tool.args.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError(_wrong(exc)) from None

    async def _carry_out(self, tool: Tool, args: Any) -> Answer:
        if inspect.iscoroutinefunction(tool.run):
            return await tool.run(args)
        return await anyio.to_thread.run_sync(tool.run, args, limiter=self._threads)

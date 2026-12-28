"""Where the chat of the panel happens: the turn that goes on, its steps, Stop and the money.

The assistant's process is not believed. What it did is noted here, where its calls arrive; what
it may spend is told to it, and counted here."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.assistant import instructions, setup, spending
from armlab.assistant.chats import Chat, Chats, How
from armlab.assistant.keys import KeyStore
from armlab.assistant.process import Process
from armlab.assistant.registry import Outcome, Registry

log = logging.getLogger(__name__)

STOP_WORDS = frozenset({"stop", "dur", "durdur", "halt"})
LONGEST_TEXT = 20_000
LONGEST_CHAT = 150_000  # tokens
STEPS, TURN_USD = 12, 0.50
MONTHLY_USD, MOST_MONTHLY_USD = 10, 500
KEPT = 2000  # characters of what a step asked for and of what came back, for the person
CANCEL_S = 5.0  # for the process to end a turn by itself
LOOK_S = 0.1  # how soon a Stop of the arm ends the turn
HOWS = frozenset(How.__args__)


class Refused(Exception):
    """The chat does not go on now. ``code`` tells the panel what to show."""

    def __init__(self, code: str, why: str) -> None:
        super().__init__(why)
        self.code = code


BUSY = "The assistant is still answering. Wait, or press Stop."
WHY_NOT = {
    "not_installed": "The assistant is not installed on this computer.",
    "no_key": "No key for Anthropic was found on this computer.",
    "updated": "arm-lab was updated. This chat can be read; start a new one to go on.",
    "long": "This chat has become too long. Start a new one to go on.",
}


@dataclass
class Settings:
    model: str = "claude-opus-5-6"
    monthly_usd: float = MONTHLY_USD
    pictures: bool = False

    def changed(self, values: dict[str, Any]) -> Settings:
        """ValueError in words for a person."""
        if unknown := values.keys() - self.__dataclass_fields__.keys():
            raise ValueError(f"There is no setting {sorted(unknown)[0]!r}.")
        new = Settings(**{**self.__dict__, **values})
        if not isinstance(new.model, str) or new.model not in spending.PRICES:
            raise ValueError("This model cannot be chosen.")
        usd = new.monthly_usd
        number = isinstance(usd, int | float) and not isinstance(usd, bool)
        if not number or not 1 <= usd <= MOST_MONTHLY_USD:
            raise ValueError(f"The limit must be from 1 to {MOST_MONTHLY_USD} dollars.")
        if not isinstance(new.pictures, bool):
            raise ValueError("Pictures are on or off.")
        return new


@dataclass
class Turn:
    chat: str
    model: str
    text: str
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    began: float = field(default_factory=time.time)
    items: list[dict[str, Any]] = field(default_factory=list)  # each with ``seq``, in that order
    reserved: dict[int, float] = field(default_factory=dict)
    context: int = 0
    stopping: bool = False
    over: bool = False  # its end is being written
    stops: int = 0  # of the arm, when it began

    def shown(self) -> list[dict[str, Any]]:
        hidden = ("seq", "began")
        return [{k: v for k, v in item.items() if k not in hidden} for item in self.items]


class Room:
    """The event loop owns this. Files are read and written in threads, but for the few bytes that
    say what a request costs."""

    def __init__(
        self,
        folder: Path,
        keys: KeyStore,
        registry: Registry,
        stops: Callable[[], int],
        stop_arm: Callable[[], Awaitable[None]],
    ) -> None:
        self.keys, self.registry = keys, registry
        self.chats, self.ledger = Chats(folder / "chats"), spending.Ledger(folder / "spent.jsonl")
        self._file = folder / "chat.json"
        self.settings = self._read_settings()
        self._stops, self._stop_arm = stops, stop_arm
        self.turn: Turn | None = None
        self.ended: dict[str, Any] | None = None  # the turn before
        self._busy = False  # from the message until its turn has begun or was refused
        self._stop_soon = False  # Stop was pressed in that time
        self._process: Process | None = None
        self._listeners: set[asyncio.Event] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    def _read_settings(self) -> Settings:
        try:
            return Settings().changed(json.loads(self._file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning("the settings of the chat could not be read: %s", exc)
        return Settings()

    # ------------------------------------------------------------------ what the panel shows

    def state(self) -> dict[str, Any]:
        turn = self.turn
        return {
            "setup": setup.state(),
            "model": self.settings.model,
            "models": list(spending.PRICES),
            "pictures": self.settings.pictures,
            "month": {
                "used": round(self.ledger.month(), 4),
                "limit": self.settings.monthly_usd,
                "prices_as_of": spending.PRICES_AS_OF,
            },
            "turn": turn
            and {
                "chat": turn.chat,
                "id": turn.id,
                "text": turn.text,
                "t": turn.began,
                "stopping": turn.stopping,
                "items": turn.shown(),
            },
            "ended": self.ended,
        }

    def listen(self) -> asyncio.Event:
        changed = asyncio.Event()
        self._listeners.add(changed)
        return changed

    def unlisten(self, changed: asyncio.Event) -> None:
        self._listeners.discard(changed)

    def _changed(self) -> None:
        for listener in self._listeners:
            listener.set()

    # ------------------------------------------------------------------ what a person does

    async def say(self, text: Any, chat: Any, agent_url: str) -> dict[str, Any]:
        """ValueError: this text cannot be sent. KeyError: no such chat. ``Refused``: not now."""
        text = _checked(text)
        if text.strip().rstrip(".!… ").casefold() in STOP_WORDS:
            self.stop()
            await self._stop_arm()
            return {"stopped": True, "chat": chat}
        if self.turn is not None or self._busy or self._closed:
            raise Refused("busy", BUSY)
        self._busy, self._stop_soon = True, False
        stops = self._stops()
        try:
            turn, there = await self._begin(text, chat)
            turn.stops, turn.stopping = stops, self._stop_soon
            await self._send(turn, there, agent_url)
        finally:
            self._busy = False
        return {"stopped": False, "chat": turn.chat, "turn": turn.id}

    async def _begin(self, text: str, chat: Any) -> tuple[Turn, Chat]:
        if (missing := setup.state()) != "ready":
            raise Refused(missing, WHY_NOT[missing])
        rules = {"system": instructions.text("act"), "tools": self._tools()}
        there = None
        if chat is not None:
            if not isinstance(chat, str):
                raise KeyError(chat)
            there = await asyncio.to_thread(self.chats.read, chat)
            if (there.system, there.tools) != (rules["system"], rules["tools"]):
                raise Refused("updated", WHY_NOT["updated"])
            if there.model not in spending.PRICES:
                raise Refused("updated", WHY_NOT["updated"])
            if there.context > LONGEST_CHAT:
                raise Refused("long", WHY_NOT["long"])
        used, limit = self.ledger.month(), self.settings.monthly_usd
        if used >= limit:
            raise Refused("month", f"You set ${limit:g} a month. About ${used:.2f} is used.")
        if there is None:
            model = self.settings.model
            made = await asyncio.to_thread(self.chats.create, model=model, **rules)
            there = await asyncio.to_thread(self.chats.read, made)
        turn = Turn(there.id, there.model, text)
        await asyncio.to_thread(self.chats.said, there.id, turn.id, text)
        return turn, there

    async def _send(self, turn: Turn, there: Chat, agent_url: str) -> None:
        self.turn, self.ended = turn, None
        self._changed()
        self._keep(self._watch(turn))
        try:
            process = await self._running(agent_url, turn.model)
        except OSError as exc:
            log.warning("the assistant did not start: %s", exc)
            return self._finish(turn, "failed", None, [])
        if self._stops() > turn.stops:
            turn.stopping = True
        if turn.stopping:
            return self._finish(turn, "cancelled", None, [])
        limits = {
            "steps": STEPS,
            "usd": TURN_USD,
            "left": self.settings.monthly_usd - self.ledger.month(),
        }
        process.send(
            type="turn",
            id=turn.id,
            system=there.system,
            tools=there.tools,
            messages=there.messages,
            text=turn.text,
            limits=limits,
            prices=vars(spending.price(turn.model)),
        )
        return None

    def stop(self) -> None:
        """Only this turn and what it moves. The arm has a Stop of its own."""
        turn, self._stop_soon = self.turn, True
        if turn is None or turn.stopping:
            return
        turn.stopping = True
        self._changed()
        if self._process is not None:
            self._process.send(type="cancel", id=turn.id)
        self._keep(self._insist(turn))

    async def change(self, values: dict[str, Any]) -> None:
        new = self.settings.changed(values)
        if new.pictures != self.settings.pictures:
            if self.turn is not None or self._busy:
                raise Refused("busy", BUSY)
            self._drop()  # the key says whether pictures may be seen
        text = json.dumps(vars(new), indent=1)
        self._file.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(oscompat.atomic_write_text, self._file, text)
        self.settings = new
        self._changed()

    async def delete(self, chat: str) -> bool:
        if self._busy or (self.turn is not None and self.turn.chat == chat):
            raise Refused("busy", BUSY)
        return await asyncio.to_thread(self.chats.delete, chat)

    def close(self) -> None:
        self._closed = True
        for task in self._tasks:
            task.cancel()
        if (turn := self.turn) is not None:
            self.turn = None
            self._write(turn, "cancelled", None, [])
        self.keys.close_panel()
        if self._process is not None:
            self._process.close()

    # ------------------------------------------------------------------ what the assistant does

    def enter(self, name: str, arguments: Any, seq: Any) -> dict[str, Any] | None:
        """A step begins. None: no turn goes on in which it could."""
        turn = self.turn
        if turn is None or turn.stopping:
            return None
        step = {
            "seq": seq if _is_count(seq) else math.inf,
            "kind": "step",
            "tool": name[:80],
            "asked": _short(arguments),
            "ok": None,  # it is still going on
            "came": "",
            "link": None,
            "t": time.time(),
            "s": None,
            "began": time.monotonic(),
        }
        self._put(turn, step)
        return step

    def leave(self, step: dict[str, Any], outcome: Outcome | None) -> None:
        reply = outcome.reply if outcome is not None else {"ok": False, "error": "It was ended."}
        step["ok"] = reply["ok"]
        step["came"] = _short(reply["result"]) if reply["ok"] else str(reply["error"])[:KEPT]
        step["link"] = reply.get("link")
        step["s"] = round(time.monotonic() - step["began"], 1)
        if self.turn is not None and self._ends_by_itself(step):
            self.turn.stops = self._stops()  # it stopped the arm, and may say so
        self._changed()

    def _ends_by_itself(self, step: dict[str, Any]) -> bool:
        tool = self.registry.tools.get(step["tool"])
        return tool is not None and tool.unlimited

    def _put(self, turn: Turn, item: dict[str, Any]) -> None:
        """Calls and text come on two ways: ``seq`` says what was first."""
        at = len(turn.items)
        while at and turn.items[at - 1]["seq"] > item["seq"]:
            at -= 1
        before = turn.items[at - 1] if at else None
        if item["kind"] == "text" and before is not None and before["kind"] == "text":
            before["text"] += item["text"]
        else:
            turn.items.insert(at, item)
        self._changed()

    def _heard(self, message: dict[str, Any]) -> None:
        """KeyError, TypeError or ValueError when it is not what was agreed: the process ends."""
        kind, turn = message["type"], self.turn
        if turn is None or message["id"] != turn.id:
            return
        if kind == "text":
            seq, delta = message["seq"], message["delta"]
            if not _is_count(seq) or not isinstance(delta, str):
                raise ValueError("a text")
            self._put(turn, {"seq": seq, "kind": "text", "text": delta})
        elif kind == "reserve":
            n, usd = message["n"], message["usd"]
            turn.reserved[n] = usd
            self._note(turn, n, usd)
        elif kind == "usage":
            usage = {name: message[name] for name in ("input", "cache_read", "cache_write")}
            usage["output"] = message["output"]
            if not all(_is_count(count) for count in usage.values()):
                raise ValueError("a usage")
            turn.reserved.pop(message["n"])
            self._note(turn, message["n"], spending.cost(turn.model, usage))
            turn.context = sum(usage.values()) or turn.context
        elif kind == "end":
            how, messages, error = message["how"], message["messages"], message.get("error")
            if how not in HOWS or not isinstance(messages, list):
                raise ValueError("an end")
            self._finish(turn, how, error if isinstance(error, str) else None, messages)
        else:
            raise ValueError(f"unknown: {str(kind)[:40]}")

    def _note(self, turn: Turn, n: int, usd: float) -> None:
        try:
            self.ledger.reserve(f"{turn.id}-{n}", usd)
        except OSError as exc:  # what is not counted must not go on
            log.warning("what the chat costs could not be noted: %s", exc)
            self.stop()
        self._changed()

    # ------------------------------------------------------------------ inside

    def _tools(self) -> list[dict[str, Any]]:
        wanted = ("name", "description", "input_schema")
        return [{name: tool[name] for name in wanted} for tool in self.registry.listed("act")]

    async def _running(self, agent_url: str, model: str) -> Process:
        key = setup.api_key()
        start = {"provider": "anthropic", "model": model, "key": key, "agent_url": agent_url}
        if (url := setup.provider_url()) is not None:
            start["base_url"] = url
        if self._process is not None and self._started_with == start:
            return self._process
        self._drop()
        secret = self.keys.open_panel(self.settings.pictures)
        command = setup.command()
        if command is None:
            raise OSError("it is not installed")
        process = Process(command, start | {"agent_key": secret}, self._heard, self._gone)
        self._process, self._started_with = process, start
        try:
            await process.open()
        except OSError:
            if self._process is process:
                self._drop()
            raise
        return process

    def _drop(self) -> None:
        """The process and its key are of no use any more."""
        process, self._process = self._process, None
        self.keys.close_panel()
        if process is not None:
            process.kill()

    def _gone(self, process: Process) -> None:
        if process is not self._process:
            return
        self._drop()
        if (turn := self.turn) is not None:
            self._finish(turn, "cancelled" if turn.stopping else "failed", None, [])

    async def _insist(self, turn: Turn) -> None:
        await asyncio.sleep(CANCEL_S)
        if self.turn is turn:
            self._drop()
            self._finish(turn, "cancelled", None, [])

    async def _watch(self, turn: Turn) -> None:
        """Whoever stops the arm does not want the assistant to go on."""
        while self.turn is turn:
            stopping = any(
                item["kind"] == "step" and item["ok"] is None and self._ends_by_itself(item)
                for item in turn.items
            )
            if not stopping and self._stops() > turn.stops:
                self.stop()
                return
            await asyncio.sleep(LOOK_S)

    def _finish(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> None:
        if self.turn is not turn or turn.over:
            return
        turn.over = True
        self._keep(self._end(turn, how, error, messages))

    async def _end(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> None:
        await asyncio.to_thread(self._write, turn, how, error, messages)
        if self.turn is turn:
            self.turn = None
            self.ended = {"chat": turn.chat, "turn": turn.id, "how": how, "error": error}
            self._changed()

    def _write(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> None:
        about = {"items": turn.shown(), "messages": messages, "context": turn.context}
        try:
            self.chats.ended(turn.chat, turn.id, how=how, error=error, **about)
        except (OSError, KeyError) as exc:
            log.warning("a turn of the chat could not be saved: %s", exc)

    def _keep(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= KEPT else text[: KEPT - 1] + "…"


def _checked(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("The message is empty.")
    if len(text) > LONGEST_TEXT:
        raise ValueError(f"The message is too long. It can have {LONGEST_TEXT:,} characters.")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The message has a character that is not whole.") from None
    if "\0" in text:
        raise ValueError("The message has a character that cannot be sent.")
    return text

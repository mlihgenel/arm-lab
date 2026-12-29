"""Where the chat of the panel happens: the turn that goes on, its steps, Stop and the money.

The assistant's process is not believed. What it did is noted here, where its calls arrive. Before
each request to the provider it has to ask, and gets its answer when the most that this can cost
is on the disk. The monthly limit is never passed. The one of a turn only ends it: the request
that goes beyond it is the last one."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from armlab import oscompat
from armlab.assistant import instructions, screen, setup, spending
from armlab.assistant.chats import Chat, Chats, How
from armlab.assistant.experiments import NONE, Experiments, NotNow
from armlab.assistant.keys import PANEL_NAME, KeyStore
from armlab.assistant.process import Process
from armlab.assistant.registry import FAILED, Card, Changed, Outcome, Registry, ToolError, Unsure
from armlab.jobs import mask_keys

log = logging.getLogger(__name__)

STOP_WORDS = frozenset({"stop", "dur", "durdur", "halt"})
LONGEST_TEXT = 20_000
LONGEST_CHAT = 150_000  # tokens
STEPS, TURN_USD = 12, 0.50
MONTHLY_USD, MOST_MONTHLY_USD = 10, 500
REQUESTS = 4 * STEPS  # of a turn, with those that the provider had to be asked again
MOST_TOKENS = 10_000_000  # of one kind in one request: more is no true answer
MOST_TEXT = 2_000_000  # characters that a turn can say
CLOSE_S = 3.0  # for the last turn to be saved
SAVE_S = 20.0  # for any other one: a disk that hangs must not keep the chat
KEPT = 2000  # characters of what a step asked for and of what came back, for the person
CANCEL_S = 5.0  # for the process to end a turn by itself
LOOK_S = 0.1  # how soon a Stop of the arm ends the turn
ANSWER_S = 300.0  # for a person to say whether the arm may move
HOWS = frozenset(How.__args__)


Source = tuple[str | None, str | None]  # the id of a dataset, and of the model before
Begin = Callable[[], Awaitable[tuple[str | None, str | None]]]  # its outcome and its id


class Refused(Exception):
    """The chat does not go on now. ``code`` tells the panel what to show."""

    def __init__(self, code: str, why: str) -> None:
        super().__init__(why)
        self.code = code


BUSY = "The assistant is still answering. Wait, or press Stop."
LATE = "The last answer is still being saved. Try again, or start a new chat."
STARTING = "Something of this chat is just beginning. Try again."
SAVING = "The settings are being saved. Try again."
WHY_NOT = {
    "not_installed": "The assistant is not installed on this computer.",
    "no_key": "No key for Anthropic was found on this computer.",
    "updated": "arm-lab was updated. This chat can be read; start a new one to go on.",
    "long": "This chat has become too long. Start a new one to go on.",
}


DECIDED = "This card was decided already."
PAYING = "Another training is being started. Look at Training, and then press again."
PAYING_TRIES = 10  # in a second
NO_CARD = "The card could not be shown. Nothing has begun."
UNSURE = "It may have begun all the same: look at Activity before you ask for it again."
CHANGED = "It did not start: what it is about was changed meanwhile."
NOT_NOW = "The person does not want the arm to move now. Do not ask again before they say so."
NO_ANSWER = "Nobody answered whether the arm may move. Say that it waits for the person."
OVER = "The person stopped this, or its turn is over."
WAKE = (
    "[arm-lab: something happened in experiment {}: {}.] Read it with experiment_read and go on: "
    "begin the next step, or end it."
)
HAPPENED = {
    "started": "a person started it",
    "went on": "a person lets it go on",
    "idle": "you neither began a step nor ended it",
    "ended": "its last test is over. Write what was learned with experiment_note and begin nothing",
}
NEWS = {
    "started": 'the person started "{}".',
    "declined": 'the person said "not now" to "{}".',
    "changed": '"{}" did not start, because what it is about was changed meanwhile.',
}


def _told(cards: list[dict[str, Any]], text: str, about: dict[str, Any] | None = None) -> str:
    """The message of the person for the model, with what they decided on cards before it."""
    lines = []
    if (context := screen.about_line(about)) is not None:
        lines.append(context)
    for card in cards:
        job = f" Its id: {card['job']}." if card["job"] else ""
        lines.append(f"[arm-lab: {NEWS[card['outcome']].format(card['title'])}{job}]")
    return "\n".join([*lines, text])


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


def read_settings(file: Path) -> Settings:
    try:
        return Settings().changed(json.loads(file.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        log.warning("the settings of the chat could not be read: %s", exc)
    return Settings()


@dataclass
class Turn:
    chat: str
    model: str
    text: str
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    began: float = field(default_factory=time.time)
    items: list[dict[str, Any]] = field(default_factory=list)  # each with ``seq``, in that order
    said: int = 0  # characters
    requests: int = 0
    spent: dict[int, float] = field(default_factory=dict)  # by request, at most or truly
    open: set[int] = field(default_factory=set)  # requests whose true cost is not known yet
    context: int = 0
    cards: dict[str, dict[str, Any]] = field(default_factory=dict)
    question: dict[str, Any] | None = None  # that waits for the person
    not_now: bool = False  # their answer
    stopping: bool = False
    over: bool = False  # its end is being written
    stops: int = 0  # of a person, when it began
    sent: str | None = None  # how the panel that sent it calls it
    about: dict[str, Any] | None = None  # verified screen context when it was sent
    experiment: str | None = None  # that woke the assistant; else a person wrote
    news: list[str] = field(default_factory=list)  # what it was told then

    def shown(self) -> list[dict[str, Any]]:
        hidden = ("seq", "began", "turn")
        return [{k: v for k, v in item.items() if k not in hidden} for item in self.items]


class Room:
    """The event loop owns this. Files are read and written in threads: E-STOP comes through the
    same loop, and must not wait for a disk."""

    def __init__(
        self,
        folder: Path,
        keys: KeyStore,
        registry: Registry,
        stops: Callable[[], int],
        stop_arm: Callable[[], Awaitable[None]],
        end_calls: Callable[[], None],
        resolve_about: Callable[[Any], dict[str, Any] | None] | None = None,
        lab: Experiments | None = None,
        estops: Callable[[], int] = lambda: 0,
    ) -> None:
        self.keys, self.registry = keys, registry
        self.chats, self.ledger = Chats(folder / "chats"), spending.Ledger(folder / "spent.jsonl")
        self._file = folder / "chat.json"
        self.settings = read_settings(self._file)
        self._stops, self._stop_arm, self._end_calls = stops, stop_arm, end_calls
        self._resolve_about, self._lab, self._estops = resolve_about, lab, estops
        self._idle_stops = 0  # Stop, while nothing was at work here
        self.turn: Turn | None = None
        self.ended: dict[str, Any] | None = None  # the turn before
        self.changes: dict[str, int] = {}  # by chat: a card was decided, or a turn saved late
        self._deciding: set[tuple[str, str]] = set()
        self._deleting: set[str] = set()
        self._late: set[str] = set()  # chats whose last turn is still being written
        self._busy = False  # from the message until its turn has begun or was refused
        self._saving = asyncio.Lock()  # the settings: nothing begins with those of before
        self._paying = asyncio.Lock()  # first come, first written
        self._ending: asyncio.Task[Any] | None = None
        self._stop_soon = False  # Stop was pressed in that time
        self._process: Process | None = None
        self._listeners: set[asyncio.Event] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    # ------------------------------------------------------------------ what the panel shows

    async def state(self) -> dict[str, Any]:
        there = await asyncio.to_thread(setup.state)
        turn = self.turn
        return {
            "setup": there,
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
                "cards": turn.cards,
                "question": turn.question,
                "sent": turn.sent,
                "about": turn.about,
                "experiment": turn.experiment,
            },
            "ended": self.ended,
            "changes": dict(self.changes),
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

    async def say(
        self, text: Any, chat: Any, agent_url: str, sent: Any = None, about: Any = None
    ) -> dict[str, Any]:
        """ValueError: this text cannot be sent. KeyError: no such chat. ``Refused``: not now."""
        text = mask_keys(_checked(text))  # a key that somebody pastes goes nowhere
        if sent is not None and not (isinstance(sent, str) and len(sent) <= 40):
            raise ValueError("This is no name for a message.")
        if text.strip().rstrip(".!… ").casefold() in STOP_WORDS:
            self.stop()
            await self._stop_arm()
            return {"stopped": True, "chat": chat}
        if self.turn is not None or self._busy or self._closed:
            raise Refused("busy", BUSY)
        if self._saving.locked():
            raise Refused("busy", SAVING)
        if isinstance(chat, str) and chat in self._late:
            raise Refused("busy", LATE)
        self._busy, self._stop_soon = True, False
        stops = self._stops()
        try:
            resolved_about = (
                await asyncio.to_thread(self._resolve_about, about)
                if self._resolve_about is not None
                else None
            )
            turn, there = await self._begin(text, chat, resolved_about)
            if self._closed:
                raise Refused("busy", BUSY)
            turn.stops, turn.stopping, turn.sent = stops, self._stop_soon, sent
            await self._send(turn, there, agent_url)
        finally:
            self._busy = False
        return {"stopped": False, "chat": turn.chat, "turn": turn.id}

    def halts(self) -> tuple[int, int]:
        """How often a person pressed E-STOP, and Stop while no turn went on. The Stop of the arm
        is not one of them: it also ends Teleop, and an experiment goes on beside that."""
        return self._estops(), self._idle_stops

    @property
    def free(self) -> bool:
        return self.turn is None and not (self._busy or self._closed or self._saving.locked())

    async def wake(self, name: str, agent_url: str) -> None:
        """Tell the assistant what happened in an experiment, in a new chat: its memory is the
        record. A person who writes comes first."""
        if self._lab is None or not self.free:
            return
        self._busy, self._stop_soon = True, False
        stops = self._stops()
        try:
            news = await asyncio.to_thread(self._lab.waking, name)
            if not news:
                return
            told = ", ".join(HAPPENED.get(event, event) for event in news)
            try:
                turn, there = await self._begin(WAKE.format(name, told), None)
            except Refused as exc:
                why = "limit" if exc.code == "month" else "provider"
                await asyncio.to_thread(self._lab.pause, name, why)
                return
            turn.experiment, turn.news = name, news
            turn.stops, turn.stopping = stops, self._stop_soon
            await self._send(turn, there, agent_url)
        finally:
            self._busy = False

    async def _begin(
        self, text: str, chat: Any, about: dict[str, Any] | None = None
    ) -> tuple[Turn, Chat]:
        if (missing := await asyncio.to_thread(setup.state)) != "ready":
            raise Refused(missing, WHY_NOT[missing])
        rules = {"system": instructions.text("act", panel=True), "tools": self._tools()}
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
        turn = Turn(there.id, there.model, text, about=about)
        told = [card["id"] for card in there.news]
        await asyncio.to_thread(self.chats.said, there.id, turn.id, text, told, about)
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
        except asyncio.CancelledError:
            self._drop()
            self._finish(turn, "cancelled", None, [])
            raise
        if self._stops() > turn.stops:
            turn.stopping = True
        if turn.stopping or self._closed:
            return self._finish(turn, "cancelled", None, [])
        process.send(
            type="turn",
            id=turn.id,
            system=there.system,
            tools=there.tools,
            messages=there.messages,
            text=_told(there.news, turn.text, turn.about),
            limits={"steps": STEPS},
            prices=vars(spending.price(turn.model)),
        )
        return None

    def stop(self) -> None:
        """Only this turn and what it moves. The arm has a Stop of its own."""
        turn, self._stop_soon = self.turn, True
        if turn is None and not self._busy:
            self._idle_stops += 1
        if turn is None or turn.stopping:
            return
        turn.stopping = True
        self._changed()
        self._end_calls()  # now, and not when the process has heard of it
        if self._process is not None:
            self._process.send(type="cancel", id=turn.id)
        self._keep(self._insist(turn))

    async def read(self, chat: str) -> dict[str, Any]:
        """For the panel. KeyError: it is not there."""
        there = await asyncio.to_thread(self.chats.read, chat)
        cards = {name: await self._as_now(chat, card) for name, card in there.cards.items()}
        turns = [{k: v for k, v in turn.items() if k != "told"} for turn in there.turns]
        for turn in turns:
            turn["over"] = turn["id"] in there.over
        about = {"id": there.id, "title": there.title, "model": there.model}
        return {**about, "turns": turns, "cards": cards}

    async def _as_now(self, chat: str, card: dict[str, Any]) -> dict[str, Any]:
        if card["outcome"] is None and (chat, card["id"]) in self._deciding:
            return {**card, "outcome": "starting", "changed": False}  # how it goes is told
        changed = card["outcome"] is None and await self._has_changed(card) is True
        return {**card, "changed": changed}

    async def _has_changed(self, card: dict[str, Any]) -> bool | str:
        """Or why nobody can tell now. What is good to know first is brought up to date."""
        try:
            now = await self.registry.card(card["tool"], card["arguments"])
        except Changed:
            return True
        except ToolError as exc:
            return str(exc)
        except Exception:  # a card must not keep the whole chat from being read
            log.exception("a card of %r could not be looked at", card["tool"])
            return FAILED
        if now is None or not now.same(card):
            return True
        card["warnings"] = [*now.warnings]
        return False

    async def decide(self, chat: str, card: str, outcome: Any) -> dict[str, Any]:
        """What a person presses on a card. A training costs money: it begins in ``train``."""
        if outcome not in ("started", "declined"):
            raise ValueError("A card is started or declined.")
        job = None
        async with self._one_press(chat, card) as found:
            if outcome == "started":
                if found["kind"] == "training":
                    raise ValueError("A training begins where its price is approved.")
                if await self._is_as_shown(found):
                    outcome, job = await self._begin_card(chat, found)
                else:
                    outcome = "changed"
            if found["outcome"] is None:
                await self._decided(chat, found, outcome)
            if outcome == "changed":
                raise Refused("changed", CHANGED)
        return {"card": found | {"outcome": outcome, "job": job}}

    async def train(self, chat: str, card: str, source: Source, begin: Begin) -> None:
        """Begin the training of a card, whose price a person has just approved. ``begin`` says
        what became of it: "started", with its id, None when surely nothing was paid, or
        "starting" when nobody can tell. Then it cannot be paid for again with this card."""
        async with self._alone_paying(), self._one_press(chat, card) as found:
            if found["kind"] != "training" or not _is_about(found["body"], *source):
                raise ValueError("This card is about something else.")
            if not await self._is_as_shown(found):
                await self._decided(chat, found, "changed")
                raise Refused("changed", CHANGED)
            experiment = found["body"].get("experiment")
            await self._paid(experiment, card)
            try:
                await self._press(chat, found)
            except (Refused, OSError, KeyError):
                await self._not_paid(experiment, card)
                raise
            self._tell(chat, card, "starting", None)
            outcome, job = await begin()
            if outcome != "starting":
                await self._became(chat, found, outcome, job)
            if outcome is None:
                await self._not_paid(experiment, card)

    @contextlib.asynccontextmanager
    async def _alone_paying(self) -> AsyncIterator[None]:
        """The watch of an experiment holds this for a moment, another payment for long."""
        if self._lab is None:
            yield
            return
        for _ in range(PAYING_TRIES):
            with self._lab.paying() as free:
                if free:
                    yield
                    return
            await asyncio.sleep(0.1)
        raise Refused("decided", PAYING)

    async def _paid(self, experiment: Any, card: str) -> None:
        """The training is a step that waits, and is within the plan now. Refused: it is not."""
        if experiment is None:
            return
        if self._lab is None:
            raise Refused("refused", NONE)
        try:
            await asyncio.to_thread(self._lab.pay, experiment, card)
        except NotNow as exc:
            raise Refused("refused", str(exc)) from None
        except (KeyError, ValueError):
            raise Refused("refused", NONE) from None

    async def _not_paid(self, experiment: Any, card: str) -> None:
        if experiment is None or self._lab is None:
            return
        try:
            await asyncio.to_thread(self._lab.unpaid, experiment, card)
        except (OSError, KeyError, ValueError) as exc:  # the watch reads the card
            log.warning("a step was not given back: %s", exc)

    @contextlib.asynccontextmanager
    async def _one_press(self, chat: str, card: str) -> AsyncIterator[dict[str, Any]]:
        """The card, while nothing else is decided about it."""
        if (chat, card) in self._deciding:  # another press is on its way
            raise Refused("decided", DECIDED)
        if chat in self._deleting:
            raise KeyError(chat)
        self._deciding.add((chat, card))
        found = None
        try:
            found = (await asyncio.to_thread(self.chats.read, chat)).cards[card]
            if found["outcome"] is not None:
                raise Refused("decided", DECIDED)
            yield found
        finally:
            self._deciding.discard((chat, card))
            if found is not None:  # who read it meanwhile saw it as pressed
                self._tell(chat, card, found["outcome"], found["job"])

    async def _is_as_shown(self, card: dict[str, Any]) -> bool:
        changed = await self._has_changed(card)
        if isinstance(changed, str):
            raise Refused("refused", changed)
        return not changed

    def _tell(self, chat: str, card: str, outcome: str | None, job: str | None) -> None:
        if self.turn is not None and card in self.turn.cards:
            self.turn.cards[card] |= {"outcome": outcome, "job": job}
        self._news(chat)

    def _news(self, chat: str) -> None:
        """What is on the disk of this chat is not what a panel has read. Counted, so that none
        is missed when two come at once or the same comes again."""
        self.changes[chat] = self.changes.get(chat, 0) + 1
        self._changed()

    async def _press(self, chat: str, card: dict[str, Any]) -> None:
        """First the press is on the disk, then it begins: whatever breaks in between, it never
        begins twice. OSError: nothing began."""
        await self._decided(chat, card, "starting")

    async def _decided(self, chat: str, card: dict[str, Any], outcome: str) -> None:
        if not await asyncio.to_thread(self.chats.decided, chat, card["id"], outcome):
            raise Refused("decided", DECIDED)  # by another agent, or it was taken back
        card["outcome"] = outcome

    async def _became(
        self, chat: str, card: dict[str, Any], outcome: str | None, job: str | None
    ) -> None:
        """``card`` says afterwards what is on the disk."""
        about = (chat, card["id"], outcome, job)
        try:
            if await asyncio.to_thread(self.chats.decided, *about, was="starting"):
                card |= {"outcome": outcome, "job": job}
        except OSError as exc:  # it stays as "starting", and cannot be pressed again
            log.warning("what became of a card could not be saved: %s", exc)

    async def _begin_card(self, chat: str, card: dict[str, Any]) -> tuple[str, str | None]:
        await self._press(chat, card)
        reply = (await self.registry.approved(card, PANEL_NAME)).reply
        if reply.get("code") == Unsure.code or reply.get("error") == FAILED:
            raise Refused(Unsure.code, f"{reply['error']} {UNSURE}")  # it stays as it is
        changed = reply.get("code") == Changed.code
        job = reply["result"].get("job") if reply["ok"] else None
        outcome = "started" if reply["ok"] else "changed" if changed else None
        await self._became(chat, card, outcome, job)
        if outcome is None:
            raise Refused("refused", reply["error"])
        return outcome, job

    def answer(self, answer: Any) -> None:
        """To the question whether the arm may move. Yes is the permission of the arm itself."""
        if answer != "not_now":
            raise ValueError("The only answer here is not_now.")
        if self.turn is None or self.turn.question is None:
            raise Refused("over", "Nothing is asked now.")
        self.turn.not_now = True

    async def change(self, values: dict[str, Any]) -> None:
        async with self._saving:
            new = self.settings.changed(values)
            other = new.pictures != self.settings.pictures
            if other and (self.turn is not None or self._busy):
                raise Refused("busy", BUSY)
            text = json.dumps(vars(new), indent=1)
            await asyncio.to_thread(self._save_settings, text)
            self.settings = new
            if other:
                self._drop()  # the key says whether pictures may be seen
        self._changed()

    def _save_settings(self, text: str) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        oscompat.atomic_write_text(self._file, text)

    async def delete(self, chat: str) -> bool:
        if self._busy or (self.turn is not None and self.turn.chat == chat):
            raise Refused("busy", BUSY)
        if any(chat == one for one, _ in self._deciding):
            raise Refused("busy", STARTING)
        self._busy = True  # no message may begin in it now
        self._deleting.add(chat)
        try:
            return await asyncio.to_thread(self.chats.delete, chat)
        finally:
            self._busy = False
            self._deleting.discard(chat)

    async def close(self) -> None:
        self._closed = True
        if self.turn is not None:
            self._finish(self.turn, "cancelled", None, [])  # or its end is being written already
        if self._ending is not None:
            await asyncio.wait({self._ending}, timeout=CLOSE_S)
        for task in self._tasks:
            task.cancel()
        self.keys.close_panel()
        process, self._process = self._process, None
        if process is not None:
            await asyncio.to_thread(process.close)

    # ------------------------------------------------------------------ what the assistant does

    def goes_on(self, turn: Turn) -> bool:
        return self.turn is turn and not turn.stopping and not turn.over and not self._stopped(turn)

    def enter(self, name: str, arguments: Any, seq: Any, of: Any) -> dict[str, Any] | None:
        """A step of the turn ``of`` begins. None: that turn does not go on."""
        turn = self.turn
        if turn is None or turn.id != of or not self.goes_on(turn):
            return None
        step = {
            "turn": turn,
            "seq": seq if _is_count(seq) else math.inf,
            "kind": "step",
            "tool": name[:80],
            "asked": _short(arguments),
            "ok": None,  # it is still going on
            "came": "",
            "why": "",
            "link": None,
            "t": time.time(),
            "s": None,
            "began": time.monotonic(),
        }
        self._put(turn, step)
        return step

    async def show(self, step: dict[str, Any], tool: str, arguments: Any, card: Card) -> str | None:
        """Put a card into the chat, or say why not."""
        turn = step["turn"]
        if not self.goes_on(turn):
            return NO_CARD
        made = {"id": secrets.token_hex(6), **asdict(card), "tool": tool, "arguments": arguments}
        try:
            await asyncio.to_thread(self.chats.asked, turn.chat, turn.id, made)
        except (OSError, KeyError) as exc:
            log.warning("a card of the chat could not be saved: %s", exc)
            return NO_CARD
        why = await self._noted(turn, made)
        if why is not None or not self.goes_on(turn):  # it was stopped meanwhile
            with contextlib.suppress(OSError, KeyError):  # then it stays, and begins nothing
                await asyncio.to_thread(self.chats.taken_back, turn.chat, made["id"])
            return why or NO_CARD
        turn.cards[made["id"]] = made | {"outcome": None, "job": None, "turn": turn.id}
        step["card"] = made["id"]
        return None

    async def _noted(self, turn: Turn, card: dict[str, Any]) -> str | None:
        """A card of an experiment is one of its steps. Why it cannot be one now."""
        name = card["body"].get("experiment")
        if name is None or self._lab is None:
            return None

        def note(lab: Experiments) -> None:
            about = {"dataset": card["body"].get("dataset"), "why": card["body"].get("reason")}
            place = {"card": card["id"], "chat": turn.chat}
            lab.begin(name, card["kind"], now=lab.get(name).scene, **about, **place)

        try:
            await asyncio.to_thread(note, self._lab)
        except NotNow as exc:
            return str(exc)
        except (KeyError, ValueError, OSError) as exc:
            log.warning("a card did not become a step of its experiment: %s", exc)
            return NO_CARD
        return None

    async def may_move(self, turn: Turn, tool: str, waits: Callable[[], bool]) -> None:
        """Ask the person, and go on when it ``waits`` no more. ToolError: it must not move."""
        until = time.monotonic() + ANSWER_S
        if not waits():
            return
        turn.question, turn.not_now = {"kind": "move", "tool": tool}, False
        self._changed()
        try:
            while waits():
                if not self.goes_on(turn):
                    raise ToolError(OVER)
                if turn.not_now:
                    raise ToolError(NOT_NOW)
                if time.monotonic() > until:
                    raise ToolError(NO_ANSWER)
                await asyncio.sleep(LOOK_S)
        finally:
            turn.question = None
            self._changed()

    def leave(self, step: dict[str, Any], outcome: Outcome | None) -> None:
        reply = outcome.reply if outcome is not None else {"ok": False, "error": "It was ended."}
        step["ok"] = reply["ok"]
        step["came"] = _short(reply["result"]) if reply["ok"] else str(reply["error"])[:KEPT]
        step["link"] = reply.get("link")
        step["s"] = round(time.monotonic() - step["began"], 1)
        how = reply["result"].get("ended", "done") if reply["ok"] else "done"
        if how != "done":  # a movement that did not come to its end
            step["ok"], step["came"] = False, str(reply["result"].get("why") or how)[:KEPT]
        if not step["ok"]:
            step["why"] = _for_a_person(step["came"], self.registry.tools)
        self._changed()
        if how == "estop" or self._stopped(step["turn"]):  # before the model hears of it
            self._stop_turn(step["turn"])

    def _stopped(self, turn: Turn) -> bool:
        """Whether a person stopped the arm since it began."""
        return self._stops() > turn.stops

    def _stop_turn(self, turn: Turn) -> None:
        if self.turn is turn:
            self.stop()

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
        if turn is None or message["id"] != turn.id or turn.over:
            return
        if kind == "text":
            seq, delta = message["seq"], message["delta"]
            if not _is_count(seq) or not isinstance(delta, str):
                raise ValueError("a text")
            turn.said += len(delta)
            if turn.said > MOST_TEXT:
                raise ValueError("a text without an end")
            self._put(turn, {"seq": seq, "kind": "text", "text": delta})
        elif kind == "reserve":
            n, usd = message["n"], message["usd"]
            if n != turn.requests + 1 or n > REQUESTS or not spending.is_sum(usd):
                raise ValueError("a request for money")
            turn.requests = n
            turn.open.add(n)
            self._keep(self._allow(turn, n, usd))
        elif kind == "usage":
            usage = {name: message[name] for name in ("input", "cache_read", "cache_write")}
            usage["output"] = message["output"]
            if not all(_is_count(count) and count <= MOST_TOKENS for count in usage.values()):
                raise ValueError("a usage")
            turn.open.remove(message["n"])
            self._keep(self._settle(turn, message["n"], spending.cost(turn.model, usage)))
            turn.context = sum(usage.values()) or turn.context
        elif kind == "end":
            how, messages, error = message["how"], message["messages"], message.get("error")
            if how not in HOWS or not isinstance(messages, list):
                raise ValueError("an end")
            if not all(isinstance(one, dict) for one in messages):
                raise ValueError("an end")
            if isinstance(error, str) and self._process is not None:
                error = self._process.hide(error)[:KEPT]
            if turn.stopping and how == "done":  # its last sentence was on the way
                how = "cancelled"
            self._finish(turn, how, error if isinstance(error, str) else None, messages)
        else:
            raise ValueError(f"unknown: {str(kind)[:40]}")

    async def _allow(self, turn: Turn, n: int, usd: float) -> None:
        """Answer whether a request may go, when its cost is on the disk. What a person did
        meanwhile counts: Stop, or a lower limit."""
        why, put_aside = "turn" if sum(turn.spent.values()) >= TURN_USD else None, False
        async with self._paying:
            if why is None:
                try:
                    limit = self.settings.monthly_usd
                    name = f"{turn.id}-{n}"
                    if not await asyncio.to_thread(self.ledger.allow, name, usd, limit):
                        why = "month"
                    elif not self.goes_on(turn):
                        why = "stopped"
                    elif not await asyncio.to_thread(self._experiment_pays, turn, name, usd):
                        why = "experiment"
                    else:
                        put_aside = True
                        if self.ledger.month() > self.settings.monthly_usd:
                            why = "month"
                        elif not self.goes_on(turn) or self._process is None:
                            why = "stopped"
                        else:
                            turn.spent[n] = usd
                    if why is not None:  # it surely does not go
                        await asyncio.to_thread(self.ledger.take_back, name)
                        if put_aside:
                            await asyncio.to_thread(self._experiment_paid, turn, name, 0)
                except OSError as exc:  # what is not counted must not go
                    log.warning("what the chat costs could not be noted: %s", exc)
                    why = "disk"
        if why is not None:
            turn.open.discard(n)
        if self.goes_on(turn) and self._process is not None:
            self._process.send(type="allow", id=turn.id, n=n, ok=why is None, why=why)
        self._changed()

    def _experiment_pays(self, turn: Turn, request: str, usd: float) -> bool:
        if turn.experiment is None or self._lab is None:
            return True
        try:
            return self._lab.allow(turn.experiment, request, usd)
        except (NotNow, KeyError, ValueError):  # a person ended it meanwhile
            return False

    def _experiment_paid(self, turn: Turn, request: str, usd: float) -> None:
        if turn.experiment is not None and self._lab is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._lab.settle(turn.experiment, request, usd)

    async def _settle(self, turn: Turn, n: int, usd: float) -> None:
        async with self._paying:
            if n not in turn.spent:
                return  # it was not allowed, and did not go
            turn.spent[n] = usd
            try:
                await asyncio.to_thread(self.ledger.settle, f"{turn.id}-{n}", usd)
                await asyncio.to_thread(self._experiment_paid, turn, f"{turn.id}-{n}", usd)
            except OSError as exc:  # then the larger one stays
                log.warning("what the chat did cost could not be noted: %s", exc)
        self._changed()

    # ------------------------------------------------------------------ inside

    def _tools(self) -> list[dict[str, Any]]:
        wanted = ("name", "description", "input_schema")
        return [
            {name: tool[name] for name in wanted}
            for tool in self.registry.listed("act", panel=True)
        ]

    async def _running(self, agent_url: str, model: str) -> Process:
        key = await asyncio.to_thread(setup.api_key)
        start = {"provider": "anthropic", "model": model, "key": key, "agent_url": agent_url}
        if (url := setup.provider_url()) is not None:
            start["base_url"] = url
        about = (start, self.settings.pictures)
        if self._process is not None and self._started_with == about:
            return self._process
        self._drop()
        command = await asyncio.to_thread(setup.command)
        if command is None or key is None:
            raise OSError("it is not installed, or its key is gone")
        if self._closed:
            raise OSError("the agent ends")
        secret = self.keys.open_panel(self.settings.pictures)
        process = Process(command, start | {"agent_key": secret}, self._heard, self._gone)
        self._process, self._started_with = process, about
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
        self._end_calls()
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
            if self._stopped(turn):
                self.stop()
                return
            await asyncio.sleep(LOOK_S)

    def _finish(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> None:
        if self.turn is not turn or turn.over:
            return
        turn.over = True
        self._end_calls()
        self._ending = self._keep(self._end(turn, how, error, messages))

    async def _end(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> None:
        saving, true_end = self._keep(self._saved(turn, how, error, messages)), (how, error)
        try:
            if not await asyncio.wait_for(asyncio.shield(saving), SAVE_S):
                how, error = "failed", "unsaved"
        except TimeoutError:
            log.warning("a turn of the chat could not be saved: the disk does not answer")
            how, error = "failed", "unsaved"
            self._late.add(turn.chat)  # what comes next must not come before it
            saving.add_done_callback(lambda done: self._saved_late(turn, done, *true_end))
        finally:
            await self._woke(turn, true_end[0])
            self.turn = None
            self.ended = {"chat": turn.chat, "turn": turn.id, "how": how, "error": error}
            self._changed()

    async def _woke(self, turn: Turn, how: How) -> None:
        """An agent that closes says nothing: the same is told again after its next start."""
        if turn.experiment is None or self._lab is None or self._closed:
            return
        try:
            await asyncio.to_thread(self._lab.woke, turn.experiment, turn.news, how)
        except (OSError, KeyError, ValueError) as exc:  # then the same is told again later
            log.warning("the end of a wake was not noted: %s", exc)

    def _saved_late(self, turn: Turn, done: asyncio.Task[bool], how: How, error: Any) -> None:
        self._late.discard(turn.chat)
        if done.cancelled() or done.exception() or not done.result():
            return
        if self.ended is not None and self.ended["turn"] == turn.id:
            self.ended |= {"how": how, "error": error}
        self._news(turn.chat)

    async def _saved(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> bool:
        async with self._paying:  # what it did cost was noted before
            pass
        return await asyncio.to_thread(self._write, turn, how, error, messages)

    def _write(self, turn: Turn, how: How, error: str | None, messages: list[Any]) -> bool:
        about = {"items": turn.shown(), "messages": messages, "context": turn.context}
        try:
            self.chats.ended(turn.chat, turn.id, how=how, error=error, **about)
        except Exception as exc:  # also when it is something that cannot be written at all
            log.warning("a turn of the chat could not be saved: %s", type(exc).__name__)
            return False
        return True

    def _keep(self, work: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _is_about(body: dict[str, Any], dataset_id: str | None, parent: str | None) -> bool:
    """Whether a training from this is the one on the card. For one that goes on from a model with
    other data, which data it is can still be chosen in the form, like the number of steps."""
    if parent != body["continue_from"]:
        return False
    if parent is not None:
        return (dataset_id is None) == (body["dataset"] is None)
    return dataset_id is not None and dataset_id == body["dataset_id"]


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= KEPT else text[: KEPT - 1] + "…"


def _for_a_person(error: str, tools: Iterable[str]) -> str:
    """An error without the sentences that tell the model what to do now."""
    if '": ' in error:  # which argument was wrong
        return ""
    words = re.split(r"(?<=[.!?])\s+", error)
    ours = re.compile(rf"\b(?:{'|'.join(map(re.escape, tools))})\b|^(?:Ask|Tell|Look|See|Say)\b")
    return " ".join(one for one in words if not ours.search(one))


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

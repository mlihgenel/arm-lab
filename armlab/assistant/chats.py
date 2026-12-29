"""The chats of the panel, one file each, one JSON object on each line. Lines are only added.

What the model gets back is ``messages``, exactly as the assistant's process gave them: the
provider binds the model's thinking to everything that came before it, so a changed letter would
end the chat. ``turns`` is the same for a person."""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from armlab.assistant.spending import append_line
from armlab.jobs import _file_lock

log = logging.getLogger(__name__)

VERSION = 1
TITLE = 60
How = Literal["done", "cancelled", "limit", "refused", "key", "provider", "history", "failed"]
# Of a card. "starting": a person pressed it, and whether it began was not noted yet, or never when
# the agent ended just then.
Outcome = Literal["started", "declined", "changed", "starting"]


@dataclass
class Chat:
    id: str
    model: str
    system: str
    tools: list[dict[str, Any]]
    created_at: float
    messages: list[dict[str, Any]] = field(default_factory=list)
    turns: list[dict[str, Any]] = field(default_factory=list)
    cards: dict[str, dict[str, Any]] = field(default_factory=dict)
    told: set[str] = field(default_factory=set)  # cards whose outcome stands in ``messages``
    over: set[str] = field(default_factory=set)  # turns whose end was read
    context: int = 0  # tokens that the next request brings along at least

    @property
    def news(self) -> list[dict[str, Any]]:
        """Decided cards of which the model has not heard yet."""
        cards = self.cards.values()
        known = (card for card in cards if card["outcome"] not in (None, "starting"))
        return [card for card in known if card["id"] not in self.told]

    @property
    def title(self) -> str:
        text = " ".join(self.turns[0]["text"].split()) if self.turns else ""
        return text if len(text) <= TITLE else text[: TITLE - 1].rstrip() + "…"


class Chats:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()

    def create(self, *, model: str, system: str, tools: list[dict[str, Any]]) -> str:
        made = secrets.token_hex(6)
        head = {"kind": "chat", "v": VERSION, "t": time.time(), "model": model}
        with self._lock:
            append_line(self._file(made), {**head, "system": system, "tools": tools})
        return made

    def said(
        self,
        chat: str,
        turn: str,
        text: str,
        told: Iterable[str] = (),
        about: dict[str, Any] | None = None,
    ) -> None:
        """``told``: the cards whose outcome goes along with it."""
        row: dict[str, Any] = {"kind": "said", "turn": turn, "text": text, "told": list(told)}
        if about is not None:
            row["about"] = about
        self._add(chat, row)

    def asked(self, chat: str, turn: str, card: dict[str, Any]) -> None:
        """At once, and not with the end of the turn: a person can decide before that."""
        self._add(chat, {"kind": "card", "turn": turn, "card": card})

    def taken_back(self, chat: str, card: str) -> None:
        """Its turn was stopped while it was written."""
        self._add(chat, {"kind": "taken_back", "card": card})

    def ended(
        self,
        chat: str,
        turn: str,
        *,
        how: How,
        items: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        context: int,
        error: str | None = None,
    ) -> None:
        about = {"how": how, "error": error, "items": items}
        about |= {"messages": messages, "context": context}
        self._add(chat, {"kind": "ended", "turn": turn, **about})

    def decided(
        self,
        chat: str,
        card: str,
        outcome: Outcome | None,
        job: str | None = None,
        was: Outcome | None = None,
    ) -> bool:
        """False: there is no such card, or its outcome is not what it ``was`` any more."""
        # Also between two agents that share these files: only one of them can press it.
        with self._lock, _file_lock(self.folder / "cards.lock"):
            found = self._read(chat).cards.get(card)
            if found is None or found["outcome"] != was:
                return False
            row = {"kind": "decided", "card": card, "outcome": outcome, "job": job}
            append_line(self._file(chat), {**row, "t": time.time()})
        return True

    def read(self, chat: str) -> Chat:
        with self._lock:
            return self._read(chat)

    def list(self) -> list[dict[str, Any]]:
        """The one that was used last comes first."""
        rows = []
        for file in self.folder.glob("*.jsonl"):
            try:
                chat, used = self.read(file.stem), file.stat().st_mtime_ns
            except (KeyError, OSError):
                continue
            rows.append((used, {"id": chat.id, "title": chat.title, "at": used / 1e9}))
        return [row for _, row in sorted(rows, key=lambda one: one[0], reverse=True)]

    def delete(self, chat: str) -> bool:
        with self._lock:
            try:
                self._file(chat).unlink()
            except (KeyError, FileNotFoundError):
                return False
        return True

    # ------------------------------------------------------------------ inside

    def _file(self, chat: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", chat):
            raise KeyError(chat)
        return self.folder / f"{chat}.jsonl"

    def _add(self, chat: str, row: dict[str, Any]) -> None:
        with self._lock:
            file = self._file(chat)
            if not file.exists():  # deleted meanwhile: it must not come back
                raise KeyError(chat)
            append_line(file, {**row, "t": time.time()})

    def _read(self, name: str) -> Chat:
        try:
            lines = self._file(name).read_bytes().decode("utf-8", "replace").split("\n")
        except FileNotFoundError:
            raise KeyError(name) from None
        chat: Chat | None = None
        for line in filter(None, lines):
            try:
                row = json.loads(line)
                if row["kind"] == "chat":
                    chat = Chat(name, row["model"], row["system"], row["tools"], row["t"])
                elif chat is not None:
                    _take(chat, row)
            except (ValueError, TypeError, KeyError, RecursionError):
                log.warning("a line of the chat %s is damaged and was skipped", name)
        if chat is None:
            raise KeyError(name)
        return chat


def _take(chat: Chat, row: dict[str, Any]) -> None:
    """All of a line or, with KeyError, TypeError or ValueError, nothing of it."""
    kind = row["kind"]
    if kind == "said":
        turn: dict[str, Any] = {"id": row["turn"], "text": _is(str, row["text"]), "t": row["t"]}
        turn["told"] = _is(list, row["told"])
        if isinstance(row.get("about"), dict):
            turn["about"] = row["about"]
        # Until its end is read:
        chat.turns.append({**turn, "how": "failed", "error": None, "items": []})
    elif kind == "ended":
        found = [turn for turn in chat.turns if turn["id"] == row["turn"]]
        if not found or row["turn"] in chat.over:
            raise ValueError("an end that belongs to nothing")
        end = {"how": row["how"], "error": row["error"], "items": _is(list, row["items"])}
        messages, context = _is(list, row["messages"]), _is(int, row["context"])
        for message in messages:
            _is(dict, message)
        chat.over.add(row["turn"])
        found[-1].update(end)
        chat.messages.extend(messages)
        chat.context = context or chat.context
        if messages:
            chat.told.update(found[-1]["told"])
    elif kind == "card":
        card = row["card"]
        chat.cards[card["id"]] = card | {"outcome": None, "job": None, "turn": row["turn"]}
    elif kind == "taken_back":
        del chat.cards[row["card"]]
    elif kind == "decided":
        about = {"outcome": row["outcome"], "job": row["job"], "decided_at": row["t"]}
        chat.cards[row["card"]].update(about)


def _is(kind: type, value: Any) -> Any:
    if not isinstance(value, kind):
        raise TypeError(f"not a {kind.__name__}")
    return value

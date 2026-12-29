"""The chats of the panel: only added to, so that the provider takes the old thinking back."""

import json
import os
import time

import pytest

from armlab.assistant.chats import Chats

TOOLS = [{"name": "arm_status", "description": "…", "input_schema": {"b": 1, "a": 2}}]
MESSAGES = [
    {"role": "user", "content": [{"text": "Küpü tepsiye koy ğüşıöç"}]},
    {"role": "assistant", "content": [{"reasoningContent": {"signature": "s=="}}]},
]


@pytest.fixture
def chats(tmp_path):
    return Chats(tmp_path / "chats")


def new(chats, **more):
    return chats.create(**{"model": "claude-opus-5-6", "system": "S", "tools": TOOLS, **more})


def test_a_chat_is_read_back_as_it_was_written(chats, tmp_path):
    made = new(chats)
    chats.said(made, "t1", "Küpü tepsiye koy")
    chats.ended(made, "t1", how="done", items=[{"text": "Tamam"}], messages=MESSAGES, context=900)
    chat = Chats(tmp_path / "chats").read(made)
    assert (chat.id, chat.model, chat.system, chat.tools) == (made, "claude-opus-5-6", "S", TOOLS)
    assert json.dumps(chat.messages) == json.dumps(MESSAGES)  # also the order inside
    assert json.dumps(chat.tools) == json.dumps(TOOLS)
    assert chat.title == "Küpü tepsiye koy" and chat.context == 900
    [turn] = chat.turns
    assert (turn["id"], turn["text"], turn["how"]) == ("t1", "Küpü tepsiye koy", "done")
    assert turn["items"] == [{"text": "Tamam"}]


def test_messages_of_later_turns_come_after_the_earlier_ones(chats):
    made = new(chats)
    for name in ("t1", "t2"):
        chats.said(made, name, name)
        row = [{"role": "user", "content": [{"text": name}]}]
        chats.ended(made, name, how="done", items=[], messages=row, context=1)
    assert [m["content"][0]["text"] for m in chats.read(made).messages] == ["t1", "t2"]


def test_a_turn_that_never_ended_is_shown_as_broken_off(chats):
    made = new(chats)
    chats.said(made, "t1", "hello")
    chat = chats.read(made)
    assert chat.turns[0]["how"] == "failed" and chat.messages == []


def test_half_a_line_at_the_end_does_not_spoil_what_comes_next(chats, tmp_path):
    made = new(chats)
    chats.said(made, "t1", "one")
    chats.ended(made, "t1", how="done", items=[], messages=MESSAGES, context=1)
    file = tmp_path / "chats" / f"{made}.jsonl"
    with file.open("a", encoding="utf-8") as stream:
        stream.write('{"kind": "said", "turn": "t2", "te')
    chats.said(made, "t3", "three")
    chat = chats.read(made)
    assert [turn["text"] for turn in chat.turns] == ["one", "three"]
    assert chat.messages == MESSAGES


def test_a_card_is_open_until_a_person_decides_once(chats):
    made = new(chats)
    chats.said(made, "t1", "x")
    card = {"id": "c1", "kind": "exam", "title": "Test it", "body": {"places": 20}}
    chats.asked(made, "t1", card)
    assert chats.read(made).cards["c1"]["outcome"] is None
    assert chats.decided(made, "c1", "started", "job1")
    assert not chats.decided(made, "c1", "declined", None)
    assert not chats.decided(made, "c9", "started", None)
    found = chats.read(made).cards["c1"]
    assert (found["outcome"], found["job"], found["body"]) == ("started", "job1", {"places": 20})


def test_a_decision_is_news_until_a_turn_has_passed_it_on(chats):
    made = new(chats)
    for card in ("c1", "c2"):
        chats.asked(made, "t1", {"id": card, "kind": "exam", "title": card, "body": {}})
    assert chats.read(made).news == []
    chats.decided(made, "c1", "declined", None)
    assert [card["id"] for card in chats.read(made).news] == ["c1"]
    about = {"items": [], "context": 1}
    chats.said(made, "t2", "x", told=["c1"])
    chats.decided(made, "c2", "started", "job1")  # while it goes on
    chats.ended(made, "t2", how="failed", messages=[], **about)
    assert [card["id"] for card in chats.read(made).news] == ["c1", "c2"]
    chats.said(made, "t3", "x", told=["c1", "c2"])
    chats.ended(made, "t3", how="done", messages=MESSAGES, **about)
    assert chats.read(made).news == []


def test_the_list_has_the_newest_first_and_leaves_out_what_is_no_chat(chats, tmp_path):
    first, second = new(chats), new(chats)
    chats.said(first, "t1", "first")
    chats.said(second, "t1", "second")
    for age, chat in ((20, first), (10, second)):  # files written at once can have the same time
        then = time.time() - age
        os.utime(tmp_path / "chats" / f"{chat}.jsonl", (then, then))
    assert [row["id"] for row in chats.list()] == [second, first]
    chats.said(first, "t2", "again")
    (tmp_path / "chats" / "abcdefabcdef.jsonl").write_text("not a chat\n")
    (tmp_path / "chats" / "notes.txt").write_text("x")
    assert [(row["id"], row["title"]) for row in chats.list()] == [
        (first, "first"),
        (second, "second"),
    ]


@pytest.mark.parametrize("name", ["", "../../etc/passwd", "ABCDEFABCDEF", "0" * 13, "a/b"])
def test_only_the_id_of_a_chat_opens_a_file(chats, name):
    with pytest.raises(KeyError):
        chats.read(name)
    assert not chats.delete(name)
    with pytest.raises(KeyError):
        chats.said(name, "t1", "x")


def test_a_deleted_chat_is_gone(chats):
    made = new(chats)
    assert chats.delete(made) and not chats.delete(made)
    assert chats.list() == []
    with pytest.raises(KeyError):
        chats.said(made, "t1", "it must not come back")


def test_a_long_first_message_makes_a_short_title(chats):
    made = new(chats)
    chats.said(made, "t1", "word " * 100 + "\n\nmore")
    title = chats.read(made).title
    assert len(title) <= 60 and title.endswith("…") and "\n" not in title


def test_a_turn_ends_once(chats):
    """The agent ends while the end is written: both write one."""
    made = new(chats)
    chats.said(made, "t1", "x")
    for how in ("done", "cancelled"):
        chats.ended(made, "t1", how=how, items=[], messages=MESSAGES, context=1)
    found = chats.read(made)
    assert found.messages == MESSAGES and found.turns[0]["how"] == "done"


@pytest.mark.parametrize(
    "row",
    [
        {"kind": "ended", "turn": "nobody", "how": "done", "error": None, "items": []},
        {"kind": "ended", "turn": "t1", "how": "done", "error": None, "items": [], "messages": "x"},
        {"kind": "said", "turn": "t2", "text": 5, "told": []},
        {"kind": "card", "turn": "t1", "card": {}},
        {"kind": "decided", "card": "c9", "outcome": "started", "job": None},
        {"kind": "said"},
        "x",
    ],
)
def test_a_line_that_is_json_but_wrong_does_not_close_the_chat(chats, row):
    made = new(chats)
    chats.said(made, "t1", "x")
    with chats._file(made).open("a", encoding="utf-8") as file:
        file.write(
            json.dumps({"t": 1.0, "messages": MESSAGES, "context": 1, **row} if row != "x" else row)
            + "\n"
        )
    chats.ended(made, "t1", how="done", items=[], messages=MESSAGES, context=1)
    found = chats.read(made)
    assert found.messages == MESSAGES and [turn["how"] for turn in found.turns] == ["done"]
    assert [entry["title"] for entry in chats.list()] == ["x"]

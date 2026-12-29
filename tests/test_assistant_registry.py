"""The layer between an AI app and the tools: what is refused, and in which words."""

import asyncio
import json
import threading
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

from armlab.assistant.calls import CallLog, Limits
from armlab.assistant.keys import Key
from armlab.assistant.registry import Answer, NoArgs, Registry, Tool, ToolError


class Wanted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(10, ge=1, le=100)


def tool(name="look_around", run=lambda args: Answer({"seen": 1}), **more):
    return Tool(
        **{"name": name, "description": "Looks.", "args": NoArgs, "access": "look"} | more, run=run
    )


def call(registry, name="look_around", arguments=None, access="act"):
    return asyncio.run(
        registry.call(
            name, {} if arguments is None else arguments, Key("k1", "Claude", access, 1.0)
        )
    ).reply


def test_an_answer_carries_the_result_the_link_and_the_picture():
    answer = Answer({"seen": 1}, link="/#/scenes", image=("image/jpeg", "AAAA"))
    assert call(Registry([tool(run=lambda args: answer)])) == {
        "ok": True,
        "result": {"seen": 1},
        "link": "/#/scenes",
        "image": {"mime": "image/jpeg", "data": "AAAA"},
        "images": [],
    }


def test_a_key_that_may_look_is_shown_and_given_only_those_tools():
    registry = Registry([tool(), tool("change_it", access="act", read_only=False)])
    assert [row["name"] for row in registry.listed("look")] == ["look_around"]
    assert [row["name"] for row in registry.listed("act")] == ["look_around", "change_it"]
    assert registry.listed("look")[0] == {
        "name": "look_around",
        "description": "Looks.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "access": "look",
        "read_only": True,
        "destructive": False,
        "idempotent": True,
        "open_world": False,
    }
    assert call(registry, "change_it", access="look") == {
        "ok": False,
        "error": "This key may only look. A person can make one that may act, under Settings.",
    }


def test_an_unknown_tool():
    assert call(Registry([]), "x")["error"] == (
        'There is no tool "x". Ask for the list of tools again.'
    )


@pytest.mark.parametrize(
    "arguments, said",
    [({"limit": 500}, "limit"), ({"other": 1}, "other"), ([], "object"), ("x", "object")],
)
def test_wrong_arguments_name_the_field_and_the_tool_does_not_run(arguments, said):
    ran = []
    reply = call(Registry([tool(args=Wanted, run=ran.append)]), arguments=arguments)
    assert reply["ok"] is False and said in reply["error"] and not ran


def test_a_refusal_of_the_tool_is_passed_on():
    def run(args):
        raise ToolError("The arm is not connected. A person has to press Connect in the panel.")

    assert call(Registry([tool(run=run)])) == {
        "ok": False,
        "error": "The arm is not connected. A person has to press Connect in the panel.",
    }


def test_an_unexpected_error_shows_nothing_of_itself(caplog):
    def run(args):
        raise RuntimeError("secret detail")

    reply = call(Registry([tool(run=run)]))
    assert reply["error"] == "Something went wrong in arm-lab. The agent log has the details."
    assert "secret detail" in caplog.text


def test_paths_and_tokens_are_hidden_everywhere():
    home = str(Path.home())

    def run(args):
        return Answer({f"{home}/k": [{"at": f"{home}/data", "why": "hf_" + "a" * 34}], "n": 1.5})

    def refuse(args):
        raise ToolError(f"No room in {home}/data.")

    text = str(call(Registry([tool(run=run)]))) + str(call(Registry([tool(run=refuse)])))
    assert home not in text and "aaaa" not in text and "1.5" in text


def test_a_tool_that_waits_leaves_the_event_loop_free():
    release = threading.Event()

    async def both():
        registry = Registry([tool(run=lambda args: Answer({"in_time": release.wait(5)}))])
        waiting = asyncio.create_task(
            registry.call("look_around", {}, Key("k1", "Claude", "look", 1.0))
        )
        await asyncio.sleep(0.05)
        release.set()
        return (await waiting).reply

    assert asyncio.run(both())["result"] == {"in_time": True}


# ---------------------------------------------------------------- limits and the list of calls


def test_four_calls_at_once_and_sixty_a_minute():
    clock = [100.0]
    limits = Limits(clock=lambda: clock[0])
    assert [limits.enter("a") for _ in range(4)] == [None] * 4
    assert "still running" in limits.enter("a")
    assert limits.enter("b") is None  # another key has its own
    for _ in range(4):
        limits.leave("a")
    for _ in range(56):
        assert limits.enter("a") is None
        limits.leave("a")
    clock[0] += 40
    assert limits.enter("a") == "Too many calls. Wait 20 seconds."
    clock[0] += 20.1
    assert limits.enter("a") is None


def test_calls_are_kept_newest_first_and_the_file_does_not_grow(tmp_path):
    file = tmp_path / "calls.jsonl"
    key = Key("k1", "Claude", "look", 1.0)
    log = CallLog(file, keep=5, largest=2000)
    for n in range(100):
        log.add(key, f"tool{n}", n % 2 == 0, "x" * 500)
    assert file.stat().st_size < 4000
    again = CallLog(file, keep=5, largest=2000)
    assert [row["tool"] for row in again.recent()] == [f"tool{n}" for n in (99, 98, 97, 96, 95)]
    row = again.recent()[0]
    assert row.keys() == {"t", "key", "tool", "ok", "note"}
    assert row["key"] == "Claude" and row["ok"] is False and len(row["note"]) == 200
    assert again.last_used("k1") == row["t"] and again.last_used("other") is None


def test_the_last_use_of_a_key_is_known_after_many_calls_of_another(tmp_path):
    file = tmp_path / "calls.jsonl"
    quiet, busy = Key("k1", "Claude", "look", 1.0), Key("k2", "Codex", "look", 1.0)
    log = CallLog(file, keep=5, largest=2000)
    log.add(quiet, "arm_status", True, "")
    used = log.last_used("k1")
    for _ in range(100):
        log.add(busy, "arm_status", True, "x" * 200)
    for again in (log, CallLog(file, keep=5, largest=2000)):
        assert again.last_used("k1") == used
        assert {row["key"] for row in again.recent()} == {"Codex"} and len(again.recent()) == 5


@pytest.mark.parametrize("change", [{"t": float("nan")}, {"t": "1"}, {"ok": 1}, {"tool": 3}])
def test_a_line_with_wrong_values_is_left_out(tmp_path, change):
    row = {"t": 1.0, "id": "k1", "key": "Claude", "tool": "arm_status", "ok": True, "note": ""}
    file = tmp_path / "calls.jsonl"
    file.write_text(json.dumps(row | change) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    assert len(CallLog(file).recent()) == 1


def test_a_damaged_line_or_folder_does_not_stop_the_calls(tmp_path):
    file = tmp_path / "calls.jsonl"
    file.write_text('{"t": 1}\nnot json\n[]\n', encoding="utf-8")
    assert CallLog(file).recent() == []
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    log = CallLog(blocked / "calls.jsonl")
    log.add(Key("k1", "Claude", "look", 1.0), "arm_status", True, "")
    assert len(log.recent()) == 1


def test_two_tools_cannot_have_the_same_name():
    with pytest.raises(ValueError, match="look_at"):
        Registry([tool("look_at"), tool("look_at")])


def test_a_tool_that_is_not_there_can_be_told_from_a_refusal():
    import asyncio

    registry = Registry([tool("look_at")])
    key = Key("k", "Claude", "look", 1.0)
    missing = asyncio.run(registry.call("never_here", {}, key)).reply
    assert missing["ok"] is False and missing["code"] == "unknown_tool"
    wrong = asyncio.run(registry.call("look_at", {"x": 1}, key)).reply
    assert wrong["ok"] is False and "code" not in wrong


def test_pictures_require_permission_before_arguments():
    from armlab.assistant.registry import Picture

    ran = []

    def run(args):
        ran.append(True)
        return Answer({}, images=(Picture("image/jpeg", "AAAA", "0.0 s"),))

    registry = Registry([tool(run=run, pictures=True)])
    assert registry.listed("look")[0]["name"] == "look_around"
    denied = call(registry, arguments=[])
    assert (
        denied["error"]
        == "Pictures of recordings are switched off for this key. A person can make a key that "
        "may see them, under Settings, AI apps."
    )
    assert not ran
    allowed = asyncio.run(
        registry.call("look_around", {}, Key("k", "app", "look", 1.0, True))
    ).reply
    assert ran == [True]
    assert allowed["images"] == [{"mime": "image/jpeg", "data": "AAAA", "label": "0.0 s"}]


def test_the_panel_is_told_of_its_own_switch_for_pictures():
    registry = Registry([tool(run=lambda args: Answer({}), pictures=True)])
    key = Key("k", "Panel assistant", "act", 1.0, via="panel")
    error = asyncio.run(registry.call("look_around", {}, key)).reply["error"]
    assert "Let it see pictures of recordings" in error and "make a key" not in error

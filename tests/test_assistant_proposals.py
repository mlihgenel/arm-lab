"""What an AI app suggests waits for a person. Nothing in arm-lab acts on it by itself."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from armlab import trainruns
from armlab.agent.runtime import AgentRuntime
from armlab.assistant import proposals
from armlab.assistant.keys import Key
from armlab.assistant.registry import Registry
from armlab.protocol import StatusSnapshot
from tests.test_web_app import FakeWorker
from tests.training_fixture import make_training

RUN = "aaaaaaaaaaaa"
WHY = "The loss has been flat since step 48,000."


def row(name="pens", episodes=30, **changes):
    values = {"dataset_id": f"id-{name}", "episodes": episodes, "frames": 900, "linked": False}
    return {"name": name, **values, **changes}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    worker = FakeWorker()
    rows = [row(), row("cups", 12)]
    worker.datasets = lambda: rows
    runtime = AgentRuntime(worker)
    box = proposals.Proposals(tmp_path / "state/assistant/proposals.json", runtime)
    registry = Registry(proposals.tools(box))

    def reply(name, by="Claude", access="act", pictures=False, **arguments):
        key = Key("k1", by, access, 1.0, pictures)
        return asyncio.run(registry.call(name, arguments, key)).reply

    return SimpleNamespace(reply=reply, box=box, rows=rows, runtime=runtime, registry=registry)


def test_a_suggested_training_waits_for_a_person(lab, monkeypatch):
    for name in ("start", "preview"):
        monkeypatch.setattr(trainruns, name, lambda *a, **k: pytest.fail("it began"))
    reply = lab.reply("propose_training", dataset="pens", steps=60_000, reason=WHY)
    assert reply["ok"] and "person" in reply["result"]["next"]
    (found,) = lab.box.open()
    assert found == {
        "id": found["id"],
        "kind": "training",
        "by": "Claude",
        "created_at": found["created_at"],
        "reason": WHY,
        "dataset": "pens",
        "dataset_id": "id-pens",
        "steps": 60_000,
        "batch_size": None,
        "continue_from": None,
        "episodes": None,
        "labels": None,
        "problem": None,
    }
    assert reply["link"] == f"/#/training/new/dataset/id-pens/{found['id']}"


@pytest.mark.parametrize(
    "changes, warned",
    [
        ({"source": "sim", "episodes": 50}, True),
        ({"source": "sim", "episodes": 199}, True),
        ({"source": "sim", "episodes": 200}, False),
        ({"source": "real", "episodes": 30}, False),  # nobody measured these
        ({"episodes": 30}, False),
        ({"source": "sim", "episodes": None}, False),
    ],
)
def test_a_training_on_few_simulated_episodes_says_so(lab, tmp_path, changes, warned):
    lab.rows.append(row("made", path=str(tmp_path), **changes))
    asked = {"dataset": "made", "steps": 20_000, "reason": WHY}
    card = asyncio.run(lab.registry.card("propose_training", asked))
    assert bool(card.warnings) is warned
    if warned:
        assert f"from {changes['episodes']} episodes" in card.warnings[0]
    told = lab.reply("propose_training", **asked)["result"]
    assert told.get("warnings", []) == [*card.warnings]


def test_going_on_with_a_model_is_not_a_new_one(lab):
    make_training(RUN)
    lab.rows.append(row("made", source="sim", episodes=20))
    asked = {"dataset": "made", "continue_from": RUN, "steps": 9000, "reason": WHY}
    assert asyncio.run(lab.registry.card("propose_training", asked)).warnings == ()


def test_going_on_with_a_training_and_new_data_for_a_model(lab):
    make_training(RUN)
    one = lab.reply("propose_training", continue_from=RUN, steps=60_000, reason=WHY)
    assert f"/training/new/resume/{RUN}/" in one["link"]
    both = lab.reply("propose_training", dataset="cups", continue_from=RUN, steps=9000, reason=WHY)
    assert f"/training/new/finetune/{RUN}/" in both["link"]


def test_a_card_names_a_model_by_its_dataset_and_steps(lab):
    make_training(RUN, dataset="pencil", steps=20_000)
    tool = lab.registry.tools["propose_training"]
    card = tool.card(tool.args(continue_from=RUN, steps=60_000, reason=WHY))
    assert card.title == 'Train the model of "pencil" (20,000 steps) for longer'
    assert card.body["continue_from"] == RUN
    more = tool.card(tool.args(continue_from=RUN, dataset="cups", steps=9000, reason=WHY))
    assert more.title == 'Train the model of "pencil" (20,000 steps) on "cups"'
    lab.reply("propose_training", continue_from=RUN, steps=60_000, reason=WHY)


def test_a_card_says_how_far_a_training_that_stopped_early_came(lab):
    """It goes on from its last checkpoint, not from the steps that were planned."""
    ended = {"state": "failed", "output_state": "missing", "checkpoint_step": 20_000}
    make_training(RUN, dataset="pencil", steps=40_000, shown=20_000, **ended)
    tool = lab.registry.tools["propose_training"]
    card = tool.card(tool.args(continue_from=RUN, steps=60_000, reason=WHY))
    stopped = "stopped at 20,000 of 40,000 steps"
    assert card.title == f'Train the model of "pencil" ({stopped}) for longer'


def test_episodes_to_look_at_are_named_as_in_the_panel(lab):
    reply = lab.reply("propose_episode_review", dataset="pens", episodes=[9, 4, 4], reason=WHY)
    assert reply["ok"], reply
    (found,) = lab.box.open()
    assert (found["kind"], found["episodes"]) == ("episode_review", [4, 9])
    assert found["labels"] is None
    assert reply["link"] == "/#/datasets/id-pens/episodes/4"  # the address counts from 1 too
    assert "deletes nothing" in lab.registry.tools["propose_episode_review"].description


@pytest.mark.parametrize(
    "tool, arguments, part",
    [
        ("propose_training", {"dataset": "spoons", "steps": 1000}, "dataset_list"),
        ("propose_training", {"steps": 1000}, "dataset"),
        ("propose_training", {"dataset": "pens", "steps": 0}, "steps"),
        ("propose_training", {"dataset": "pens", "steps": 900_000}, "steps"),
        ("propose_training", {"dataset": "pens", "steps": 1000, "batch_size": 999}, "batch_size"),
        ("propose_training", {"dataset": "pens", "steps": 1000, "minutes": 9}, "minutes"),
        ("propose_training", {"continue_from": "b" * 12, "steps": 1000}, "training_list"),
        ("propose_training", {"continue_from": "../../x", "steps": 1000}, "training_list"),
        ("propose_episode_review", {"dataset": "pens", "episodes": [31]}, "30 episodes"),
        ("propose_episode_review", {"dataset": "pens", "episodes": []}, "episodes"),
        ("propose_episode_review", {"dataset": "pens", "episodes": [0]}, "episodes"),
    ],
)
def test_what_makes_no_sense_is_refused(lab, tool, arguments, part):
    reply = lab.reply(tool, reason=WHY, **arguments)
    assert not reply["ok"] and part in reply["error"], reply
    assert lab.box.open() == []


def test_a_dataset_that_does_not_say_how_many_episodes_it_has(lab):
    lab.rows[0]["episodes"] = None
    reply = lab.reply("propose_episode_review", dataset="pens", episodes=[1], reason=WHY)
    assert not reply["ok"] and "0 episodes" not in reply["error"]


@pytest.mark.parametrize("reason", ["", "   ", "x" * 301])
def test_it_has_to_say_why_and_briefly(lab, reason):
    assert not lab.reply("propose_training", dataset="pens", steps=1000, reason=reason)["ok"]


def test_the_reason_is_one_plain_line_without_secrets(lab):
    token = "hf_" + "Q" * 34
    said = f"because\n\n<b>of</b>\x07 {token}\u202e"
    lab.reply("propose_training", dataset="pens", steps=1000, reason=said)
    (found,) = lab.box.open()
    assert found["reason"] == "because <b>of</b> hf_***"


def test_a_newer_one_takes_the_place_of_the_older_one_of_the_same_app(lab):
    for steps in (1000, 2000):
        lab.reply("propose_training", dataset="pens", steps=steps, reason=WHY)
    lab.reply("propose_training", by="Codex", dataset="pens", steps=3000, reason=WHY)
    lab.reply("propose_training", dataset="cups", steps=4000, reason=WHY)
    lab.reply("propose_episode_review", dataset="pens", episodes=[1], reason=WHY)
    steps = [(p["by"], p["steps"]) for p in lab.box.open()]
    assert steps == [("Claude", None), ("Claude", 4000), ("Codex", 3000), ("Claude", 2000)]


def test_there_can_be_twenty(lab):
    lab.rows[:] = [row(f"set{n}") for n in range(21)]
    for n in range(20):
        assert lab.reply("propose_training", dataset=f"set{n}", steps=1000, reason=WHY)["ok"]
    refused = lab.reply("propose_training", dataset="set20", steps=1000, reason=WHY)
    assert refused["error"] == proposals.FULL
    assert lab.reply("propose_training", dataset="set3", steps=2000, reason=WHY)["ok"]
    assert len(lab.box.open()) == 20


def test_one_that_was_dismissed_is_gone(lab):
    lab.reply("propose_training", dataset="pens", steps=1000, reason=WHY)
    (found,) = lab.box.open()
    assert lab.box.dismiss(found["id"]) is True
    assert lab.box.open() == [] and lab.box.dismiss(found["id"]) is False


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows.pop(0),
        lambda rows: rows[0].update(episodes=29, frames=870),  # the numbers moved
        lambda rows: rows[0].update(frames=901),  # recorded anew
        lambda rows: rows[0].update(dataset_id="another"),
    ],
)
def test_it_is_checked_again_when_a_person_looks(lab, change):
    lab.reply("propose_episode_review", dataset="pens", episodes=[4], reason=WHY)
    change(lab.rows)
    (found,) = lab.box.open()
    assert found["problem"] == proposals.CHANGED


def test_a_training_that_is_gone(lab):
    make_training(RUN)
    lab.reply("propose_training", continue_from=RUN, steps=60_000, reason=WHY)
    from armlab.training import RunStore

    (RunStore().folder / f"{RUN}.json").unlink()
    assert lab.box.open()[0]["problem"] == proposals.CHANGED


def test_during_the_setup_nobody_knows_and_nothing_is_called_changed(lab, monkeypatch):
    lab.reply("propose_training", dataset="pens", steps=1000, reason=WHY)
    monkeypatch.setattr(lab.runtime, "snapshot", lambda: StatusSnapshot(mode="setup"))
    lab.rows.clear()  # what the agent says then
    assert lab.box.open()[0]["problem"] == proposals.NOT_NOW


@pytest.mark.parametrize("text", ["{", "[]", '{"proposals": [{"id": 1}]}', '{"proposals": 3}'])
def test_a_damaged_file_is_put_aside(lab, text):
    lab.box.file.parent.mkdir(parents=True, exist_ok=True)
    lab.box.file.write_text(text)
    assert lab.box.open() == []
    assert lab.reply("propose_training", dataset="pens", steps=1000, reason=WHY)["ok"]
    assert len(lab.box.open()) == 1
    json.loads(lab.box.file.read_text())


def test_a_key_that_may_only_look_suggests_nothing(lab):
    reply = lab.reply("propose_training", access="look", dataset="pens", steps=1000, reason=WHY)
    assert not reply["ok"] and lab.box.open() == []


def label(episode, verdict="completed", why=None, seen="The pencil is in the holder."):
    return {"episode": episode, "verdict": verdict, "why": why, "seen": seen}


def labels(lab, *values, **options):
    return lab.reply(
        "propose_labels",
        dataset="pens",
        labels=list(values),
        **({"pictures": True, "reason": WHY} | options),
    )


@pytest.mark.parametrize(
    ("access", "pictures", "part"), [("act", False, "Pictures"), ("look", True, "only look")]
)
def test_labels_need_both_permissions(lab, access, pictures, part):
    answer = labels(lab, label(1), access=access, pictures=pictures)
    assert not answer["ok"] and part in answer["error"]
    assert lab.box.open() == []


def test_labels_merge_replace_and_link_to_first_question(lab):
    first = labels(lab, label(4, "failed", "drop"), label(1))
    assert first["ok"], first
    assert first["link"].endswith("/episodes/4")
    old = lab.box.open()[0]["id"]
    second = labels(lab, label(4), label(7, "cut_short"), label(3, "unsure"))
    assert second["ok"], second
    assert second["result"]["labelled_in_all"] == 4
    assert second["result"]["episodes_in_dataset"] == 30
    assert "episodes" in second["result"]["next"].lower()
    assert second["link"].endswith("/episodes/3")
    (found,) = lab.box.open()
    assert found["id"] != old
    assert found["kind"] == "episode_labels" and found["episodes"] is None
    assert found["labels"] == [label(1), label(3, "unsure"), label(4), label(7, "cut_short")]
    assert found["problem"] is None


def test_completed_labels_use_first_episode_link_and_apps_are_separate(lab):
    assert labels(lab, label(7), label(2))["link"].endswith("/episodes/2")
    assert labels(lab, label(1), by="Codex")["ok"]
    assert [p["by"] for p in lab.box.open()] == ["Codex", "Claude"]


def test_changed_size_drops_previous_labels_and_keeps_stale_labels_in_api(lab):
    assert labels(lab, label(1))["ok"]
    lab.rows[0].update(episodes=31, frames=930)
    (stale,) = lab.box.open()
    assert stale["problem"] == proposals.CHANGED and stale["labels"] == [label(1)]
    assert labels(lab, label(31))["ok"]
    (fresh,) = lab.box.open()
    assert fresh["labels"] == [label(31)] and fresh["problem"] is None


def test_new_dataset_id_leaves_previous_proposal_to_dismiss(lab):
    assert labels(lab, label(1))["ok"]
    lab.rows[0]["dataset_id"] = "new-pens"
    assert labels(lab, label(3))["ok"]
    fresh, old = lab.box.open()
    assert fresh["dataset_id"] == "new-pens" and fresh["labels"] == [label(3)]
    assert old["problem"] == proposals.CHANGED and old["labels"] == [label(1)]
    assert lab.box.dismiss(old["id"])
    assert len(lab.box.open()) == 1


def test_parallel_labels_are_not_lost(lab, monkeypatch):
    import threading

    together = threading.Barrier(2)
    original = lab.box.add

    def add(*args, **kwargs):
        together.wait(timeout=5)
        return original(*args, **kwargs)

    monkeypatch.setattr(lab.box, "add", add)

    async def both():
        key = Key("k1", "Claude", "act", 1.0, True)
        return await asyncio.gather(
            *(
                lab.registry.call(
                    "propose_labels", {"dataset": "pens", "labels": [label(i)], "reason": WHY}, key
                )
                for i in (1, 2)
            )
        )

    replies = asyncio.run(both())
    assert all(reply.reply["ok"] for reply in replies)
    assert lab.box.open()[0]["labels"] == [label(1), label(2)]


@pytest.mark.parametrize(
    ("values", "part"),
    [
        ([], "labels"),
        ([label(31)], "30 episodes"),
        ([label(0)], "episode"),
        ([label(1), label(1)], "twice"),
        ([label(1, "completed", "drop")], "failed"),
        ([label(1, "failed", "wrong")], "why"),
        ([label(1, "unknown")], "verdict"),
        ([label(1, seen="")], "seen"),
        ([label(1, seen=" \n\x07")], "seen"),
        ([label(1, seen="x" * 201)], "seen"),
        ([label(i) for i in range(1, 52)], "labels"),
    ],
)
def test_invalid_labels_are_refused(lab, values, part):
    answer = labels(lab, *values)
    assert not answer["ok"] and part in answer["error"], answer
    assert answer.get("code") != "unknown_tool"
    assert lab.box.open() == []


def test_label_limit_preserves_previous_batch(lab):
    lab.rows[0].update(episodes=1001, frames=30030)
    for start in range(1, 1001, 50):
        assert labels(lab, *(label(i) for i in range(start, start + 50)))["ok"]
    old = lab.box.open()
    answer = labels(lab, label(1001))
    assert not answer["ok"] and "1000" in answer["error"]
    assert lab.box.open() == old


def test_label_text_uses_plain_and_credentials_are_hidden(lab):
    token = "hf_" + "Q" * 34
    answer = labels(
        lab, label(1, "failed", seen=f"Object\n fell \x07{token}"), reason=f"Why\n {token}"
    )
    assert answer["ok"]
    found = lab.box.open()[0]
    assert found["labels"][0]["seen"] == "Object fell hf_***"
    assert found["reason"] == "Why hf_***"


def test_old_proposal_file_without_labels_still_reads(lab):
    assert lab.reply("propose_training", dataset="pens", steps=1000, reason=WHY)["ok"]
    assert lab.reply("propose_episode_review", dataset="pens", episodes=[1], reason=WHY)["ok"]
    payload = json.loads(lab.box.file.read_text())
    for proposal in payload["proposals"]:
        proposal.pop("labels", None)
    lab.box.file.write_text(json.dumps(payload))
    assert [p["labels"] for p in lab.box.open()] == [None, None]
    assert labels(lab, label(1))["ok"]
    assert len(lab.box.open()) == 3

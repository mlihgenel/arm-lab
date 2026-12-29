"""Nothing the old panel can do gets lost: each of its actions has a place in the new one, or a
reason why it has none (web/parity.json). The old panel is deleted only when nothing is missing."""

import json
import re

from armlab.web.app import STATIC_DIR

ROOT = STATIC_DIR.parents[2]
TEMPLATES = STATIC_DIR.parent / "templates"
PARITY = json.loads((ROOT / "web/parity.json").read_text("utf-8"))
EVENT = re.compile(r'@(?:click|submit|change|input|keydown)[\w.\-]*="([^"]*)"')
CALL = re.compile(r"(?<![\w.$])([a-zA-Z]\w*)\(")
SET = re.compile(r"(?<![\w.$?])([a-zA-Z][\w.]*) = (?!=)(\S+)")


def old_actions() -> set[str]:
    """What a press or a key calls or sets. Closing a question or a message is no action."""
    out = set()
    for path in TEMPLATES.rglob("*.html"):
        for said in EVENT.findall(path.read_text("utf-8")):
            out |= set(CALL.findall(said))
            out |= {name for name, to in SET.findall(said) if to.strip(";") not in CLOSED}
    return out


CLOSED = {"null", "false", "''", "true"}
GENERIC_NEEDLES = {
    "export",
    "import",
    "const",
    "let",
    "var",
    "function",
    "return",
    "default",
    "class",
    "type",
    "interface",
    "onClick",
    "onChange",
    "onSubmit",
    "onInput",
    "onKeyDown",
    "value",
    "mode",
    "state",
    "props",
    "data",
    "list",
    "listing",
    "open",
    "close",
}


def _has_real_match(source: str, words: str) -> bool:
    """Match ``words`` on a non-import line without matching a prefix of another identifier."""
    pattern = re.escape(words)
    if words and (words[-1].isalnum() or words[-1] == "_"):
        pattern += r"\b"
    regex = re.compile(pattern)
    return any(
        not line.lstrip().startswith("import ") and regex.search(line)
        for line in source.splitlines()
    )


def test_every_old_action_is_listed():
    actions = old_actions()
    assert len(actions) > 100  # the templates were read
    assert sorted(actions - PARITY.keys()) == []
    assert sorted(PARITY.keys() - actions) == []


def test_each_place_in_the_new_panel_is_there():
    """`where` is a file under web/src and specific words of it that do the same."""
    wrong = []
    for action, entry in PARITY.items():
        assert len(entry.keys() & {"where", "removed", "missing"}) == 1, action
        if "where" not in entry:
            continue
        file, words = entry["where"]
        if words.strip() in GENERIC_NEEDLES or len(words.strip()) < 4:
            wrong.append(f"{action}: {words!r} is too generic")
            continue
        path = ROOT / "web/src" / file
        if not path.is_file() or not _has_real_match(path.read_text("utf-8"), words):
            wrong.append(f"{action}: {file} has no real match for {words!r}")
    assert wrong == []


def test_nothing_from_the_old_panel_is_still_missing():
    """The switch to the new panel needs this list empty."""
    assert {a for a, entry in PARITY.items() if "missing" in entry} == set()


ASSISTANT_CLASSES = {"assistant", "card", "opens"}
ALWAYS_OPENS_DIRS = (
    "pages/settings/",
    "pages/setup/",
    "pages/diagnostics/",
    "state/setup",
    "state/calibrate",
)
ALWAYS_OPENS_ACTIONS = {
    "estop",
    "onKey",
    "changeControl",
    "changeDevice",
    "switchSim",
    "askDisconnect",
    "confirmDisconnect",
    "cmd",
    "runMainAction",
    "askRestSave",
    "confirmRestSave",
    "restGo",
    "deleteDataset",
    "deleteConfirm",
    "deleteEpisodes",
    "clearEpisodes",
    "toggleEpisode",
    "askCancelTraining",
    "cancelTraining",
    "cancelJob",
    "approveTraining",
    "approveTransfer",
    "runFix",
}


def test_every_action_has_an_assistant_class():
    """Every active action in web/parity.json is classified as assistant, card, or opens."""
    wrong = []
    for action, entry in PARITY.items():
        if "where" in entry:
            if entry.get("by") not in ASSISTANT_CLASSES:
                wrong.append(f"{action}: missing or invalid 'by' ({entry.get('by')!r})")
        elif "by" in entry:
            wrong.append(f"{action}: removed action should not carry 'by'")
    assert wrong == []


def test_dangerous_actions_are_always_opens():
    """Real arm, E-STOP, control, deletion, calibration, setup, settings, and money/auth approvals
    stay human-only (`opens`), never `assistant` or `card`."""
    wrong = []
    for action, entry in PARITY.items():
        if "where" not in entry:
            continue
        file = entry["where"][0]
        if action in ALWAYS_OPENS_ACTIONS or file.startswith(ALWAYS_OPENS_DIRS):
            if entry.get("by") != "opens":
                wrong.append(f"{action} ({file}): must be 'opens', got {entry.get('by')!r}")
    assert wrong == []

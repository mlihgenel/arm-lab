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


def test_every_old_action_is_listed():
    actions = old_actions()
    assert len(actions) > 100  # the templates were read
    assert sorted(actions - PARITY.keys()) == []
    assert sorted(PARITY.keys() - actions) == []


def test_each_place_in_the_new_panel_is_there():
    """`where` is a file under web/src and words of it that do the same."""
    wrong = []
    for action, entry in PARITY.items():
        assert len(entry.keys() & {"where", "removed", "missing"}) == 1, action
        if "where" not in entry:
            continue
        file, words = entry["where"]
        path = ROOT / "web/src" / file
        if not path.is_file() or words not in path.read_text("utf-8"):
            wrong.append(f"{action}: {file} has no {words!r}")
    assert wrong == []


def test_only_the_activity_page_is_still_missing():
    """The switch to the new panel needs this list empty."""
    assert {a for a, entry in PARITY.items() if "missing" in entry} == {"loadJobs", "toggleJobLog"}

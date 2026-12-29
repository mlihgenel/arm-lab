"""The panel names every step of its assistant in words (web/src/text/chat.ts)."""

import re
from pathlib import Path

from armlab.jobs.manager import JobManager
from armlab.web.app import create_app
from armlab.web.sessions import PanelSessions
from tests.test_web_chat import Worker

WORDS = Path(__file__).parents[1] / "web/src/text/chat.ts"


def test_the_panel_has_a_sentence_for_each_reason_of_the_provider():
    loop = (WORDS.parents[3] / "assistant/arm_lab_assistant/loop.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'return "provider", "(\w+)"', loop))
    block = re.search(r"    provider: \{(.*?)\n    \}", WORDS.read_text(encoding="utf-8"), re.S)
    assert block and set(re.findall(r"(\w+): \"", block[1])) == sent


def test_every_tool_has_words_and_no_word_is_left_over(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    registry = create_app(
        Worker(), sessions=PanelSessions(), jobs=JobManager()
    ).state.assistant.registry
    tools = {row["name"] for row in registry.listed("act", panel=True)}
    named = re.findall(r'^  (\w+): \["', WORDS.read_text(encoding="utf-8"), re.M)
    assert set(named) == tools

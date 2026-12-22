"""The console and agent.log must receive the same lines: they share the repeat filters."""

from __future__ import annotations

import logging

import pytest

from armlab.agent import __main__ as agent


@pytest.fixture
def agent_log(tmp_path):
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers = []  # basicConfig does nothing while pytest's handlers are there
    try:
        agent._setup_logging(tmp_path)

        def read() -> list[str]:
            for handler in root.handlers:
                handler.flush()
            return (tmp_path / "agent.log").read_text().splitlines()

        yield read
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers, root.level = handlers, level


def test_the_first_warning_and_error_reach_the_log_file(agent_log):
    log = logging.getLogger("armlab.worker")
    log.warning("bus error, holding and retrying: %r", "port is in use")
    log.error("worker error: %r", "lost")
    text = "\n".join(agent_log())
    assert "bus error, holding and retrying" in text and "worker error" in text


def test_repeats_are_still_collapsed_in_the_file(agent_log):
    log = logging.getLogger("armlab.worker")
    for _ in range(50):
        log.warning("a camera frame was late")
    assert sum("a camera frame was late" in line for line in agent_log()) == 1


def test_the_clamp_warning_is_written_once_per_interval(agent_log):
    for _ in range(20):
        logging.getLogger().warning("%s: %s", agent._RateLimitFilter.PREFIX, "{}")
        logging.getLogger().warning(agent._RateLimitFilter.PREFIX + " {}")
    assert sum("LeRobot clamped a goal" in line for line in agent_log()) == 1


def test_addresses_the_http_client_asks_are_not_logged(agent_log):
    """Hugging Face redirects downloads to signed links: who has one can read a private file."""
    for name in ("httpx", "httpx2"):
        log = logging.getLogger(name)
        log.info("HTTP Request: GET https://cdn.example.invalid/f?Signature=abc")
        log.warning("%s has trouble", name)
    text = "\n".join(agent_log())
    assert "Signature" not in text and "httpx has trouble" in text

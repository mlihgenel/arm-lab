"""The background loader of the recording libraries and what it does to their log noise."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from armlab import preload, recording


def test_it_loads_once_in_the_background():
    release, calls = threading.Event(), []

    def load():
        calls.append(1)
        release.wait(5)

    loader = preload.shared(load)
    assert preload.shared(load) is loader  # a second worker does not load again
    assert not loader.running()
    loader.start()
    loader.start()
    assert loader.running() and not loader.wait(0.05)
    release.set()
    assert loader.wait(2) and not loader.running()
    loader.start()
    assert calls == [1]


def test_a_failing_load_still_ends(caplog):
    def load():
        raise ImportError("no video library")

    loader = preload.shared(load)
    loader.start()
    assert loader.wait(2) and not loader.running()
    assert "no video library" in caplog.text


def test_the_torchcodec_traceback_becomes_one_line(caplog, monkeypatch):
    logger = logging.getLogger("lerobot.utils.import_utils")
    monkeypatch.setattr(logger, "filters", [])  # an upload in an earlier test installs it too
    recording.quiet_torchcodec()
    recording.quiet_torchcodec()
    noise = (
        "Could not load libtorchcodec.\nTraceback (most recent call last):\n  ...\n"
        "'torchcodec' is installed but cannot decode videos (see the error above). "
        "Falling back to 'pyav' as a default decoder."
    )
    with caplog.at_level(logging.INFO):
        logger.warning(noise)
        logger.warning(noise)
        logger.warning("another warning")
    shown = [r.getMessage() for r in caplog.records if r.name == logger.name]
    assert len(shown) == 2 and shown[1] == "another warning"
    assert "torchcodec" in shown[0] and "pyav" in shown[0] and "\n" not in shown[0]


def test_the_loaded_libraries_are_left_out_of_garbage_collection():
    """Unfrozen, a full collection paused every thread for ~100 ms (321 ms on a Jetson Orin)."""
    pytest.importorskip("lerobot")
    code = (
        "import gc; from armlab.recording import preload_lerobot; preload_lerobot(); "
        "print(gc.get_freeze_count(), len(gc.get_objects()))"
    )
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True
    )
    frozen, tracked = map(int, out.stdout.split())
    assert frozen > 100_000 and tracked < 10_000, out.stdout

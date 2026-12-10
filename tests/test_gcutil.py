"""GC freeze keeps full collections short (they pause every thread of the agent)."""

from __future__ import annotations

import gc
import logging
import time

from armlab.gcutil import freeze_startup_objects, install_gc_monitor


def test_freeze_makes_full_collections_cheap():
    ballast = [{"i": i, "l": [i]} for i in range(200_000)]  # stand-in for torch/LeRobot objects
    try:
        t = time.perf_counter()
        gc.collect()
        before = time.perf_counter() - t
        assert freeze_startup_objects() >= len(ballast)
        t = time.perf_counter()
        gc.collect()
        after = time.perf_counter() - t
        assert after < before / 5
    finally:
        gc.unfreeze()
        del ballast


def test_monitor_logs_long_collections(caplog):
    install_gc_monitor(threshold_ms=0.0)
    try:
        with caplog.at_level(logging.WARNING, logger="armlab.gcutil"):
            gc.collect()
        assert any("gc pause" in r.getMessage() for r in caplog.records)
    finally:
        gc.callbacks.pop()

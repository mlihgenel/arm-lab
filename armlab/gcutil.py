"""Keep Python's cyclic garbage collector from freezing the agent.

With torch + LeRobot imported the process tracks ~400k objects, and a full (generation 2) collection
took 321 ms on a Jetson Orin. During it every thread stops: the control loop, the web server and the
camera stream (measured: worker stall 337 ms and event-loop stall 280 ms at the same instant).

``freeze_startup_objects()`` moves everything allocated during start-up into the permanent
generation so later collections only scan objects created at run time (measured: 0.0 ms).
``install_gc_monitor()`` logs any collection that still takes long.
"""

from __future__ import annotations

import gc
import logging
import time

log = logging.getLogger(__name__)


def freeze_startup_objects() -> int:
    """Collect once, then exclude every surviving object from future collections."""
    t = time.perf_counter()
    gc.collect()
    gc.freeze()
    log.info(
        "gc: froze %d start-up objects (initial collection %.0f ms)",
        gc.get_freeze_count(),
        (time.perf_counter() - t) * 1000,
    )
    return gc.get_freeze_count()


def install_gc_monitor(threshold_ms: float = 50.0) -> None:
    """Log garbage collections longer than ``threshold_ms`` (they pause every thread)."""
    start: dict[str, float] = {}

    def callback(phase: str, info: dict) -> None:
        if phase == "start":
            start["t"] = time.perf_counter()
        elif "t" in start:
            ms = (time.perf_counter() - start.pop("t")) * 1000
            if ms > threshold_ms:
                log.warning(
                    "gc pause %.0f ms (generation %s, collected %s)",
                    ms,
                    info.get("generation"),
                    info.get("collected"),
                )

    gc.callbacks.append(callback)

"""CPU load of the agent process and of the whole device (shown in the panel).

No extra dependency: the agent's own CPU time comes from ``os.times()`` (all threads, so the
preview encoder and the web server are included). The device total comes from ``/proc/stat`` on
Linux (the Orin, a Raspberry Pi); elsewhere (the Mac dev box) it is ``None``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

PROC_STAT = Path("/proc/stat")
MIN_INTERVAL_S = 1.0  # shorter windows make the percentages jumpy


def _proc_cpu_s() -> float:
    t = os.times()
    return t.user + t.system


def _device_jiffies() -> tuple[int, int] | None:
    """(busy, total) jiffies of all cores, or None where /proc/stat does not exist."""
    try:
        with PROC_STAT.open() as f:
            fields = f.readline().split()
    except OSError:
        return None
    if not fields or fields[0] != "cpu":
        return None
    values = [int(v) for v in fields[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
    total = sum(values[:8])  # guest time is already counted in user/nice
    return total - idle, total


class CpuSampler:
    """``read()`` returns (agent %, device %, cores); refreshed at most once per second.

    Agent % is like ``top``: 100 = one full core, so it can exceed 100 on a multi-core device.
    Device % is the share of all cores (0-100). Not thread-safe: call from one thread.
    """

    def __init__(self) -> None:
        self.cores = os.cpu_count() or 1
        self._t = time.monotonic()
        self._proc = _proc_cpu_s()
        self._dev = _device_jiffies()
        self._value: tuple[float | None, float | None] = (None, None)

    def read(self) -> tuple[float | None, float | None, int]:
        now = time.monotonic()
        if now - self._t >= MIN_INTERVAL_S:
            proc, dev = _proc_cpu_s(), _device_jiffies()
            agent = round(100 * (proc - self._proc) / (now - self._t), 1)
            total = None
            if dev is not None and self._dev is not None and dev[1] > self._dev[1]:
                total = round(100 * (dev[0] - self._dev[0]) / (dev[1] - self._dev[1]), 1)
            self._value = (agent, total)
            self._t, self._proc, self._dev = now, proc, dev
        return (*self._value, self.cores)

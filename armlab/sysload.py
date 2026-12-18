"""CPU load of the agent process and of the whole device (shown in the panel).

No extra dependency: the agent's own CPU time comes from ``os.times()`` (all threads, so the
preview encoder and the web server are included). The device total comes from ``/proc/stat`` on
Linux (the Orin, a Raspberry Pi); elsewhere (the Mac dev box) it is ``None``.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

PROC_STAT = Path("/proc/stat")
PROC_STATUS = Path("/proc/self/status")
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


SYSFS_ROOT = Path("/sys")
TEMP_INTERVAL_S = 5.0  # the temperature moves slowly; sysfs reads are cheap but not free
TEMP_MIN_C, TEMP_MAX_C = -20.0, 150.0  # anything outside is a broken sensor, not a reading


def _read_milli_c(path: Path) -> float | None:
    try:
        value = int(path.read_text().strip()) / 1000.0
    except (OSError, ValueError):
        return None
    if value == 0 or not TEMP_MIN_C <= value <= TEMP_MAX_C:
        return None
    return value


# Only sensors of the processor itself count. A disk, a Wi-Fi chip or a battery can be hotter
# without telling anything about the computer running the control loop.
CPU_SENSOR_WORDS = ("cpu", "soc", "tj", "gpu", "x86_pkg", "coretemp", "k10temp", "zen")


def _is_cpu_sensor(label_file: Path) -> bool:
    try:
        label = label_file.read_text(errors="replace").strip().lower()
    except (OSError, ValueError):
        return False
    return any(word in label for word in CPU_SENSOR_WORDS)


def _processor_sensor_files(root: Path) -> list[Path]:
    """The ``temp`` files of processor sensors; a sensor that cannot be read is left out alone."""
    paths: list[Path] = []
    for zone in (root / "class/thermal").glob("thermal_zone*"):
        if _is_cpu_sensor(zone / "type"):
            paths.append(zone / "temp")
    for chip in (root / "class/hwmon").glob("hwmon*"):
        if _is_cpu_sensor(chip / "name"):
            paths += chip.glob("temp*_input")
    return paths


def hottest_temp_c(root: Path = SYSFS_ROOT) -> float | None:
    """Hottest processor sensor in deg C under ``root`` (``/sys``), else None.

    Thermal zones are chosen by their ``type`` and hwmon chips by their ``name`` (``cpu``, ``soc``,
    ``tj``, ``gpu``, ``coretemp`` ...). Linux only (the Orin, a Raspberry Pi); elsewhere the files
    do not exist. Never raises and never runs a subprocess.
    """
    try:
        values = [
            v for v in (_read_milli_c(p) for p in _processor_sensor_files(root)) if v is not None
        ]
    except Exception:  # noqa: BLE001  (a status field must not take the agent down)
        return None
    return round(max(values), 1) if values else None


class TempSampler:
    """``read()`` returns the hottest processor temperature in deg C or None; cached for 5 s."""

    def __init__(self, root: Path = SYSFS_ROOT) -> None:
        self._root = root
        self._t: float | None = None
        self._value: float | None = None

    def read(self) -> float | None:
        now = time.monotonic()
        if self._t is None or now - self._t >= TEMP_INTERVAL_S:
            self._t = now
            self._value = hottest_temp_c(self._root)
        return self._value


def _proc_status_kb(path: Path) -> tuple[float | None, float | None]:
    """(VmRSS, VmHWM) in KiB from Linux ``/proc/self/status``, else (None, None)."""
    current = peak = None
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("VmRSS:"):
                current = float(line.split()[1])
            elif line.startswith("VmHWM:"):
                peak = float(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None, None
    return current, peak


def rss_mb(proc_status: Path = PROC_STATUS) -> tuple[float | None, float | None]:
    """``(current_mb, peak_mb)`` RSS of the current process; unavailable fields are None.

    Uses ``/proc/self/status`` on Linux and ``resource.getrusage`` as a peak fallback on POSIX
    (macOS reports ``ru_maxrss`` in bytes; Linux reports KiB). Never raises or spawns a subprocess.
    """
    current_kb, peak_kb = _proc_status_kb(proc_status)
    current = round(current_kb / 1024.0, 2) if current_kb is not None else None
    peak = round(peak_kb / 1024.0, 2) if peak_kb is not None else None
    if peak is None:
        try:
            import resource

            raw = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            if raw > 0:
                peak = round(raw / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 2)
        except Exception:  # noqa: BLE001 - unavailable on Windows
            pass
    return current, peak

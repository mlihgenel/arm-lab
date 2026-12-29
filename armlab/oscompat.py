"""Operating system differences (Linux, macOS, Windows) in one place.

The rest of arm-lab calls these helpers instead of ``os.kill``, signals or socket options, whose
meaning differs on Windows: there ``os.kill(pid, 0)`` sends a Ctrl-C event instead of checking
that a process exists, every other signal is a hard ``TerminateProcess`` (Python never gets to
park the arm), and ``SO_REUSEADDR`` lets a socket bind a port that another one is listening on.
"""

from __future__ import annotations

import contextlib
import ntpath
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

WINDOWS = sys.platform == "win32"

# Windows process creation flags (subprocess has the first two only on Windows).
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_INVALID_PARAMETER = 87  # OpenProcess for a pid that does not exist


def pid_alive(pid: int) -> bool:
    """Whether a process with this pid is running (a zombie child counts as gone)."""
    if pid <= 0:
        return False
    if WINDOWS:
        return _windows_pid_alive(pid)
    if reap(pid):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, but belongs to another user
    except OSError:
        return False
    return True


def _windows_pid_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    # Declare every type: ctypes passes Python ints as 32-bit C ints, which cuts 64-bit handles.
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Only "no such pid" says it is gone; access denied means it exists (another user).
        return ctypes.get_last_error() != _ERROR_INVALID_PARAMETER
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True  # could not ask: treat it as running
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _process_record(pid: int) -> tuple[str, str] | bool:
    """``(identity, command)`` of a live process, False if there is none, True if unreadable.

    The identity is the process's start time: a PID reused later has a different one."""
    if pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # "No such pid" is the only proof it is gone; any other failure is "cannot tell".
            return ctypes.get_last_error() != _ERROR_INVALID_PARAMETER
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True  # could not ask
            if code.value != _STILL_ACTIVE:
                return False
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                # Windows gives no command line here: callers compare the start time only.
                return (f"{created.dwHighDateTime}:{created.dwLowDateTime}", "")
        finally:
            kernel32.CloseHandle(handle)
        return True
    try:
        out = subprocess.run(
            ["/bin/ps", "-ww", "-p", str(pid), "-o", "stat=", "-o", "lstart=", "-o", "command="],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    fields = out.stdout.split(maxsplit=6)
    if out.returncode and not out.stdout.strip():
        return False  # ps answers 1 with no line for a PID that does not exist
    if len(fields) != 7:
        return True
    if fields[0].startswith("Z"):
        return False
    command = fields[6].strip()
    if re.fullmatch(r"\([^()]*\)", command):
        return True  # macOS has only the name of a program that starts just now, or ends
    return (" ".join(fields[1:6]), command)


def module_command(name: str) -> list[str]:
    """The command that runs module ``name`` with this Python and this arm-lab, whatever the
    current folder holds (:mod:`armlab.run_module`). Its arguments come after it."""
    return [sys.executable, str(Path(__file__).with_name("run_module.py")), name]


def process_identity(pid: int, command_fragment: str) -> str | None:
    """Identify a live process. On POSIX also require the expected command and arguments.

    It is asked about programs that were started a moment ago: what cannot be read yet is
    asked again, for up to a second."""
    end = time.monotonic() + 1.0
    while (record := _process_record(pid)) is True and time.monotonic() < end:
        time.sleep(0.02)
    if isinstance(record, bool):
        return None
    identity, command = record
    if not WINDOWS and command_fragment not in f" {command} ":
        return None
    return identity


def same_process(pid: int, command_fragment: str, recorded: str | None) -> bool | None:
    """Is ``pid`` still the process recorded earlier? None when that cannot be told.

    POSIX checks the command (``command_fragment``) and, when recorded, the start time.
    Windows can only compare the start time, so a record without one is unknown there."""
    record = _process_record(pid)
    if record is True:
        return None
    if record is False:
        return False
    identity, command = record
    if WINDOWS:
        return None if recorded is None else identity == recorded
    if command_fragment not in f" {command} ":
        return False
    return recorded is None or identity == recorded


def reap(pid: int) -> bool:
    """Collect an exited child of this process (POSIX zombies); True if it was reaped."""
    if WINDOWS:
        return False
    try:
        return os.waitpid(pid, os.WNOHANG)[0] == pid
    except ChildProcessError:
        return False  # not our child (started by an earlier command)


def hard_kill(pid: int) -> None:
    """Last resort: the process gets no chance to park the arm."""
    sig = signal.SIGTERM if WINDOWS else signal.SIGKILL  # SIGTERM is TerminateProcess there
    try:
        os.kill(pid, sig)
    except OSError:
        pass  # already gone


def send_terminate(pid: int) -> bool:
    """POSIX: SIGTERM, which the agent handles by parking the arm. Windows has no such signal
    (SIGTERM is a hard kill there), so nothing is sent and False is returned."""
    if WINDOWS:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    return True


def detached_popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen:
    """Start a process that outlives this one and the terminal or SSH session it came from."""
    if not WINDOWS:
        return subprocess.Popen(cmd, start_new_session=True, **kwargs)
    base = getattr(sys, "_base_executable", None)
    if (
        base
        and cmd
        and kwargs.get("executable") is None
        and ntpath.normcase(cmd[0]) == ntpath.normcase(sys.executable)
        and ntpath.normcase(base) != ntpath.normcase(sys.executable)
    ):
        # A Windows venv Python is a redirector that starts the real interpreter
        # under a different PID. CPython's multiprocessing uses the base binary
        # and __PYVENV_LAUNCHER__ to retain the venv and get the actual child PID
        # (bpo-35797). Do the same for processes whose identity we record.
        cmd = [base, *cmd[1:]]
        env = kwargs.get("env")
        kwargs["env"] = {
            **(os.environ if env is None else env),
            "__PYVENV_LAUNCHER__": sys.executable,
        }
    flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    try:
        # An OpenSSH session on Windows puts its processes in a job that is closed (killing
        # them) when the session ends; leave it when the job allows that.
        return subprocess.Popen(cmd, creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:
        return subprocess.Popen(cmd, creationflags=flags, **kwargs)


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Whether a server could listen on this port now.

    POSIX: SO_REUSEADDR, as a server sets it, so closed connections in TIME_WAIT do not count.
    Windows: SO_REUSEADDR would succeed even on a port in use; SO_EXCLUSIVEADDRUSE refuses it.
    """
    with socket.socket() as s:
        if WINDOWS:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def can_print(text: str, stream: Any = None) -> bool:
    """Whether ``text`` can be written to the stream (a Windows pipe may be cp1252)."""
    encoding = getattr(stream or sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


@contextlib.contextmanager
def high_res_timer() -> Iterator[None]:
    """Windows: 1 ms timer resolution while the agent runs.

    By default Windows wakes sleeping threads every 15.6 ms, so ``Event.wait`` in the 60 Hz
    worker loop (16.7 ms period) and the preview's 5 ms polls land up to a period late.
    ``timeBeginPeriod(1)`` is what media players and games use; Windows restores the default when
    the process exits. Linux and macOS already sleep with sub-millisecond precision.
    """
    if not WINDOWS:
        yield
        return
    import ctypes

    winmm = ctypes.WinDLL("winmm")  # type: ignore[attr-defined]
    ok = winmm.timeBeginPeriod(1) == 0  # TIMERR_NOERROR
    try:
        yield
    finally:
        if ok:
            winmm.timeEndPeriod(1)


BACKGROUND_NICE = 10  # Linux niceness of save/encode threads
_QOS_CLASS_UTILITY = 0x11  # macOS <sys/qos.h>
_THREAD_PRIORITY_BELOW_NORMAL = -1  # Windows


def lower_current_thread_priority() -> bool:
    """Let the calling thread (dataset save/encoding) yield the CPU to the 60 Hz control loop.

    Linux: per-thread niceness. macOS: the thread's QoS class (``setpriority`` there would take
    the thread id for a process id). Windows: ``SetThreadPriority``. True if it took effect.
    """
    import ctypes

    try:
        if sys.platform.startswith("linux"):
            import threading

            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), BACKGROUND_NICE)
            return True
        if sys.platform == "darwin":
            libc = ctypes.CDLL(None)
            return libc.pthread_set_qos_class_self_np(_QOS_CLASS_UTILITY, 0) == 0
        if WINDOWS:
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
            # The current-thread pseudo handle is (HANDLE)-2: as a 32-bit int it is invalid.
            kernel32.GetCurrentThread.restype = wintypes.HANDLE
            kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
            thread = kernel32.GetCurrentThread()
            return bool(kernel32.SetThreadPriority(thread, _THREAD_PRIORITY_BELOW_NORMAL))
    except (AttributeError, OSError):
        pass
    return False


def replace(src: Path, dst: Path, attempts: int = 20, delay_s: float = 0.05) -> None:
    """``os.replace`` that waits for a short-lived lock on Windows.

    Windows refuses to replace a file another process has open (a virus scanner, or the panel
    reading a dataset's metadata at that moment) with PermissionError; POSIX never does.
    """
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not WINDOWS or attempt == attempts - 1:
                raise
            time.sleep(delay_s)


def lower_process_priority() -> None:
    """Let this process yield the CPU to others (background jobs)."""
    with contextlib.suppress(OSError):
        if WINDOWS:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000)  # below normal
        else:
            os.nice(10)


def raise_open_file_limit(target: int = 65536) -> int | None:
    """Lift the soft limit on open files towards the hard limit (POSIX); returns the new limit.

    Linux starts many services at 1024. Idle connections from another local process used them
    all, after which the panel and the job queue failed with "Too many open files"."""
    try:
        import resource
    except ImportError:  # Windows has no such limit to lift
        return None
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        wanted = target if hard == resource.RLIM_INFINITY else min(target, hard)
        if soft != resource.RLIM_INFINITY and soft < wanted:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
            return wanted
        return soft
    except (OSError, ValueError):
        return None


def read_text(path: Path, attempts: int = 20, delay_s: float = 0.05) -> str:
    """The whole file, also while another thread replaces it.

    Windows refuses to open it at that moment with PermissionError; on POSIX that error is a
    matter of rights, and a second try would not help.
    """
    for attempt in range(attempts):
        try:
            return path.read_bytes().decode("utf-8")
        except PermissionError:
            if not WINDOWS or attempt == attempts - 1:
                raise
            time.sleep(delay_s)
    raise ValueError("attempts must be at least 1")


def flush_to_disk(path: Path) -> None:
    """``fsync`` a file or (POSIX) a directory, so it survives a power cut."""
    is_dir = path.is_dir()
    if is_dir and os.name == "nt":
        return  # directories cannot be opened on Windows
    # Windows only flushes handles that are open for writing.
    fd = os.open(path, os.O_RDONLY if os.name != "nt" else os.O_RDWR)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_text(path: Path, text: str, *, durable: bool = True) -> None:
    """Write a whole file or nothing: a crash never leaves half a file.

    ``durable`` also flushes the data to the disk before the switch (``fsync``), so a power cut
    keeps the new file. That can take seconds on a slow SD card or a busy disk: pass False from
    the worker thread, which must not stall the control loop."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, prefix=f".{path.name}.", encoding="utf-8", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            if durable:
                os.fsync(stream.fileno())
        replace(temporary, path)
        if durable:  # the rename itself must survive a power cut too
            with contextlib.suppress(OSError):
                flush_to_disk(path.parent)
    finally:
        if temporary is not None:
            with contextlib.suppress(FileNotFoundError):
                temporary.unlink()

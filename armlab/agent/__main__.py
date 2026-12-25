"""Start the device agent: hardware worker thread + FastAPI server on 127.0.0.1."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from armlab import config, oscompat, paths
from armlab.cli.daemon import STOP_TOKEN_ENV, check_scene, update_agent_record
from armlab.config import DEFAULT_PORT, load_safety, port_number

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime


def _once_per_record(record: logging.LogRecord, attr: str, decide) -> bool:
    """One verdict per record, however many handlers ask. The console and the file share a
    filter: asked twice, the second handler saw "the same message again" and the log file lost the
    first of every warning and error, keeping only the later repeat summaries."""
    verdict = getattr(record, attr, None)
    if verdict is None:
        verdict = decide(record)
        setattr(record, attr, verdict)
    return verdict


class _RateLimitFilter(logging.Filter):
    """Collapse LeRobot's per-tick "had to be clamped" warning (60/s during fast moves, each one a
    multi-line dict) into one summary line every ``interval_s``."""

    PREFIX = "Relative goal position magnitude had to be clamped"

    def __init__(self, interval_s: float = 5.0) -> None:
        super().__init__()
        self.interval_s = interval_s
        self._last = 0.0
        self._suppressed = 0

    def filter(self, record: logging.LogRecord) -> bool:
        return _once_per_record(record, "_armlab_rate", self._decide)

    def _decide(self, record: logging.LogRecord) -> bool:
        if not str(record.msg).startswith(self.PREFIX):
            return True
        now = time.monotonic()
        if now - self._last < self.interval_s:
            self._suppressed += 1
            return False
        record.msg = (
            "LeRobot clamped a goal by max_relative_target "
            f"({self._suppressed} more in the last {self.interval_s:.0f} s)"
        )
        record.args = ()
        self._last = now
        self._suppressed = 0
        return True


class _RepeatFilter(logging.Filter):
    """Collapse identical warnings/errors repeated within ``window_s`` into one summary.

    A pulled USB cable once logged hundreds of identical lines per second (a 2.7 GB log file).
    """

    def __init__(self, window_s: float = 5.0) -> None:
        super().__init__()
        self.window_s = window_s
        self._seen: dict[tuple[str, str], tuple[float, int]] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        return _once_per_record(record, "_armlab_repeat", self._decide)

    def _decide(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        key = (record.name, str(record.msg))
        now = time.monotonic()
        last, suppressed = self._seen.get(key, (0.0, 0))
        if now - last < self.window_s:
            self._seen[key] = (last, suppressed + 1)
            return False
        if suppressed:
            record.msg = f"{record.msg} [{suppressed} identical messages suppressed]"
        self._seen[key] = (now, 0)
        if len(self._seen) > 1000:
            self._seen.clear()
        return True


LOG_MAX_BYTES = 20 * 1024 * 1024
LOG_BACKUPS = 5


def _setup_logging(log_dir: Path | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_dir / "agent.log",
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUPS,
                encoding="utf-8",
            )
        )
    limiter = _RateLimitFilter()
    repeats = _RepeatFilter()
    for h in handlers:
        h.addFilter(limiter)
        h.addFilter(repeats)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    _quiet_http_clients()


def _quiet_http_clients() -> None:
    """They log the address of every request, and downloads are redirected to signed links."""
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)


def add_serve_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--device",
        default=None,
        help="device name (from ~/.config/armlab/devices or built-in 'mock') or a YAML path; "
        "default: default_device in config.yaml, or the only configured device",
    )
    p.add_argument(
        "--safety",
        type=Path,
        default=None,
        help="safety YAML (default: ~/.config/armlab/safety.yaml if present, else built-in)",
    )
    p.add_argument("--port", type=port_number, default=None, help="override server.port")
    p.add_argument("--sim", action="store_true", help="use a simulated follower")
    p.add_argument(
        "--scene",
        default=None,
        help="what is on the simulated table: cube, pencil or one of your scenes "
        "(with --sim; it is kept)",
    )
    p.add_argument("--mock-fault", default=None, help="comma-separated mock faults")
    p.add_argument("--mock-setup", action="store_true", help=argparse.SUPPRESS)
    p.add_argument(
        "--log-dir",
        default=None,
        help="log directory (default: ~/.local/state/armlab/logs); '' disables the file log",
    )


def _want_browser(choice: bool | None) -> bool:
    """None = auto: only with a local display, never inside an SSH session."""
    if choice is not None:
        return choice
    if os.environ.get("SSH_CONNECTION"):
        return False
    return sys.platform in ("darwin", "win32") or bool(
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    )


def _agent_server(config, on_started, release, stop):
    """uvicorn.Server that returns after a SIGTERM/SIGINT instead of dying.

    uvicorn (0.29+) catches the signal, shuts the server down, then raises the same signal again
    with the original handler. For SIGTERM that default action kills the process at once, so
    the ``finally`` below never parked the arm or released the torque: after `armlab stop`'s
    signal fallback, a systemd stop or a plain `kill`, the follower stayed locked in place.

    ``release`` (park the arm, let go of the hardware) runs while the server still answers: the
    arm moves, so the panel's E-STOP must reach it. A second Ctrl-C runs ``stop``: the arm is not
    parked, a recording is still written. A third one leaves without waiting.
    """
    import asyncio
    import contextlib
    import signal
    import threading

    import uvicorn
    from uvicorn.server import HANDLED_SIGNALS

    log = logging.getLogger("armlab.agent")

    class AgentServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                on_started()

        again = 0  # Ctrl-C after the end began, however it began

        def handle_exit(self, sig, frame):
            if self.should_exit and sig == signal.SIGINT:
                self.again += 1
                self.force_exit = self.again > 1
            self.should_exit = True

        async def shutdown(self, sockets=None):
            work = threading.Thread(target=release, name="armlab-release", daemon=True)
            work.start()
            told = False
            while work.is_alive() and not self.force_exit:
                if self.again:
                    if not told:
                        log.warning("stopping the arm; Ctrl-C once more leaves without waiting")
                        told = True
                    stop()  # each time: the park may begin only after the first one
                await asyncio.sleep(0.05)
            await super().shutdown(sockets=sockets)

        @contextlib.contextmanager
        def capture_signals(self):
            if threading.current_thread() is not threading.main_thread():
                yield
                return
            original = {sig: signal.signal(sig, self.handle_exit) for sig in HANDLED_SIGNALS}
            try:
                yield
            finally:
                for sig, handler in original.items():
                    signal.signal(sig, handler)
            # deliberately no signal.raise_signal(): serve() goes on to clean up

    return AgentServer(config)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m armlab.agent", description=__doc__)
    add_serve_arguments(p)
    return serve(p, p.parse_args(argv))


def serve(p: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    try:
        entry = paths.resolve_start_device(args.device)
    except paths.DeviceNotFound as exc:
        p.error(str(exc))
    if args.log_dir is None:
        log_dir: Path | None = paths.default_log_dir()
    else:
        log_dir = Path(args.log_dir).expanduser() if args.log_dir else None
    _setup_logging(log_dir)
    log = logging.getLogger("armlab.agent")

    safety_path = args.safety or paths.user_safety_file()
    try:
        if getattr(args, "sim", False) and entry is None:
            raise ValueError(
                "--sim requires a device profile; use --device sim or run armlab setup"
            )
        device = (
            config.selected_device(entry.path, sim=getattr(args, "sim", False)) if entry else None
        )
        if device and device.is_sim and not config.sim_available():
            raise ValueError(config.SIM_INSTALL)
        safety = load_safety(safety_path)
        if (scene := getattr(args, "scene", None)) is not None:
            from armlab.sim import settings as sim_settings

            check_scene(scene, bool(device and device.is_sim))
            sim_settings.save(paths.sim_settings_file(entry), scene=scene)
    except (ValidationError, ValueError, OSError) as exc:  # YAML errors are ValueErrors
        p.error(f"cannot start: {exc}")  # a message, not a traceback
    log.info(
        "device file %s; safety %s; logs %s",
        entry.path if entry else "first-time setup",
        safety_path or "built-in defaults",
        log_dir or "off",
    )
    port = args.port or (device.server.port if device else DEFAULT_PORT)
    host = device.server.host if device else "127.0.0.1"
    mock_setup = getattr(args, "mock_setup", False)
    if mock_setup and device is not None:
        p.error("--mock-setup requires an empty device configuration")

    faults: frozenset[str] = frozenset()
    if args.mock_fault:
        if not (mock_setup or (device and device.is_mock)):
            p.error("--mock-fault only works with mock devices")
        from armlab.hw.mock import parse_faults

        try:
            faults = parse_faults(args.mock_fault)
        except ValueError as exc:
            p.error(str(exc))

    from armlab.agent.runtime import AgentRuntime
    from armlab.setupmode import MockBench, Wizard

    # Set by `armlab start` for `armlab stop`; removed so child processes do not inherit it.
    stop_token = os.environ.pop(STOP_TOKEN_ENV, None)

    def identity_changed(entry, mode, generation):
        update_agent_record(entry, mode, generation, port=port, token=stop_token, sim=runtime.sim)

    if entry is not None:
        runtime = AgentRuntime.running(
            entry,
            safety,
            faults,
            on_mode_change=identity_changed,
            sim=bool(device and device.is_sim),
        )
    else:
        wizard = MockBench().wizard(persist_mock=True) if mock_setup else Wizard()
        runtime = AgentRuntime(
            wizard=wizard, safety=safety, faults=faults, on_mode_change=identity_changed
        )
    return serve_runtime(
        runtime,
        host=host,
        port=port,
        stop_token=stop_token,
        open_browser=getattr(args, "open_browser", False),
    )


def serve_runtime(
    runtime: AgentRuntime,
    *,
    host: str,
    port: int,
    open_browser: bool | None,
    stop_token: str | None = None,
    exit_on_stdin: bool = False,
    announce_setup: bool = False,
) -> int:
    """Shared server, pairing credential, timers and shutdown for both startup modes."""
    import threading

    import uvicorn

    from armlab.cli import doctor, panel
    from armlab.gcutil import freeze_startup_objects, install_gc_monitor
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions

    log = logging.getLogger("armlab.agent")
    assert runtime.safety is not None
    sessions = PanelSessions()
    app = create_app(
        runtime,
        ping_timeout_s=runtime.safety.client_ping_timeout_s,
        stop_token=stop_token,
        sessions=sessions,
        doctor_report=lambda: doctor.report(
            runtime.device_spec(), serving_port=port, redact=True, sim=runtime.sim
        ),
    )
    credential = panel.key_file(port)
    key_written = False
    released = False

    def release() -> None:
        nonlocal released
        released = True
        runtime.shutdown()

    def stop() -> None:
        if runtime.mode_info()["mode"] == "run":  # setup moves nothing by itself
            runtime.request_stop("exit")

    def on_started() -> None:
        nonlocal key_written
        if stop_token is not None:
            from armlab.cli.daemon import pid_file

            # The parent publishes its own record before the panel credential is ready.
            deadline = time.monotonic() + 2
            while not pid_file().is_file() and time.monotonic() < deadline:
                time.sleep(0.02)
            update_agent_record(
                runtime.entry,
                runtime.mode_info()["mode"],
                runtime.generation,
                port=port,
                token=stop_token,
                sim=runtime.sim,
            )
        oscompat.atomic_write_text(credential, json.dumps({"host": host, "key": sessions.key}))
        key_written = True
        if _want_browser(open_browser):
            threading.Thread(
                target=panel.run,
                args=(argparse.Namespace(port=port, local_port=None, url=False),),
                name="armlab-browser",
                daemon=True,
            ).start()
        elif announce_setup:
            print(f"Setup is running. Open it with: armlab panel --port {port}")

    try:  # import now so the encoder's modules are part of the frozen start-up set
        import cv2  # noqa: F401
    except ImportError:
        log.warning("OpenCV missing: camera preview will not work")
    oscompat.raise_open_file_limit()
    install_gc_monitor()
    freeze_startup_objects()  # before any thread starts: a full GC took 321 ms on a Jetson Orin
    # Windows: 1 ms timer resolution for the 60 Hz loop until the arm is parked (oscompat).
    with oscompat.high_res_timer():
        try:
            runtime.start()
            log.info(
                "arm-lab agent: device=%s host=%s port=%s faults=%s",
                runtime.entry.name if runtime.entry else "setup",
                host,
                port,
                sorted(runtime.faults) or "-",
            )
            # Open MJPEG streams never end by themselves. A graceful-shutdown timeout
            # lets the worker park the arm and close the dataset.
            server = _agent_server(
                uvicorn.Config(
                    app,
                    host=host,
                    port=port,
                    log_level="info",
                    proxy_headers=False,
                    # One line per request filled the never-rotated console log at 13.8 MiB/s under
                    # load; refusals and errors are logged by the app itself.
                    access_log=False,
                    timeout_graceful_shutdown=2,
                ),
                on_started,
                release,
                stop,
            )
            # Same path as SIGTERM/Ctrl-C: the worker parks the arm, then uvicorn stops.
            app.state.request_exit = lambda: setattr(server, "should_exit", True)
            if exit_on_stdin:
                from armlab.setupserver import exit_when_closed

                threading.Thread(
                    target=exit_when_closed,
                    args=(sys.stdin, app.state.request_exit),
                    name="armlab-hangup",
                    daemon=True,
                ).start()
            server.run()
        finally:
            if key_written:
                try:
                    if (
                        json.loads(credential.read_text(encoding="utf-8")).get("key")
                        == sessions.key
                    ):
                        credential.unlink()
                except (OSError, ValueError):
                    log.warning("could not remove the local panel credential")
            sessions.clear()
            if not released:  # the server never started
                runtime.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

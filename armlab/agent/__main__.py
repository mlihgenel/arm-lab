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

from pydantic import ValidationError

from armlab import oscompat, paths
from armlab.cli.daemon import STOP_TOKEN_ENV
from armlab.config import load_device, load_safety, port_number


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
    p.add_argument("--mock-fault", default=None, help="comma-separated mock faults")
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


def _agent_server(config, on_started):
    """uvicorn.Server that returns after a SIGTERM/SIGINT instead of dying.

    uvicorn (0.29+) catches the signal, shuts the server down, then raises the same signal again
    with the original handler. For SIGTERM that default action kills the process at once, so
    the ``finally`` below never parked the arm or released the torque: after `armlab stop`'s
    signal fallback, a systemd stop or a plain `kill`, the follower stayed locked in place.
    """
    import contextlib
    import signal
    import threading

    import uvicorn
    from uvicorn.server import HANDLED_SIGNALS

    class AgentServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                on_started()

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
            # deliberately no signal.raise_signal(): serve() goes on to park the arm

    return AgentServer(config)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m armlab.agent", description=__doc__)
    add_serve_arguments(p)
    return serve(p, p.parse_args(argv))


def serve(p: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    try:
        entry = paths.resolve_device(args.device)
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
        device = load_device(entry.path)
        safety = load_safety(safety_path)
    except (ValidationError, ValueError, OSError) as exc:  # YAML errors are ValueErrors
        p.error(f"cannot start: {exc}")  # a message, not a traceback
    log.info(
        "device file %s; safety %s; logs %s",
        entry.path,
        safety_path or "built-in defaults",
        log_dir or "off",
    )
    port = args.port or device.server.port

    faults: frozenset[str] = frozenset()
    if args.mock_fault:
        if not device.is_mock:
            p.error("--mock-fault only works with mock devices")
        from armlab.hw.mock import parse_faults

        try:
            faults = parse_faults(args.mock_fault)
        except ValueError as exc:
            p.error(str(exc))

    from armlab.cli import doctor, panel
    from armlab.hw.factory import backend_versions, build_backends, build_dataset_factory
    from armlab.jobs import Store
    from armlab.jobs.manager import JobManager
    from armlab.web.app import create_app
    from armlab.web.sessions import PanelSessions
    from armlab.worker import Worker

    follower, leader, camera = build_backends(device, faults)
    rest_path = paths.rest_pose_file(entry)
    store = Store()
    worker = Worker(
        device,
        safety,
        follower,
        leader,
        camera,
        versions=backend_versions(device),
        rest_path=rest_path,
        dataset_factory=build_dataset_factory(device, follower, faults),
        dataset_busy=lambda name: jobs.dataset_busy(name),  # no file reads on the control thread
        dataset_guard=lambda name: jobs.exclusive(name),
    )
    jobs = JobManager(store, recording=worker.recording_dataset)
    # Set by `armlab start` for `armlab stop`; removed so child processes do not inherit it.
    stop_token = os.environ.pop(STOP_TOKEN_ENV, None)
    sessions = PanelSessions()
    app = create_app(
        worker,
        ping_timeout_s=safety.client_ping_timeout_s,
        stop_token=stop_token,
        jobs=jobs,
        sessions=sessions,
        doctor_report=lambda: doctor.report(str(entry.path), serving_port=port, redact=True),
    )
    credential = panel.key_file(port)
    host = device.server.host
    key_written = False

    def on_started() -> None:
        import argparse
        import threading

        nonlocal key_written
        oscompat.atomic_write_text(credential, json.dumps({"host": host, "key": sessions.key}))
        key_written = True
        if _want_browser(getattr(args, "open_browser", False)):
            threading.Thread(
                target=panel.run,
                args=(argparse.Namespace(port=port, local_port=None, url=False),),
                name="armlab-browser",
                daemon=True,
            ).start()

    import uvicorn

    from armlab.gcutil import freeze_startup_objects, install_gc_monitor

    try:  # import now so the encoder's modules are part of the frozen start-up set
        import cv2  # noqa: F401
    except ImportError:
        log.warning("OpenCV missing: camera preview will not work")
    oscompat.raise_open_file_limit()
    install_gc_monitor()
    freeze_startup_objects()  # before any thread starts: a full GC took 321 ms on the Orin
    # Windows: 1 ms timer resolution for the 60 Hz loop until the arm is parked (oscompat).
    with oscompat.high_res_timer():
        worker.start()
        jobs.start()
        log.info(
            "arm-lab agent: device=%s host=%s port=%s faults=%s",
            device.name,
            device.server.host,
            port,
            sorted(faults) or "-",
        )
        # Open MJPEG streams never end by themselves: without a graceful-shutdown timeout uvicorn
        # waits for them forever and the worker never gets to park the arm / close the dataset.
        server = _agent_server(
            uvicorn.Config(
                app,
                host=device.server.host,
                port=port,
                log_level="info",
                proxy_headers=False,
                # One line per request filled the never-rotated console log at 13.8 MiB/s under
                # load; refusals and errors are logged by the app itself.
                access_log=False,
                timeout_graceful_shutdown=2,
            ),
            on_started,
        )
        # Same path as SIGTERM/Ctrl-C: uvicorn stops, then the worker parks the arm below.
        app.state.request_exit = lambda: setattr(server, "should_exit", True)
        try:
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
            jobs.stop()  # running jobs go on by themselves
            worker.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

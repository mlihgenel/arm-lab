"""Run the agent in the background: ``armlab start|stop|restart|status|logs``.

The agent runs with the Python that runs this command (the same environment, conda or venv),
detached so closing the terminal or SSH connection does not stop it. Pid, port, stop token and
console output live in the state folder (``armlab.paths.state_dir``).

``stop`` works the same on Linux, macOS and Windows: it asks the agent over its loopback API
(with the token from the pid file) to shut down, which parks the arm and closes any dataset.
Only if the agent does not answer does it fall back to SIGTERM (POSIX; Windows has no signal the
agent could handle) and, after the timeout, to a hard kill.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from armlab import __version__, config, oscompat, paths
from armlab.cli.panel import local_opener, local_request
from armlab.config import DEFAULT_PORT, port_number

# The first start in a new LeRobot environment took 23 s on a laptop, and only about 1 s later.
START_TIMEOUT_S = 120.0
START_NOTICE_S = 3.0  # after this long, say that it still works
STOP_TIMEOUT_S = 330.0  # longer than the agent waits for a running save (worker.py)
STOP_TOKEN_ENV = "ARMLAB_STOP_TOKEN"  # passed to the agent by `start`
STOP_TOKEN_HEADER = "X-Armlab-Stop-Token"  # sent back by `stop` (see web/app.py)


def add_start_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--device", default=None, help="device name or YAML path")
    p.add_argument("--port", type=port_number, default=None, help="override server.port")
    p.add_argument("--safety", default=None, help="safety YAML")
    p.add_argument("--sim", action="store_true", help="use a simulated follower")
    p.add_argument(
        "--scene",
        default=None,
        help="what is on the simulated table: cube, pencil or one of your scenes "
        "(with --sim; it is kept)",
    )
    p.add_argument("--mock-setup", action="store_true", help=argparse.SUPPRESS)


def pid_file() -> Path:
    return paths.state_dir() / "agent.json"


def console_log() -> Path:
    return paths.default_log_dir() / "agent-console.log"


AGENT_COMMAND = "armlab.agent"


def _read_pid() -> dict | None:
    """The recorded agent, unless that process is gone or is now some other program.

    After a power cut the PID in a stale ``agent.json`` can belong to an unrelated process:
    ``stop`` then terminated it and ``start`` refused to run. The command and the start time
    recorded at start must still match. When the process table cannot be read the record is
    kept (``info["verified"]`` is False) and nothing may be signalled on its word."""
    try:
        info = json.loads(pid_file().read_text(encoding="utf-8"))
        pid = int(info["pid"])
        alive = oscompat.pid_alive(pid)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not alive:
        return None
    same = oscompat.same_process(pid, AGENT_COMMAND, info.get("identity"))
    if same is False:
        return None
    info["verified"] = same is True
    return info


def status_json(port: int, timeout: float = 2.0) -> dict | None:
    try:
        return local_request(port, "/api/status", timeout=timeout)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        # never through an http_proxy: a loopback agent is asked directly
        with local_opener().open(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def this_copy() -> str:
    """This arm-lab among others on the computer: a source checkout, an earlier version, or the
    same version before it was installed again."""
    package = Path(__file__).resolve().parent.parent
    try:
        installed = (package / "__init__.py").stat().st_mtime_ns
    except OSError:
        installed = 0
    return f"{package} {__version__} {installed}"


def _resolve(args: argparse.Namespace) -> tuple[paths.DeviceEntry, int]:
    from armlab.config import load_device

    entry = paths.resolve_start_device(args.device)
    return entry, args.port or load_device(entry.path).server.port


def requested_sim(entry: paths.DeviceEntry, sim: bool) -> bool:
    return config.selected_device(entry.path, sim=sim).is_sim


def check_scene(scene: str, sim: bool) -> None:
    """ValueError: the scene cannot be chosen, and why."""
    from armlab.sim.scenestore import SceneNotFound, SceneStore

    try:
        SceneStore().get(scene)
    except SceneNotFound as exc:
        raise ValueError(str(exc)) from None
    if not sim:
        raise ValueError("--scene is only for the simulated arm; add --sim")


def matching_sim(record: dict, sim: bool) -> bool:
    # Older agents only ran real or mock devices, so a missing field means non-simulation.
    return record.get("sim", False) is sim


def sim_conflict(record: dict) -> str:
    mode = "Simulation" if record.get("sim") is True else "non-simulation"
    return f"A {mode} agent is already running. Stop it before selecting another mode."


def update_agent_record(
    entry: paths.DeviceEntry | None,
    mode: str,
    generation: int,
    *,
    port: int,
    token: str | None,
    sim: bool,
) -> None:
    """Update only the daemon record belonging to this agent; foreground agents have no token."""
    if token is None:
        return
    path = pid_file()
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if (
            info.get("pid") != os.getpid()
            or info.get("port") != port
            or not secrets.compare_digest(str(info.get("stop_token", "")), token)
        ):
            raise OSError("agent record belongs to a different process")
        identity = info.get("identity")
        if identity is not None and identity != oscompat.process_identity(
            os.getpid(), AGENT_COMMAND
        ):
            raise OSError("agent process identity could not be verified")
        info.update(
            mode=mode,
            generation=generation,
            device=entry.name if entry else None,
            device_path=str(entry.path.resolve()) if entry else None,
        )
        if sim or "sim" in info:
            info["sim"] = sim
        oscompat.atomic_write_text(path, json.dumps(info))
    except (ValueError, AttributeError, TypeError, OSError) as exc:
        raise OSError(f"could not update the agent record: {exc}") from exc


def _forget(pid: int) -> None:
    """Remove agent.json only if it still describes ``pid`` (never another start's record)."""
    try:
        recorded = json.loads(pid_file().read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return
    if recorded == pid:
        pid_file().unlink(missing_ok=True)


def start(args: argparse.Namespace) -> int:
    # Two starts at once both launched an agent; the loser exited and deleted the winner's
    # record, leaving a running agent that `status` and `stop` could not see.
    from armlab.jobs import _file_lock

    with _file_lock(paths.state_dir() / "agent-start.lock"):
        return _start(args)


def _start(args: argparse.Namespace) -> int:
    running = _read_pid()
    try:
        entry, port = _resolve(args)
        sim = requested_sim(entry, getattr(args, "sim", False))
        if (scene := getattr(args, "scene", None)) is not None:
            check_scene(scene, sim)
    except (paths.DeviceNotFound, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if running:
        if not matching_sim(running, sim):
            print(f"error: {sim_conflict(running)}", file=sys.stderr)
            return 1
        if sim:
            recorded = running.get("device_path")
            if not recorded or Path(recorded).resolve() != entry.path.resolve():
                print("error: a different simulation profile is already running", file=sys.stderr)
                return 1
            snap = status_json(int(running["port"]), timeout=1.0)
            if not running.get("verified", True) or snap is None or not matching_sim(snap, sim):
                print("error: cannot verify the running simulation agent", file=sys.stderr)
                return 1
            if scene is not None and snap.get("sim_scene") != scene:
                print(
                    f"error: the simulation is running with the {snap.get('sim_scene')} scene; "
                    "choose the scene on its Operate page, or run armlab stop first",
                    file=sys.stderr,
                )
                return 1
        print(f"Agent already running (pid {running['pid']}, port {running['port']}).")
        if running.get("copy") != this_copy():
            print("It belongs to another copy of arm-lab. To use this one, run armlab stop first.")
        return 0
    if sim and not config.sim_available():
        print(f"error: {config.SIM_INSTALL}", file=sys.stderr)
        return 2
    mock_setup = getattr(args, "mock_setup", False)
    if mock_setup and not paths.needs_setup():
        print("error: --mock-setup requires an empty device configuration", file=sys.stderr)
        return 2
    existing = status_json(port, timeout=0.5)
    if existing is not None:
        if existing.get("type") == "status":  # an agent started some other way (service?)
            if not matching_sim(existing, sim):
                print(f"error: {sim_conflict(existing)}", file=sys.stderr)
                return 1
            if sim:
                print("error: cannot verify the simulation profile on this port", file=sys.stderr)
                return 1
            print(f"An agent already answers on port {port} (state {existing.get('state')}).")
            return 0
        print(f"error: something else answers on port {port}; pass --port", file=sys.stderr)
        return 1
    cmd = [*oscompat.module_command("armlab.agent"), "--port", str(port)]
    cmd += ["--device", str(entry.path)]
    if mock_setup:
        cmd += ["--mock-setup"]
    if sim:
        cmd += ["--sim"]
    if scene is not None:
        cmd += ["--scene", scene]
    if args.safety:
        cmd += ["--safety", str(args.safety)]
    log = console_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    # UTF-8 console log on every OS (a redirected Windows console would use the ANSI code page).
    env = {**os.environ, STOP_TOKEN_ENV: token, "PYTHONIOENCODING": "utf-8"}
    with log.open("w", encoding="utf-8") as out:
        proc = oscompat.detached_popen(
            cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env
        )
    pid_file().parent.mkdir(parents=True, exist_ok=True)
    info = {
        "pid": proc.pid,
        "port": port,
        "device": entry.name,
        "device_path": str(entry.path.resolve()),
        "copy": this_copy(),
        "mode": "run",
        "sim": sim,
        "generation": 0,
        "stop_token": token,
        "identity": oscompat.process_identity(proc.pid, AGENT_COMMAND),
    }
    oscompat.atomic_write_text(pid_file(), json.dumps(info))
    try:
        return _wait_for_agent(proc, port, sim, entry.name, log)
    except KeyboardInterrupt:
        print(
            "\nInterrupted. The agent may still be starting; `armlab stop` ends it.",
            file=sys.stderr,
        )
        return 130


def _wait_for_agent(
    proc: subprocess.Popen, port: int, sim: bool, device_label: str, log: Path
) -> int:
    """Until the agent answers; the exit code of `armlab start`."""
    began = time.monotonic()
    noticed = False
    while time.monotonic() - began < START_TIMEOUT_S:
        if proc.poll() is not None:
            _forget(proc.pid)
            print("error: the agent exited while starting:", file=sys.stderr)
            print(_tail(log, 20), file=sys.stderr)
            return 1
        snap = status_json(port, timeout=0.5)
        if snap is not None:
            if not matching_sim(snap, sim):
                print(f"error: {sim_conflict(snap)}", file=sys.stderr)
                return 1
            print(
                f"Agent running (pid {proc.pid}, device {device_label}, http://127.0.0.1:{port})."
            )
            print(f"Open the panel with armlab panel --port {port}.")
            return 0
        if not noticed and time.monotonic() - began >= START_NOTICE_S:
            noticed = True
            print("Still starting. The first time can take a minute.", flush=True)
        time.sleep(0.3)
    print(f"warning: no answer on port {port} after {START_TIMEOUT_S:.0f} s; see {log}")
    return 1


def request_shutdown(port: int, token: str, timeout: float = 3.0) -> bool:
    """Ask the agent to shut down cleanly; True if it accepted."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/shutdown",
        data=b"",
        method="POST",
        headers={STOP_TOKEN_HEADER: token},
    )
    try:
        with local_opener().open(req, timeout=timeout) as r:
            return r.status == 202
    except (OSError, ValueError):
        return False


def stop(args: argparse.Namespace) -> int:
    info = _read_pid()
    if not info:
        pid_file().unlink(missing_ok=True)
        print("Agent is not running.")
        return 0
    if getattr(args, "sim_only", False) and not matching_sim(info, True):
        print(f"error: {sim_conflict(info)}", file=sys.stderr)
        return 1
    pid = int(info["pid"])
    snap = status_json(int(info["port"]), timeout=1.0) or {}
    if getattr(args, "sim_only", False) and snap and not matching_sim(snap, True):
        print("error: cannot verify the running simulation agent", file=sys.stderr)
        return 1
    print(f"Stopping agent (pid {pid}); it parks the arm before exiting...")
    if (snap.get("job") or {}).get("dataset"):
        print("A recording is open: waiting for the dataset to be saved (can take minutes).")
    token = info.get("stop_token")
    # The API only answers the agent that holds the token: safe even if the PID is uncertain.
    asked = bool(token) and request_shutdown(int(info["port"]), token)
    verified = info.get("verified", True)
    if not asked:
        if not verified:
            print(
                f"error: process {pid} could not be identified as the agent and does not answer; "
                f"nothing was signalled. Check it yourself, then remove {pid_file()}",
                file=sys.stderr,
            )
            return 1
        if not oscompat.send_terminate(pid):
            print(
                "warning: the agent does not answer and this system has no signal it could "
                "handle; waiting for it, then it is killed without parking the arm",
                file=sys.stderr,
            )
    end = time.monotonic() + getattr(args, "timeout", STOP_TIMEOUT_S)
    while time.monotonic() < end:
        # An ended agent keeps its pid while the `armlab open` that started it is still there.
        ended = oscompat.same_process(pid, AGENT_COMMAND, info.get("identity")) is False
        if ended or not oscompat.pid_alive(pid):
            pid_file().unlink(missing_ok=True)
            print("Stopped.")
            return 0
        time.sleep(0.3)
    # The PID may have been reused while we waited: kill only the very process recorded.
    if oscompat.same_process(pid, AGENT_COMMAND, info.get("identity")) is not True:
        print(
            f"error: the agent did not exit in time and process {pid} can no longer be "
            "identified as it; nothing was killed",
            file=sys.stderr,
        )
        return 1
    print("warning: the agent did not exit in time; killing it", file=sys.stderr)
    oscompat.hard_kill(pid)
    pid_file().unlink(missing_ok=True)
    return 1


def restart(args: argparse.Namespace) -> int:
    running = _read_pid()
    running_sim = bool(running and running.get("sim") is True)
    sim = running_sim or getattr(args, "sim", False)
    if not sim and getattr(args, "device", None) is not None:
        # An explicitly selected simulation profile must also be protected. Other profile
        # errors belong to start, after the usual stop has completed.
        try:
            sim = config.load_device(paths.resolve_device(args.device).path).is_sim
        except (paths.DeviceNotFound, OSError, ValueError):
            pass
    stop_args = argparse.Namespace(timeout=STOP_TIMEOUT_S)
    if (scene := getattr(args, "scene", None)) is not None:
        try:  # before the agent is stopped
            check_scene(scene, sim)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if sim:
        args = argparse.Namespace(**vars(args))
        args.sim = True
        if running_sim and getattr(args, "device", None) is None:
            args.device = running.get("device_path")
            if not args.device:
                print("error: cannot identify the simulation profile", file=sys.stderr)
                return 1
        try:
            entry, _ = _resolve(args)
            requested_sim(entry, True)
        except (paths.DeviceNotFound, OSError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if running and not running_sim:
            print(f"error: {sim_conflict(running)}", file=sys.stderr)
            return 1
        args.device = str(entry.path)
        stop_args.sim_only = True
    stopped = stop(stop_args)
    if stopped != 0:
        print("error: not starting again while the old agent may still run", file=sys.stderr)
        return stopped
    return start(args)


def _health_json(port: int) -> dict | None:
    try:
        with local_opener().open(f"http://127.0.0.1:{port}/api/health", timeout=0.5) as r:
            data = json.load(r)
            return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def status_report(device: str | None = None, port: int | None = None, *, sim: bool = False) -> dict:
    """Safe machine-readable launch probe. Only the daemon's own record proves profile identity."""
    from armlab.cli.launch_common import recording_status
    from armlab.web.sessions import PANEL_PROTOCOL

    entry = None
    profile_error = None
    setup_required = False
    configured_port = port
    wanted_sim = sim
    try:
        entry = paths.resolve_device(device)
        loaded = config.selected_device(entry.path, sim=sim)
        wanted_sim = loaded.is_sim
        configured_port = port or loaded.server.port
    except paths.DeviceNotFound as exc:
        # A genuinely absent profile is different from a bad config or an ambiguous default.
        setup_required = isinstance(exc, paths.NoDeviceConfigured)
        profile_error = (
            "No device profile configured."
            if setup_required
            else "Choose or fix the device profile."
        )
    except (OSError, ValueError):
        profile_error = "The device profile could not be read. Run armlab doctor."
    info = _read_pid()
    identity = None
    identity_path = None
    damaged = False
    if info is not None:
        known_port = info.get("port")
        if (
            isinstance(known_port, int)
            and not isinstance(known_port, bool)
            and 1 <= known_port <= 65535
        ):
            configured_port = known_port
        else:
            damaged = True
        path = info.get("device_path")
        if isinstance(path, str) and path and info.get("verified", True):
            identity_path = Path(path)
            identity = identity_path.stem
    probe_port = configured_port or DEFAULT_PORT
    snap = None if damaged else status_json(probe_port, timeout=0.5)
    if not isinstance(snap, dict) or snap.get("type") != "status":
        snap = None
    health = None if damaged else _health_json(probe_port)
    running = info is not None or snap is not None or bool(health and health.get("panel_protocol"))
    snap_mode = snap.get("mode") if snap else None
    health_mode = health.get("mode") if health else None
    mode = health_mode or snap_mode
    if mode is None and running:
        mode = "setup" if health and health.get("setup") else "run"
    snap_generation = snap.get("generation") if snap else None
    health_generation = health.get("generation") if health else None
    generation = health_generation if health_generation is not None else snap_generation
    transitioning = bool(
        (snap and snap.get("transitioning"))
        or (health and health.get("transitioning"))
        or (snap_mode and health_mode and snap_mode != health_mode)
        or (
            snap_generation is not None
            and health_generation is not None
            and snap_generation != health_generation
        )
    )
    actual_sim = (health or {}).get("sim", (snap or {}).get("sim", (info or {}).get("sim", False)))
    if (info is not None and not matching_sim(info, actual_sim)) or (
        snap is not None
        and health is not None
        and "sim" in snap
        and "sim" in health
        and snap["sim"] is not health["sim"]
    ):
        identity = None
        identity_path = None
    if transitioning or (
        info is not None
        and (
            (info.get("mode") is not None and mode != info["mode"])
            or (
                generation is not None
                and info.get("generation") is not None
                and generation != info["generation"]
            )
        )
    ):
        identity = None
        identity_path = None
    matches = None
    if (
        (device is not None or sim)
        and identity_path is not None
        and entry is not None
        and profile_error is None
    ):
        matches = identity_path.resolve() == entry.path.resolve() and actual_sim is wanted_sim
    occupied = damaged or running or not oscompat.port_free(probe_port)
    return {
        "version": __version__,
        "panel_protocol": PANEL_PROTOCOL,
        "running": running,
        "sim": actual_sim if running else False,
        "device": identity,
        "device_matches": matches,
        "port": probe_port,
        "port_in_use": occupied,
        "state": snap.get("state") if snap is not None else None,
        "recording": recording_status(snap) if running else False,
        "agent_version": (snap.get("versions") or {}).get("agent") if snap is not None else None,
        "agent_protocol": health.get("panel_protocol") if health else None,
        "setup": mode == "setup",
        "mode": mode,
        "transitioning": transitioning,
        "profile_available": entry is not None and profile_error is None,
        "setup_required": setup_required,
        "profile_error": profile_error,
        "error": "The agent record is damaged; check it on that computer." if damaged else None,
    }


def status(args: argparse.Namespace) -> int:
    if getattr(args, "json", False):
        data = status_report(
            getattr(args, "device", None),
            getattr(args, "port", None),
            sim=getattr(args, "sim", False),
        )
        print(json.dumps(data))
        return 0 if data["running"] else 3
    if (
        getattr(args, "device", None) is not None
        or getattr(args, "port", None) is not None
        or getattr(args, "sim", False)
    ):
        print("error: --device, --port and --sim require status --json", file=sys.stderr)
        return 2
    info = _read_pid()
    if not info:
        try:
            _, port = _resolve(argparse.Namespace(device=None, port=None))
        except (paths.DeviceNotFound, ValueError):
            port = None  # no device configured here: nothing to look for
        snap = status_json(port, timeout=0.5) if port else None
        if snap is not None and snap.get("type") == "status":
            print(
                f"An agent answers on port {port} (state {snap.get('state')}); it was not "
                "started by `armlab start` (a service, or by hand)."
            )
            return 0
        print("Agent is not running (start it with `armlab start`).")
        return 3
    snap = status_json(int(info["port"]))
    state = snap.get("state") if snap else "not answering"
    mode = " (Simulation)" if info.get("sim") is True else ""
    print(
        f"Agent running{mode}: pid {info['pid']}, device {info.get('device') or 'setup'}, "
        f"port {info['port']}, state {state}"
    )
    return 0


def logs(args: argparse.Namespace) -> int:
    path = paths.default_log_dir() / "agent.log"
    if not path.exists():
        path = console_log()
    if not path.exists():
        print(f"No log yet in {paths.default_log_dir()}.")
        return 1
    print(_tail(path, args.lines))
    if args.follow:
        try:
            _follow(path)
        except KeyboardInterrupt:
            pass
    return 0


def _follow(path: Path) -> None:
    """Print lines appended to the log. The file is opened only to read: Windows cannot rotate
    (rename) a log that another process holds open. After a rotation, start from the top."""
    pos = path.stat().st_size if path.exists() else 0
    while True:
        size = path.stat().st_size if path.exists() else 0
        if size < pos:
            pos = 0  # rotated: the new file is shorter
        if size > pos:
            with path.open("rb") as f:
                f.seek(pos)
                chunk = f.read()
            pos += len(chunk)
            print(chunk.decode("utf-8", errors="replace"), end="", flush=True)
        time.sleep(0.3)


def _tail(path: Path, n: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""

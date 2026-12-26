"""``armlab open``: choose where the panel runs: this computer, a remote device or the demo.

Nothing here is new machinery. It lists what already exists (device files, ``remotes.yaml``,
host aliases from ``~/.ssh/config``) and hands over to the commands that do the work:
``armlab start`` + ``armlab panel`` for this computer, ``armlab connect`` for a remote device.

* An agent that already runs is reused when it is the requested device and never stopped or
  replaced: stopping parks the arm, so it stays a deliberate ``armlab stop``.
* Keys, first-time host verification and everything else about SSH stay in the terminal and
  in ``~/.ssh/config``. ``targets.yaml`` (where datasets are sent) is not part of this list.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from armlab import camerasetup, paths
from armlab.cli.launch_common import LaunchError, recording_status, startup_lock
from armlab.config import port_number

BUSY_TIMEOUT_S = 30.0  # an agent that is alive and does not answer

LOCAL, REMOTE, DEMO, SETUP = "local", "remote", "demo", "setup"
Ask = Callable[[str], str]


@dataclass
class Choice:
    kind: str  # local | remote | demo | setup
    name: str
    label: str
    detail: str = ""
    source: str = ""  # where the entry comes from, for remote ones: remotes.yaml | ssh config


def ssh_aliases(config: Path | None = None) -> list[str]:
    """Plain ``Host`` names from an OpenSSH config, read as text and never run.

    Comments, ``Host=name``, patterns (``*``, ``?``) and negated names (``!name``) are handled;
    a name that is also negated on the same line is left out. Quoted names and ``Include``
    files are not followed: ``armlab open --remote NAME`` still takes any alias."""
    config = config or Path.home() / ".ssh" / "config"
    try:
        lines = config.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    names: list[str] = []
    for line in lines:
        match = re.match(r"\s*Host(?:\s+|\s*=\s*)(.+)$", line, flags=re.IGNORECASE)
        if not match:
            continue
        words = re.sub(r"(^|\s)#.*$", "", match.group(1)).split()
        negated = {w[1:] for w in words if w.startswith("!")}
        for name in words:
            if (
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name)
                and name not in negated
                and name not in names
            ):
                names.append(name)
    return names


def saved_remotes() -> dict[str, dict]:
    from armlab.cli.remote import load_remotes

    return load_remotes()


def choices(ssh_config: Path | None = None) -> list[Choice]:
    out: list[Choice] = []
    for entry in paths.list_devices():
        if entry.name == "mock" or (entry.builtin and entry.name == "sim"):
            continue
        out.append(Choice(LOCAL, entry.name, f"This Computer · {entry.name}", str(entry.path)))
    if (
        not out
    ):  # the panel offers the setup of the arms; a terminal without a browser needs its own
        first = paths.practice_device()
        out.append(Choice(LOCAL, first.name, "This Computer · simulated arm", str(first.path)))
        out.append(Choice(SETUP, "setup", "This Computer · set up a device", "runs `armlab setup`"))
    remotes = saved_remotes()
    for name, settings in remotes.items():
        out.append(
            Choice(
                REMOTE,
                name,
                f"Remote Device · {name}",
                str(settings.get("ssh") or name),
                "remotes.yaml",
            )
        )
    for alias in ssh_aliases(ssh_config):
        if alias not in remotes:
            out.append(Choice(REMOTE, alias, f"Remote Device · {alias}", alias, "ssh config"))
    out.append(Choice(DEMO, "mock", "Try Demo · no hardware needed", "built-in mock device"))
    return out


def _last_open_file() -> Path:
    return paths.state_dir() / "last-open.json"


def remember(kind: str, name: str) -> None:
    """Keep what was opened last, as a kind and a name (never a path), for the next open."""
    from armlab import oscompat

    try:
        oscompat.atomic_write_text(_last_open_file(), json.dumps({"kind": kind, "name": name}))
    except OSError as exc:  # opening worked: forgetting it only costs a click next time
        print(f"warning: could not remember this choice: {exc}", file=sys.stderr)


def current_choice(kind: str, name: str, items: list[Choice] | None = None) -> Choice | None:
    """The listed choice for ``kind`` and ``name``, or None if it is gone. What was open before the
    first setup is the device that the setup made. (Earlier versions remembered ``setup``.)"""
    items = choices() if items is None else items
    if kind == SETUP or (kind == LOCAL and name in ("sim", "mock")):
        first = default_choice(items)
        kind, name = (first.kind, first.name) if first else (kind, name)
    return next((c for c in items if (c.kind, c.name) == (kind, name)), None)


def default_choice(items: list[Choice] | None = None) -> Choice | None:
    """The device of this computer that needs no choosing: the default one, the only one, or the
    simulated arm where no arms are set up."""
    try:
        name = paths.resolve_start_device(None).name
    except (paths.DeviceNotFound, OSError, ValueError):
        return None
    items = choices() if items is None else items
    return next((c for c in items if (c.kind, c.name) == (LOCAL, name)), None)


def first_choice() -> Choice | None:
    """What `armlab open` opens by itself. None: a person has to choose."""
    return last_choice() or default_choice()


def last_choice() -> Choice | None:
    """What was opened last, checked again against today's choices. Anything odd means none."""
    try:
        data = json.loads(_last_open_file().read_text(encoding="utf-8"))
        return current_choice(data["kind"], data["name"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def add_arguments(p: argparse.ArgumentParser) -> None:
    group = p.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="open the demo (mock device)")
    group.add_argument(
        "--local",
        nargs="?",
        const="",
        metavar="DEVICE",
        help="use a device on this computer (default device when no name is given)",
    )
    group.add_argument("--remote", metavar="NAME", help="a remotes.yaml name or an SSH host alias")
    group.add_argument("--list", action="store_true", help="only list the choices")
    group.add_argument(
        "--choose", action="store_true", help="show the device list instead of the last device"
    )
    group.add_argument(
        "--web", action="store_true", help="like --choose, always in the browser (no terminal menu)"
    )
    p.add_argument("--sim", action="store_true", help="use a simulated follower on this computer")
    p.add_argument("--mock-setup", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", help="with --list: print the choices as JSON")
    p.add_argument("--port", type=port_number, default=None, help="agent port")
    p.add_argument("--local-port", type=port_number, default=None, help="remote: browser-side port")
    p.add_argument(
        "--no-browser", action="store_true", help="print the link instead of opening a browser"
    )
    p.add_argument(
        "--web-port", type=port_number, default=None, help="device list page port (default: any)"
    )


def _print_list(items: list[Choice], as_json: bool) -> None:
    if as_json:
        print(json.dumps([asdict(c) for c in items], indent=2))
        return
    for number, c in enumerate(items, 1):
        print(f"{number:>2}. {c.label}" + (f"  ({c.detail})" if c.detail else ""))


UP, DOWN, ENTER, CANCEL = "up", "down", "enter", "cancel"
Key = str | None


def _arrow_menu_available() -> bool:
    """Arrow keys need a real terminal that understands ANSI; anything else gets the numbers."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if os.environ.get("TERM", "") in ("dumb", "") and os.name != "nt":
        return False
    if os.name == "nt":
        return bool(os.environ.get("WT_SESSION"))  # Windows Terminal; not tried elsewhere
    try:
        import termios  # noqa: F401
        import tty  # noqa: F401
    except ImportError:
        return False
    return True


@contextlib.contextmanager
def _keys() -> Iterator[Callable[[], Key]]:
    """Yield a function that blocks for one key press and names it (up, down, enter, cancel,
    a digit, or None for anything else). The terminal is restored on every way out."""
    if os.name == "nt":
        import msvcrt

        def read_windows() -> Key:
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                return {"H": UP, "P": DOWN}.get(msvcrt.getwch())
            return _name(ch, "")

        yield read_windows
        return

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)

    def read_posix() -> Key:
        ch = os.read(fd, 1).decode("utf-8", "ignore")
        rest = ""
        if ch == "\x1b":
            while select.select([fd], [], [], 0.05)[0] and len(rest) < 2:
                rest += os.read(fd, 1).decode("utf-8", "ignore")
        return _name(ch, rest)

    try:
        tty.setcbreak(fd)
        yield read_posix
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def _name(ch: str, rest: str) -> Key:
    if ch == "\x1b":
        return {"[A": UP, "[B": DOWN, "OA": UP, "OB": DOWN, "": CANCEL}.get(rest)
    if ch in ("\r", "\n"):
        return ENTER
    if ch in ("k", "K"):
        return UP
    if ch in ("j", "J"):
        return DOWN
    if ch in ("q", "Q", "\x03", "\x04"):  # q, Ctrl-C, Ctrl-D
        return CANCEL
    return ch if camerasetup.is_index(ch) else None


def _arrow_pick(items: list[Choice], read: Callable[[], Key], out=None) -> Choice | None:
    """Move with the arrow keys (or j/k, or a number), Enter chooses, Esc/q cancels."""
    out = out or sys.stdout
    index, width = 0, max(len(c.label) for c in items)

    def draw(first: bool) -> None:
        if not first:
            out.write(f"\x1b[{len(items) + 1}A")
        out.write("\x1b[2K  Up/Down to move, Enter to choose, q to cancel\n")
        for i, c in enumerate(items):
            line = f"{c.label:<{width}}" + (f"  ({c.detail})" if c.detail else "")
            out.write("\x1b[2K" + (f"\x1b[7m> {line}\x1b[0m" if i == index else f"  {line}"))
            out.write("\n")
        out.flush()

    out.write("\x1b[?25l")  # hide the cursor while the menu is up
    try:
        draw(True)
        while True:
            key = read()
            if key == UP:
                index = (index - 1) % len(items)
            elif key == DOWN:
                index = (index + 1) % len(items)
            elif key == ENTER:
                return items[index]
            elif key == CANCEL:
                return None
            elif key and camerasetup.is_index(key) and 1 <= int(key) <= len(items):
                index = int(key) - 1
            else:
                continue
            draw(False)
    finally:
        out.write("\x1b[?25h")
        out.flush()


def _pick(items: list[Choice], ask: Ask | None) -> Choice | None:
    if ask is None and _arrow_menu_available():
        try:
            with _keys() as read:
                return _arrow_pick(items, read)
        except KeyboardInterrupt:
            print()
            return None
        except (OSError, ImportError):
            pass  # the terminal refused raw keys: use the numbered list below
    _print_list(items, False)
    answer = (ask or input)("Number (empty to cancel): ").strip()
    if not answer:
        return None
    if camerasetup.is_index(answer) and 1 <= int(answer) <= len(items):
        return items[int(answer) - 1]
    print(f"error: {answer!r} is not one of the numbers above", file=sys.stderr)
    return None


def _running_agent() -> dict | None:
    """The agent ``armlab start`` recorded, if it is alive and the record is usable."""
    from armlab.cli import daemon

    info = daemon._read_pid()
    if info is None:
        return None
    port = info.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(
            f"the agent record {daemon.pid_file()} is damaged: run `armlab stop`, then open again"
        )
    return info


@dataclass(frozen=True)
class LocalReady:
    entry: paths.DeviceEntry
    port: int
    reused: bool


class OtherDevice(LaunchError):
    """An agent of another device runs here and records nothing."""

    def __init__(self, message: str, device: str) -> None:
        super().__init__(message)
        self.device = device


def _runs(running: dict, entry: paths.DeviceEntry, sim: bool = False) -> bool:
    """The recorded agent runs ``entry``."""
    from armlab.cli import daemon

    return daemon.matching_sim(running, sim) and _same_device(running, entry)


def _same_device(running: dict, entry: paths.DeviceEntry) -> bool:
    path = running.get("device_path")
    return isinstance(path, str) and bool(path) and Path(path).resolve() == entry.path.resolve()


def _built_in(running: dict) -> bool:
    """A simulated or pretend arm: it makes room for a device of the person when it is let go."""
    path = running.get("device_path")
    return isinstance(path, str) and Path(path).parent.resolve() == paths.BUILTIN_DEVICES.resolve()


def _answer(running: dict, until: float) -> dict | None:
    """The status of the agent, asked at least once and at most ``until`` then. In its first minute
    after an installation it can be silent for seconds: it loads its libraries."""
    from armlab.cli import daemon

    while True:
        snap = daemon.status_json(int(running["port"]), timeout=1.0)
        if snap is not None or time.monotonic() >= until or daemon._read_pid() is None:
            return snap
        time.sleep(0.3)


def _stop_for_switch(running: dict, until: float) -> bool:
    """Stop the agent of another device for the user who chose a new one on the device list.
    Only an agent we can identify, with its arms disconnected and nothing open. False: leave it."""
    from armlab.cli import daemon

    if not running.get("verified", True) or not running.get("stop_token"):
        return False
    snap = _answer(running, until) or {}
    switch = (snap.get("switch") or {}).get("step", "done")
    if (
        snap.get("state") != "DISCONNECTED"
        or switch not in ("done", "failed")  # between the real arm and the simulated one
        or snap.get("mode") == "setup"  # an arm that is being calibrated is limp
        or snap.get("transitioning")
        or snap.get("worker_stale")
        or recording_status(snap) is not False
    ):
        return False
    return daemon.stop(argparse.Namespace(timeout=daemon.STOP_TIMEOUT_S)) == 0


def _check_device(running: dict, entry: paths.DeviceEntry, sim: bool, until: float) -> None:
    from armlab.cli import daemon

    if not daemon.matching_sim(running, sim):
        raise LaunchError(daemon.sim_conflict(running))
    if _runs(running, entry, sim):
        if running.get("verified", True):
            if sim or "sim" in running:
                snap = _answer(running, until)
                if snap is None or not daemon.matching_sim(snap, sim):
                    raise LaunchError("Cannot verify the running agent simulation mode.")
            return
        raise LaunchError(
            "The running agent's device identity could not be verified. It is left alone."
        )
    snap = _answer(running, until)
    what = running.get("device_path") or running.get("device") or "unknown device"
    active = recording_status(snap)
    if active is True:
        raise LaunchError(
            f"The agent on this computer ({what}) is recording. It is left alone: "
            "finish or stop the recording in the panel first."
        )
    if active is None:
        raise LaunchError(
            f"Cannot verify the running agent ({what}) or its recording state. It is left alone."
        )
    wanted = repr(entry.name)
    raise OtherDevice(
        f"The agent that already runs here is not {wanted} ({what}). "
        "It is not changed from here: disconnect its arms in the panel, or stop it with "
        f"`armlab stop` (it parks the arm), then open {wanted}.",
        str(running.get("device") or "setup"),
    )


@contextlib.contextmanager
def local_launch(
    device: str | None,
    port: int | None,
    *,
    switch: bool = False,
    mock_setup: bool = False,
    sim: bool = False,
) -> Iterator[LocalReady]:
    """Hold the shared launch lock through identity validation and the caller's pairing step.

    ``switch``: the user chose another device on the list, so an idle, disconnected agent may be
    stopped for it. ``mock_setup``: a first setup finds made-up arms."""
    from armlab import oscompat
    from armlab.cli import daemon

    asked = sim  # the simulation, and no other mode
    with startup_lock():
        until = time.monotonic() + BUSY_TIMEOUT_S  # once, for all that is asked below
        try:
            entry, device_port = daemon._resolve(argparse.Namespace(device=device, port=port))
            sim = daemon.requested_sim(entry, sim)
            running = _running_agent()
            if running is not None and not asked and _same_device(running, entry):
                sim = running.get("sim") is True  # the panel changes between the two
        except (paths.DeviceNotFound, ValueError) as exc:
            raise LaunchError(str(exc), 2) from exc
        if (
            running is not None
            and (switch or _built_in(running))
            and not _same_device(running, entry)
        ):
            if _stop_for_switch(running, until):
                running = None
        if (
            running is not None
            and _runs(running, entry, sim)
            and running.get("copy") != daemon.this_copy()
        ):  # its panel is that of the other one
            if not _stop_for_switch(running, until):
                raise LaunchError(
                    "The agent that runs here belongs to another copy of arm-lab, and is in use. "
                    "In its panel, disconnect the arms or leave the setup, then open again. "
                    "Or put the arms down safely and run `armlab stop`."
                )
            running = None
        reused = running is not None
        if running is None:
            if not oscompat.port_free(device_port):
                raise LaunchError(
                    f"port {device_port} is in use by something armlab did not start here "
                    "(an agent started by hand or as a service, or another program). Nothing was "
                    "started. Check it with `armlab status`, or pass --port."
                )
            code = daemon.start(
                argparse.Namespace(
                    device=str(entry.path),
                    port=port,
                    safety=None,
                    mock_setup=mock_setup and paths.needs_setup(),
                    sim=sim,
                )
            )
            if code == 130:
                raise LaunchError("Interrupted while starting the agent.", code)
            if code != 0:
                raise LaunchError("The agent could not start. Check the agent console log.", code)
            # A direct `armlab start` does not use the launcher lock. Its own daemon lock can
            # make start return success for a different agent that won the race.
            try:
                running = _running_agent()
            except ValueError as exc:
                raise LaunchError(str(exc), 2) from exc
            if running is None:
                raise LaunchError(
                    "An agent answered, but its recorded device identity could not be verified."
                )
            until = time.monotonic() + BUSY_TIMEOUT_S
        _check_device(running, entry, sim, until)
        yield LocalReady(entry, int(running["port"]), reused)


def _open_local(device: str | None, port: int | None, *, sim: bool = False) -> int:
    from armlab.cli import panel

    try:
        with local_launch(device, port, sim=sim) as ready:
            if ready.reused:
                print(f"Using the agent that already runs ({ready.entry.name}, port {ready.port}).")
            code = panel.run(argparse.Namespace(port=ready.port, local_port=None, url=False))
            if code == panel.NO_BROWSER:  # over SSH, or no screen: all is done here
                print(
                    f"The agent runs. `armlab panel --port {ready.port} --url` prints a link for a "
                    "browser on this computer. From another computer, use `armlab connect`."
                )
                return 0
            if code != 0:
                print(
                    f"The agent runs. Open the panel again with `armlab panel --port {ready.port}`."
                )
            return code
    except LaunchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code


def _open_remote(name: str, args: argparse.Namespace) -> int:
    from armlab.cli import remote

    return remote.run(
        argparse.Namespace(
            host=name,
            remote_env=None,
            device=None,
            port=args.port,
            local_port=args.local_port,
            no_start=False,
            stop_on_exit=False,
            no_browser=args.no_browser,
            setup=False,
        )
    )


def _page_works(args: argparse.Namespace) -> bool:
    """Use the browser page only on a desktop and from a terminal, which keeps it running."""
    from armlab.agent.__main__ import _want_browser

    return sys.stdin.isatty() and _want_browser(None)


def run(args: argparse.Namespace, ask: Ask | None = None) -> int:
    if getattr(args, "sim", False):
        if (
            args.remote
            or args.web
            or args.choose
            or args.list
            or args.local_port
            or args.web_port
            or args.no_browser
        ):
            print("error: --sim only applies to local device launches", file=sys.stderr)
            return 2
        device = str(paths.BUILTIN_DEVICES / "mock.yaml") if args.demo else args.local or None
        return _open_local(device, args.port, sim=True)
    try:
        items = choices()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.list:
        _print_list(items, args.json)
        return 0
    direct = args.demo or args.local is not None or args.remote
    if args.web_port is not None and direct:
        print("error: --web-port only applies to the device list page", file=sys.stderr)
        return 2
    if args.web and args.local_port:
        print("error: --local-port does not apply to --web", file=sys.stderr)
        return 2
    if args.web or (not direct and ask is None and not args.local_port and _page_works(args)):
        from armlab.web.launcher import serve

        return serve(args)
    if (args.demo or args.local is not None) and (args.no_browser or args.local_port):
        print("error: --no-browser and --local-port only apply to --remote", file=sys.stderr)
        return 2
    if args.demo:
        return _open_local(str(paths.BUILTIN_DEVICES / "mock.yaml"), args.port)
    if args.local is not None:
        return _open_local(args.local or None, args.port)
    if args.remote:
        return _open_remote(args.remote, args)
    if ask is None and not sys.stdin.isatty():
        print("error: choose with --demo, --local, --remote, --web or --list", file=sys.stderr)
        return 2
    chosen = _pick(items, ask)
    if chosen is None:
        return 1
    if chosen.kind == REMOTE:
        return _open_remote(chosen.name, args)
    if chosen.kind == SETUP:
        from armlab.cli import _parser
        from armlab.cli import setup as setup_cmd

        return setup_cmd.run(_parser().parse_args(["setup"]))
    if chosen.kind == DEMO:
        return _open_local(str(paths.BUILTIN_DEVICES / "mock.yaml"), args.port)
    return _open_local(chosen.detail, args.port)

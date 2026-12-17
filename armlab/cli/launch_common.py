"""Shared launch exclusions and errors for the terminal and local web launchers."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from armlab import paths
from armlab.jobs import _file_lock


class LaunchError(RuntimeError):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@contextmanager
def startup_lock() -> Iterator[None]:
    with _file_lock(paths.state_dir() / "launcher-start.lock", blocking=False) as acquired:
        if not acquired:
            raise LaunchError("Another open or connect is starting. Wait for it, then try again.")
        yield


@contextmanager
def tunnel_locks(target: str, remote_port: int, local_port: int) -> Iterator[None]:
    folder = paths.state_dir() / "tunnels"
    remote_id = hashlib.sha256(f"{target.lower()}:{remote_port}".encode()).hexdigest()
    with ExitStack() as stack:
        if not stack.enter_context(_file_lock(folder / f"remote-{remote_id}.lock", blocking=False)):
            raise LaunchError("A tunnel to this remote agent is already open on this computer.")
        if not stack.enter_context(_file_lock(folder / f"local-{local_port}.lock", blocking=False)):
            raise LaunchError(f"A tunnel already uses local port {local_port}. Pass --local-port.")
        yield


def recording_status(snapshot: dict | None) -> bool | None:
    """An open dataset can still be finalizing in ERROR or ESTOP, outside recording states."""
    if snapshot is None:
        return None
    if (snapshot.get("job") or {}).get("dataset"):
        return True
    state = snapshot.get("state")
    return None if not isinstance(state, str) else state in {"RECORDING", "RESETTING", "SAVING"}

"""``/ws/live``: camera pictures and joint values for the panel, over one WebSocket.

An MJPEG stream keeps an HTTP connection of the browser busy, and a browser opens only a few of
them per server: with several cameras and tabs, ``POST /api/estop`` could have to wait in line.
WebSockets do not count towards that limit.

There is no queue: each stream sends its newest value and a slow viewer skips the others. This
socket is not a heartbeat. The arm still stops when ``/ws`` closes, whether or not this one is open.
Message layout: docs/protocol.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import struct
import time
from collections.abc import Callable

from fastapi import WebSocket, WebSocketDisconnect

from armlab.agent.runtime import AgentRuntime
from armlab.protocol import CameraWant, LiveWant

VERSION = 1
JPEG = 1
JOINTS = 2
MAX_WANT_BYTES = 4 * 1024
REFUSED = 1008
# Longest sleep. New pictures wake the loop; this is only how soon a changed worker, preview mode
# or an ended session is noticed.
POLL_S = 0.1
IDLE_POLL_S = 0.5  # nothing is wished for
EARLY_S = 0.005  # camera frames are not evenly spaced: this much early is still on time


def frame(kind: int, header: dict, payload: bytes = b"") -> bytes:
    head = json.dumps(header, separators=(",", ":")).encode()
    return struct.pack("<BBH", VERSION, kind, len(head)) + head + payload


def parse_want(text: str) -> LiveWant:
    """ValueError when it is too long, not JSON or out of range."""
    if len(text.encode()) > MAX_WANT_BYTES:
        raise ValueError("wish too long")
    return LiveWant.model_validate_json(text)


class _Camera:
    """The subscription to one camera's live pictures, and what was sent of it."""

    def __init__(self, name: str, primary: bool, wake: Callable[[], None]) -> None:
        self.name = name
        self.primary = primary
        self._wake = wake
        self._owner = None
        self._wish: CameraWant | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self.sent_seq = -1
        self.due = 0.0

    def follow(self, owner, wish: CameraWant | None) -> None:
        """Subscribe to ``owner`` instead of the one before; None: to nobody."""
        # The primary camera has one size for everybody (`preview_set`): a wish changes only the
        # rate at which this socket sends.
        if owner is self._owner and (self.primary or wish == self._wish):
            return
        leave = self._unsubscribe
        if owner is None or wish is None:
            self._unsubscribe = None
        elif self.primary:
            self._unsubscribe = owner.preview_subscribe(self._wake)
        else:
            self._unsubscribe = owner.extra_preview_subscribe(
                self.name, width=wish.width, fps=wish.fps, callback=self._wake
            )
        if leave is not None:
            leave()
        if owner is not self._owner:
            self.sent_seq = -1  # another worker counts from the start
        self._owner, self._wish = owner, wish

    def newest(self) -> tuple[int, bytes] | None:
        if self._owner is None:
            return None
        latest = (
            self._owner.preview_latest()
            if self.primary
            else self._owner.extra_preview_latest(self.name)
        )
        return None if latest is None or latest[0] == self.sent_seq else latest


async def serve_live(
    ws: WebSocket, runtime: AgentRuntime, *, allowed: Callable[[], bool] = lambda: True
) -> None:
    """Serve an accepted socket until it closes or ``allowed`` says the session has ended."""
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()

    def wake_soon() -> None:  # called on the preview thread
        with contextlib.suppress(RuntimeError):  # the loop closed while a picture was encoded
            loop.call_soon_threadsafe(wake.set)

    want = LiveWant()
    code = 1000

    async def reader() -> None:
        nonlocal want, code
        try:
            while True:
                want = parse_want(await ws.receive_text())
                wake.set()
        except WebSocketDisconnect:
            pass
        except (ValueError, KeyError):  # KeyError: a binary message
            code = REFUSED
        finally:
            wake.set()

    cameras: dict[tuple[str, bool], _Camera] = {}
    joints_due = 0.0
    joints_sent = None
    reading = asyncio.create_task(reader())
    try:
        while not reading.done() and allowed():
            now = time.monotonic()
            wakes = [now + (POLL_S if want.cameras or want.joints else IDLE_POLL_S)]
            snap = runtime.snapshot() if want.cameras or want.joints else None
            # A simulated camera sends what is recorded; the primary preview may show the table.
            wished = {
                (name, there.primary and not snap.sim): want.cameras[name]
                for name, there in (snap.cameras.items() if snap else ())
                if name in want.cameras
            }
            for key in cameras.keys() - wished.keys():
                cameras.pop(key).follow(None, None)
            for key, wish in wished.items():
                name, primary = key
                if key not in cameras:
                    cameras[key] = _Camera(name, primary, wake_soon)
                camera = cameras[key]
                camera.follow(
                    runtime.preview_owner() if primary else runtime.extra_preview_owner(), wish
                )
                if (latest := camera.newest()) is None:
                    continue
                if now < camera.due - EARLY_S:
                    wakes.append(camera.due)
                    continue
                camera.sent_seq, jpeg = latest
                camera.due = max(camera.due + 1 / wish.fps, now)
                assert snap is not None
                age = snap.camera.preview_age_ms if primary else snap.cameras[name].age_ms
                header = {"camera": name, "seq": camera.sent_seq, "age_ms": age}
                await ws.send_bytes(frame(JPEG, header, jpeg))
            if want.joints and snap is not None:
                if now >= joints_due:
                    joints_due = now + 1 / want.joints
                    owner = runtime.extra_preview_owner()
                    pose = None if owner is None else owner.live_pose()
                    joints = {**snap.joints, **(pose or {})}
                    if joints and (snap.generation, joints) != joints_sent:
                        joints_sent = (snap.generation, joints)
                        header = {
                            "generation": snap.generation,
                            "seq": snap.seq,
                            "t": snap.t,
                            "follower": joints.get("follower", {}),
                            "leader": joints.get("leader", {}),
                        }
                        if pose is not None:
                            header["objects"] = pose["objects"]
                        await ws.send_bytes(frame(JOINTS, header))
                wakes.append(joints_due)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(wake.wait(), max(0.0, min(wakes) - time.monotonic()))
            wake.clear()
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass  # the browser went away while a message was on its way
    finally:
        for camera in cameras.values():
            camera.follow(None, None)
        reading.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reading
        with contextlib.suppress(Exception):
            await ws.close(code)

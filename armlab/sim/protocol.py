"""Framing and messages between the agent and the simulation subprocess.

One message on the pipe: a 4-byte unsigned little-endian JSON length, that many UTF-8 JSON
bytes, then ``bytes`` raw array bytes. Oversized or malformed messages raise ``ValueError``.
"""

from __future__ import annotations

import json
import struct
from typing import Any, BinaryIO

import numpy as np

HEADER = struct.Struct("<I")
MAX_JSON = 1 << 20
MAX_BYTES = 16 << 20

# Client -> server message types
MSG_GOAL = "goal"
MSG_HOLD = "hold"
MSG_TORQUE = "torque"
MSG_ANGLE = "angle"
MSG_GRIPPER = "gripper"
MSG_RESET = "reset"
MSG_PING = "ping"
MSG_CLOSE = "close"

# Server -> client message types
MSG_READY = "ready"
MSG_STATE = "state"
MSG_ERROR = "error"


def send(stream: BinaryIO, message: dict[str, Any], *arrays: np.ndarray) -> None:
    """Write one framed message (JSON header + contiguous binary payloads) and flush."""
    parts = [np.ascontiguousarray(a).tobytes() for a in arrays]
    head = json.dumps({**message, "bytes": sum(map(len, parts))}).encode("utf-8")
    if len(head) > MAX_JSON:
        raise ValueError("sim message header exceeds maximum size")
    stream.write(HEADER.pack(len(head)) + head)
    for part in parts:
        stream.write(part)
    stream.flush()


def _exactly(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise EOFError
    return data


def receive(stream: BinaryIO) -> tuple[dict[str, Any], bytes]:
    """Read one framed message. Raises ``EOFError`` on EOF, ``ValueError`` if invalid."""
    (size,) = HEADER.unpack(_exactly(stream, HEADER.size))
    if size == 0 or size > MAX_JSON:
        raise ValueError(f"invalid sim message header size: {size}")
    raw = _exactly(stream, size)
    message = json.loads(raw)
    if not isinstance(message, dict):
        raise ValueError("sim message must be a JSON object")
    nbytes = message.get("bytes", 0)
    if isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes < 0 or nbytes > MAX_BYTES:
        raise ValueError(f"invalid sim payload size: {nbytes!r}")
    return message, _exactly(stream, nbytes)

"""The process that holds a trained model (``python -m armlab.policy_server``).

It never touches the arm: it answers an observation with a plan (the next actions), over its
standard input and output. A crash or a hang here therefore cannot stop the control loop, which
goes on holding, stopping and watching the arm (armlab/worker.py). It ends when its owner does,
because then its input closes.

One message: a 4-byte length, that much JSON, then ``bytes`` more bytes of arrays.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import signal
import struct
import sys
import time
from typing import Any, BinaryIO

import numpy as np

HEADER = struct.Struct("<I")
MAX_JSON = 1 << 20
FAULTS = frozenset({"policy_dies", "policy_hangs", "policy_nan", "policy_slow"})
NEEDED = ("lerobot", "torch")
log = logging.getLogger("armlab.policy")


def send(stream: BinaryIO, message: dict[str, Any], *arrays: np.ndarray) -> None:
    parts = [np.ascontiguousarray(a).tobytes() for a in arrays]
    head = json.dumps({**message, "bytes": sum(map(len, parts))}).encode()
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
    """The next message. EOFError: the other side is gone."""
    (size,) = HEADER.unpack(_exactly(stream, HEADER.size))
    if size > MAX_JSON:
        raise ValueError("not a message of the model process")
    message = json.loads(_exactly(stream, size))
    return message, _exactly(stream, message["bytes"])


class FakePolicy:
    """Turns the base slowly from side to side: for the demo device and the tests."""

    device = "demo"
    cameras: dict[str, tuple[int, int]] = {}
    ROWS, FPS, SWING_DEG, PERIOD_S = 100, 30, 15.0, 4.0

    def __init__(self, fault: str | None) -> None:
        self.fault = fault
        self.questions = 0

    def plan(self, state: np.ndarray, images: dict[str, np.ndarray]) -> np.ndarray:
        self.questions += 1
        if self.questions > 1 or not images:  # the first one only warms the model up
            if self.fault == "policy_dies":
                os._exit(3)
            if self.fault == "policy_hangs":
                time.sleep(3600)
            if self.fault == "policy_slow":
                time.sleep(6)
        actions = np.tile(np.asarray(state, dtype=np.float32), (self.ROWS, 1))
        now = time.monotonic()
        for i in range(self.ROWS):
            angle = 2 * math.pi * (now + i / self.FPS) / self.PERIOD_S
            actions[i, 0] = self.SWING_DEG * math.sin(angle)
        if self.fault == "policy_nan" and self.questions > 1:
            actions[10, 2] = math.nan
        return actions


def _warm_up(policy: Any, joints: int) -> float:
    """The first answer takes seconds on some GPUs: not while the arm waits for it."""
    t0 = time.perf_counter()
    images = {k: np.zeros((h, w, 3), dtype=np.uint8) for k, (h, w) in policy.cameras.items()}
    if isinstance(policy, FakePolicy):
        policy.questions = 1
        return 0.0
    for _ in range(2):
        policy.plan(np.zeros(joints, dtype=np.float32), images)
    return time.perf_counter() - t0


def _images(message: dict[str, Any], data: bytes) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    joints = message["joints"]
    state = np.frombuffer(data, dtype=np.float32, count=joints)
    at = state.nbytes
    images = {}
    for name, shape in message["images"].items():
        size = math.prod(shape)
        images[name] = np.frombuffer(data, dtype=np.uint8, count=size, offset=at).reshape(shape)
        at += size
    return state, images


def why_not_loaded(exc: Exception) -> str:
    if isinstance(exc, ModuleNotFoundError) and (exc.name or "").split(".")[0] in NEEDED:
        from armlab.hw.lerobot_compat import INSTALL_HINT

        return f"LeRobot is missing where arm-lab runs, and trained models need it: {INSTALL_HINT}"
    return f"{type(exc).__name__}: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model")
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--fault", choices=sorted(FAULTS))
    parser.add_argument("--joints", type=int, default=6)
    args = parser.parse_args(argv)
    # Ctrl-C in the agent's terminal reaches this process too. The agent parks the arm first and
    # then closes the input: that is what ends this one.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Whatever a library prints must not end up between the messages.
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    questions = sys.stdin.buffer
    try:
        if args.fake:
            policy: Any = FakePolicy(args.fault)
        else:
            from armlab.hw import lerobot_policy

            policy = lerobot_policy.load(args.model)
        warm_s = _warm_up(policy, args.joints)
    except Exception as exc:  # noqa: BLE001 - whatever it is, the panel has to show it
        log.exception("the model could not be loaded")
        send(replies, {"type": "failed", "message": why_not_loaded(exc)})
        return 1
    log.info("model ready on %s (first answers took %.1f s)", policy.device, warm_s)
    send(
        replies,
        {
            "type": "ready",
            "device": policy.device,
            "cameras": {k: list(v) for k, v in policy.cameras.items()},
        },
    )
    while True:
        try:
            message, data = receive(questions)
        except EOFError:
            return 0
        actions = np.asarray(policy.plan(*_images(message, data)), dtype=np.float32)
        send(
            replies,
            {"type": "plan", "id": message["id"], "shape": list(actions.shape)},
            actions,
        )


if __name__ == "__main__":
    sys.exit(main())

import asyncio
import json
import os
import signal
import sys
import threading
import warnings
from typing import Any

END_S = 1.0  # for a turn to close its connections when the agent is gone


def _lines(loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> None:
    """In a thread: a pipe cannot be awaited on every system."""
    try:
        for raw in sys.stdin.buffer:
            loop.call_soon_threadsafe(queue.put_nowait, json.loads(raw))
    finally:  # also after something that is not JSON
        loop.call_soon_threadsafe(queue.put_nowait, None)


async def serve(out: Any) -> None:
    from arm_lab_assistant.loop import Turn, make_model
    from arm_lab_assistant.tools import Agent

    def emit(**message: Any) -> None:
        out.write(json.dumps(message, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
        out.flush()

    queue: asyncio.Queue = asyncio.Queue()
    reader = threading.Thread(target=_lines, args=(asyncio.get_running_loop(), queue), daemon=True)
    reader.start()
    start = await queue.get()
    if start is None:
        return
    model, agent = make_model(start), Agent(start["agent_url"], start["agent_key"])
    emit(type="ready")
    turn: Turn | None = None
    task: asyncio.Task | None = None
    while (message := await queue.get()) is not None:
        if message["type"] == "turn":
            if task is not None:
                await task  # the agent asks for one after the other
            turn = Turn(message, emit)
            task = asyncio.create_task(turn.run(model, agent))
        elif message["type"] == "cancel" and turn is not None and turn.id == message["id"]:
            turn.stop.set()
        elif message["type"] == "allow" and turn is not None and turn.id == message["id"]:
            turn.allowed(message["n"], message["ok"], message.get("why"))
    if turn is not None and task is not None and not task.done():
        turn.stop.set()
        await asyncio.wait({task}, timeout=END_S)


def main() -> None:
    # Ctrl-C in the terminal of the agent comes here too. The agent ends this process, in its time.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    warnings.simplefilter("ignore")
    # stdout is for the agent alone: whatever a library prints goes to stderr.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    asyncio.run(serve(out))
    out.flush()
    os._exit(0)  # the thread that reads stdin would keep it waiting


if __name__ == "__main__":
    main()

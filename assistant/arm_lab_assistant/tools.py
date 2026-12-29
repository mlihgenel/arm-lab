"""The tools of the agent for the model. None is named here: the agent gives the list, checks every
call, and decides what is allowed."""

import asyncio
import base64
import json
import threading
from collections.abc import Callable
from typing import Any

import httpx2
from strands.types.tools import AgentTool

# Longer than any tool takes, with a person who thinks about a question in between. Stop does not
# wait for it.
ANSWER_S = 900.0
LOOK_S = 0.03
SILENT = (
    "arm-lab did not answer. The call may still have been carried out: look before you repeat it."
)
STOPPED = "The person stopped this."


class Agent:
    def __init__(self, url: str, key: str) -> None:
        # Never a proxy, never somewhere else: the key is for this one address.
        self._client = httpx2.AsyncClient(
            base_url=url,
            headers={"authorization": f"Bearer {key}"},
            timeout=httpx2.Timeout(ANSWER_S, connect=3),
            trust_env=False,
            follow_redirects=False,
        )

    async def call(self, body: dict[str, Any], stop: threading.Event) -> dict[str, Any] | None:
        """None: stopped. The connection is closed then, and the agent ends what it moves."""
        asked = asyncio.ensure_future(self._client.post("/api/assistant/call", json=body))
        try:
            while not asked.done():
                if stop.is_set():
                    return None
                await asyncio.wait({asked}, timeout=LOOK_S)
            reply = asked.result().json()
            return reply if isinstance(reply, dict) else {"ok": False, "error": SILENT}
        except (httpx2.HTTPError, ValueError):
            return {"ok": False, "error": SILENT}
        finally:
            asked.cancel()


def content(reply: dict[str, Any]) -> list[dict[str, Any]]:
    """What the model reads of an answer."""
    if not reply.get("ok"):
        return [{"text": str(reply.get("error") or SILENT)}]
    told = {"result": reply.get("result")}
    if reply.get("link"):
        told["link"] = reply["link"]
    found: list[dict[str, Any]] = [{"text": json.dumps(told, ensure_ascii=False)}]
    pictures = [*(reply.get("images") or [])]
    if reply.get("image"):
        pictures.append({**reply["image"], "label": ""})
    for picture in pictures:
        if picture["label"]:
            found.append({"text": picture["label"]})
        kind = picture["mime"].removeprefix("image/")
        data = base64.b64decode(picture["data"])
        found.append({"image": {"format": kind, "source": {"bytes": data}}})
    return found


class LabTool(AgentTool):
    def __init__(
        self,
        row: dict[str, Any],
        agent: Agent,
        turn: str,
        stop: threading.Event,
        number: Callable[[], int],
    ) -> None:
        super().__init__()
        self._row, self._agent, self._turn = row, agent, turn
        self._stop, self._number = stop, number

    @property
    def tool_name(self) -> str:
        return self._row["name"]

    @property
    def tool_type(self) -> str:
        return "arm-lab"

    @property
    def tool_spec(self) -> dict[str, Any]:
        about = {"name": self._row["name"], "description": self._row["description"]}
        return {**about, "inputSchema": {"json": self._row["input_schema"]}}

    async def stream(self, tool_use: Any, invocation_state: Any, **kwargs: Any) -> Any:
        body = {
            "name": self._row["name"],
            "arguments": tool_use["input"],
            "turn": self._turn,
            "seq": self._number(),
        }
        reply = await self._agent.call(body, self._stop)
        if reply is None:
            reply = {"ok": False, "error": STOPPED}
        yield {
            "toolUseId": tool_use["toolUseId"],
            "status": "success" if reply.get("ok") else "error",
            "content": content(reply),
        }

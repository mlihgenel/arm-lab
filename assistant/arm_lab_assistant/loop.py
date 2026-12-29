"""One turn of the chat: the model, its tools, what it costs, and Stop."""

import asyncio
import base64
import os
import sys
import threading
import traceback
from collections.abc import Callable
from typing import Any

# Strands reads these when it is imported. Nothing about a chat goes anywhere but to the provider.
os.environ["OTEL_SDK_DISABLED"] = os.environ["STRANDS_OTEL_DISABLED"] = "true"

import anthropic  # noqa: E402
import httpx2  # noqa: E402
from strands import Agent as Loop  # noqa: E402
from strands.agent.conversation_manager import NullConversationManager  # noqa: E402
from strands.models.anthropic import AnthropicModel  # noqa: E402
from strands.models.model import CacheConfig  # noqa: E402
from strands.types.exceptions import (  # noqa: E402
    ContextWindowOverflowException,
    MaxTokensReachedException,
    ModelThrottledException,
)

from arm_lab_assistant.tools import Agent, LabTool  # noqa: E402

MAX_TOKENS = 8000  # of one answer, with its thinking
SILENT_S = 60.0
BYTES_PER_TOKEN = 2  # fewer than any text here has: what is put aside must not be too little
PATCH, MOST_PATCHES = (
    28,
    4784,
)  # a picture costs one token for each 28x28 pixels, and no more than that
KINDS = {
    "input": "input_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
    "output": "output_tokens",
}
Emit = Callable[..., None]


class NoMoney(anthropic.AnthropicError):
    """``str``: which limit it is. An error of its own kind is not tried again by the client."""


def pack(value: Any) -> Any:
    """Messages as JSON. Only pictures and hidden thinking are bytes."""
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode()}
    if isinstance(value, dict):
        return {key: pack(item) for key, item in value.items()}
    return [pack(item) for item in value] if isinstance(value, list) else value


def unpack(value: Any) -> Any:
    if isinstance(value, dict):
        if value.keys() == {"__bytes__"}:
            return base64.b64decode(value["__bytes__"])
        return {key: unpack(item) for key, item in value.items()}
    return [unpack(item) for item in value] if isinstance(value, list) else value


def _size(picture: bytes) -> tuple[int, int] | None:
    """Width and height, as its head says. None: it cannot be read here."""
    if picture.startswith(b"\x89PNG\r\n\x1a\n") and len(picture) >= 24:
        return int.from_bytes(picture[16:20]), int.from_bytes(picture[20:24])
    at = 2 if picture.startswith(b"\xff\xd8") else len(picture)
    while at + 9 <= len(picture) and picture[at] == 0xFF:
        kind, length = picture[at + 1], int.from_bytes(picture[at + 2 : at + 4])
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(picture[at + 7 : at + 9]), int.from_bytes(
                picture[at + 5 : at + 7]
            )
        if length < 2:
            break
        at += 2 + length
    return None


def _pictures(content: Any) -> tuple[int, int]:
    """Of the blocks of a message: the bytes that its pictures take, and the most tokens that they
    cost. Only where a picture can stand; what the model wrote for a tool is text."""
    bytes_, tokens = 0, 0
    for block in content if isinstance(content, list) else []:
        if block["type"] == "tool_result":
            inside = _pictures(block["content"])
            bytes_, tokens = bytes_ + inside[0], tokens + inside[1]
        elif block["type"] == "image":
            data, most = block["source"]["data"], MOST_PATCHES
            if (size := _size(base64.b64decode(data))) is not None and all(size):
                width, height = (-(-side // PATCH) for side in size)
                most = min(most, width * height)
            bytes_, tokens = bytes_ + len(data), tokens + most
    return bytes_, tokens


def _was_refused(response: httpx2.Response) -> bool:
    """And so costs nothing. When something between gave up waiting, the provider may still be at
    work; its own answers have a ``request-id``."""
    code = response.status_code
    return code not in (408, 504) and (code < 500 or "request-id" in response.headers)


class Model(AnthropicModel):
    """Strands' own one, except that it says what a request costs, sends the tools as they are, and
    does not hide a history that the provider refuses."""

    def for_turn(self, turn: "Turn") -> None:
        self._turn = turn

    async def before(self, request: httpx2.Request) -> None:
        """In front of everything that goes to the provider, also when the client tries again."""

        async def look(event: str, info: dict[str, Any]) -> None:
            if event.endswith(("connect_tcp.failed", "start_tls.failed")):
                self._turn.paid({})  # it never went

        request.extensions["trace"] = look
        await self._turn.pay(len(request.content))

    async def after(self, response: httpx2.Response) -> None:
        if not response.is_success and _was_refused(response):
            self._turn.paid({})

    def _request_with_drop_block(self, request: dict[str, Any]) -> None:
        return None  # Strands would ask again without the thinking and tell nobody

    def format_request(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        request = super().format_request(*args, **kwargs)
        for tool in request.get("tools") or []:  # Strands adds fields to the schemas
            tool["input_schema"] = self._turn.schemas[tool["name"]]
        found = [_pictures(message["content"]) for message in request["messages"]]
        self._turn.pictures = sum(size for size, _ in found), sum(cost for _, cost in found)
        return request

    def format_chunk(self, event: dict[str, Any]) -> Any:
        if event["type"] == "metadata":
            self._turn.paid(event["usage"])
        return super().format_chunk(event)


class Turn:
    def __init__(self, message: dict[str, Any], emit: Emit) -> None:
        self.id, self._emit = message["id"], emit
        self._message = message
        self._prices, self._limits = message["prices"], message["limits"]
        self.schemas = {tool["name"]: tool["input_schema"] for tool in message["tools"]}
        self.stop = threading.Event()
        self._seq = self._requests = 0
        self._answer: asyncio.Future[str | None] | None = None  # to the last request for money
        self._open = False  # what the last request cost is not known yet
        self.pictures = 0, 0  # of the request that comes now: their bytes and tokens

    def number(self) -> int:
        self._seq += 1
        return self._seq

    async def pay(self, size: int) -> None:
        """Wait until the agent has noted the most that a request of so many bytes can cost: as if
        nothing were kept from before and the answer were the longest."""
        dearest = max(self._prices["input"], self._prices["cache_write"])
        in_bytes, in_tokens = self.pictures
        tokens = (size - in_bytes) / BYTES_PER_TOKEN + in_tokens
        most = (tokens * dearest + MAX_TOKENS * self._prices["output"]) / 1e6
        self._requests += 1
        self._open = True
        self._answer = asyncio.get_running_loop().create_future()
        self._emit(type="reserve", id=self.id, n=self._requests, usd=most)
        try:
            why = await self._answer
        except asyncio.CancelledError:
            self.paid({})
            raise
        if why is not None:
            self._open = False
            raise NoMoney(why)

    def allowed(self, n: int, ok: bool, why: str | None) -> None:
        if n == self._requests and self._answer is not None and not self._answer.done():
            self._answer.set_result(None if ok else str(why))

    def paid(self, usage: dict[str, Any]) -> None:
        if not self._open:
            return
        self._open = False
        counts = {kind: usage.get(name) or 0 for kind, name in KINDS.items()}
        self._emit(type="usage", id=self.id, n=self._requests, **counts)

    async def run(self, model: Model, agent: Agent) -> None:
        how, error, messages = "failed", None, []
        try:
            how, error, messages = await self._run(model, agent)
        except Exception:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)  # the next turn may work
        finally:
            about = {} if error is None else {"error": error}
            self._emit(type="end", id=self.id, how=how, messages=pack(messages), **about)

    async def _run(self, model: Model, agent: Agent) -> tuple[str, str | None, list]:
        message = self._message
        before = unpack(message["messages"])
        model.for_turn(self)
        loop = Loop(
            model=model,
            tools=[
                LabTool(row, agent, self.id, self.stop, self.number) for row in message["tools"]
            ],
            system_prompt=message["system"],
            messages=before,
            callback_handler=None,
            conversation_manager=NullConversationManager(),  # the usual one cuts old messages off
            retry_strategy=None,  # the client asks again by itself; more would only wait
        )
        count, result = len(before), None
        try:
            steps = {"turns": self._limits["steps"]}
            async for event in loop.stream_async(
                message["text"], cancel_signal=self.stop, limits=steps
            ):
                if text := event.get("data"):
                    self._emit(type="text", id=self.id, seq=self.number(), delta=text)
                result = event.get("result", result)
        except Exception as exc:  # noqa: BLE001
            how, error = self._why(exc)
            new = loop.messages[count:]
            # Nothing but the question: without an answer it says nothing to the model later.
            return how, error, new if len(new) > 1 and how != "history" else []
        reason = result.stop_reason
        if reason == "refusal":
            return "refused", None, []
        new = loop.messages[count:]
        if reason == "cancelled" or self.stop.is_set():
            return "cancelled", None, new
        return ("limit", "steps", new) if reason == "limit_turns" else ("done", None, new)

    def _why(self, exc: Exception) -> tuple[str, str | None]:
        cause: BaseException | None = exc
        while cause is not None and not isinstance(cause, anthropic.APIError | NoMoney):
            cause = cause.__cause__ or cause.__context__
        if isinstance(cause, NoMoney):
            return "limit", str(cause)
        if isinstance(exc, MaxTokensReachedException):
            return "limit", "length"
        if isinstance(exc, ContextWindowOverflowException):
            return "limit", "context"
        if isinstance(cause, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
            return "key", None
        if isinstance(cause, anthropic.APITimeoutError):
            return "provider", "silent"
        if isinstance(cause, anthropic.BadRequestError) and "thinking" in str(cause):
            return "history", None
        if isinstance(cause, anthropic.APIStatusError):
            print(f"the provider refused: {cause}"[:500], file=sys.stderr)
            return self._refused(cause)
        if isinstance(exc, ModelThrottledException):
            return "provider", "busy"
        if isinstance(cause, anthropic.APIConnectionError):
            return "provider", "unreachable"
        traceback.print_exception(exc, file=sys.stderr)
        return "failed", None

    @staticmethod
    def _refused(cause: anthropic.APIStatusError) -> tuple[str, str]:
        """Which sentence of the panel fits. An error in the middle of a stream has no status of
        its own, so its type counts too."""
        body = cause.body if isinstance(cause.body, dict) else {}
        about = body.get("error")
        about = about if isinstance(about, dict) else {}
        kind, code = about.get("type"), cause.status_code
        details = about.get("details")
        spent = isinstance(details, dict) and (
            details.get("error_code") == "enforced_spend_limit_reached"
        )
        # No type or code tells the two of status 400 apart from a wrong request.
        said = str(about.get("message")).lower()
        if code == 402 or kind == "billing_error" or spent:
            return "provider", "money"
        if code == 400 and ("credit balance" in said or "usage limits" in said):
            return "provider", "money"
        if code in (429, 529) or kind in ("rate_limit_error", "overloaded_error"):
            return "provider", "busy"
        if code >= 500 or kind in ("api_error", "timeout_error"):
            return "provider", "down"
        return "provider", "other"


def make_model(start: dict[str, Any]) -> Model:
    if start["provider"] != "anthropic":
        raise ValueError(f"unknown provider {start['provider']}")
    timeout = httpx2.Timeout(SILENT_S, connect=10)
    # A proxy of the person is used: without it some of them reach no provider.
    client = anthropic.DefaultAsyncHttpxClient(follow_redirects=False, timeout=timeout)
    args = {"api_key": start["key"], "max_retries": 2, "timeout": timeout, "http_client": client}
    if start.get("base_url"):
        args["base_url"] = start["base_url"]
    model = Model(
        client_args=args,
        model_id=start["model"],
        max_tokens=MAX_TOKENS,
        cache_config=CacheConfig(system_prompt_ttl=True),
        params={"output_config": {"effort": "medium"}},
    )
    client.event_hooks = {"request": [model.before], "response": [model.after]}
    return model

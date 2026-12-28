"""One turn of the chat: the model, its tools, what it costs, and Stop."""

import base64
import json
import os
import threading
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
KINDS = {
    "input": "input_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
    "output": "output_tokens",
}
Emit = Callable[..., None]


class NoMoney(Exception):
    """``str``: which limit it is."""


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


class Model(AnthropicModel):
    """Strands' own one, except that it says what a request costs, sends the tools as they are, and
    does not hide a history that the provider refuses."""

    def for_turn(self, turn: "Turn") -> None:
        self._turn = turn

    def _request_with_drop_block(self, request: dict[str, Any]) -> None:
        return None  # Strands would ask again without the thinking and tell nobody

    def format_request(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        request = super().format_request(*args, **kwargs)
        for tool in request.get("tools") or []:  # Strands adds fields to the schemas
            tool["input_schema"] = self._turn.schemas[tool["name"]]
        self._turn.pay(request)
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
        self._cost = 0.0  # of the requests whose answer came
        self._open = 0.0  # of one whose answer did not come yet

    def number(self) -> int:
        self._seq += 1
        return self._seq

    def pay(self, request: dict[str, Any]) -> None:
        """Before it goes, as if nothing were kept from before and the answer were the longest."""
        if self._cost >= self._limits["usd"]:
            raise NoMoney("turn")
        size = len(json.dumps(request, ensure_ascii=False, default=str).encode("utf-8"))
        tokens = size / BYTES_PER_TOKEN
        dearest = max(self._prices["input"], self._prices["cache_write"])
        most = (tokens * dearest + request["max_tokens"] * self._prices["output"]) / 1e6
        if self._cost + self._open + most > self._limits["left"]:
            raise NoMoney("month")
        self._requests += 1
        self._open += most
        self._emit(type="reserve", id=self.id, n=self._requests, usd=most)

    def paid(self, usage: dict[str, Any]) -> None:
        counts = {kind: usage.get(name) or 0 for kind, name in KINDS.items()}
        self._cost += sum(self._prices[kind] * count for kind, count in counts.items()) / 1e6
        self._open = 0.0
        self._emit(type="usage", id=self.id, n=self._requests, **counts)

    async def run(self, model: Model, agent: Agent) -> None:
        how, error, messages = "failed", None, []
        try:
            how, error, messages = await self._run(model, agent)
        finally:
            about = {} if error is None else {"error": error}
            self._emit(type="end", id=self.id, how=how, messages=pack(messages), **about)

    async def _run(self, model: Model, agent: Agent) -> tuple[str, str | None, list]:
        message = self._message
        before = unpack(message["messages"])
        model.for_turn(self)
        loop = Loop(
            model=model,
            tools=[LabTool(row, agent, self.stop, self.number) for row in message["tools"]],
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
        if isinstance(cause, anthropic.APIStatusError):
            self.paid({})  # a request that was refused costs nothing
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
            body = cause.body if isinstance(cause.body, dict) else {}
            about = body.get("error")
            text = about.get("message") if isinstance(about, dict) else None
            return "provider", str(text or f"error {cause.status_code}")[:300]
        if isinstance(exc, ModelThrottledException):
            return "provider", "busy"
        if isinstance(cause, anthropic.APIConnectionError):
            return "provider", "unreachable"
        raise exc


def make_model(start: dict[str, Any]) -> Model:
    if start["provider"] != "anthropic":
        raise ValueError(f"unknown provider {start['provider']}")
    args = {
        "api_key": start["key"],
        "max_retries": 2,
        "timeout": httpx2.Timeout(SILENT_S, connect=10),
    }
    if start.get("base_url"):
        args["base_url"] = start["base_url"]
    return Model(
        client_args=args,
        model_id=start["model"],
        max_tokens=MAX_TOKENS,
        cache_config=CacheConfig(system_prompt_ttl=True),
        params={"output_config": {"effort": "medium"}},
    )

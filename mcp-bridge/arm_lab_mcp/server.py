"""Expose the agent's live catalog over a single stdio session."""

import asyncio
import importlib.metadata
import json
from contextlib import suppress

from mcp import MCPError, stdio_server, types
from mcp.server import NotificationOptions, Server

from .client import INVALID, Agent, AgentError, UnknownTool


def catalog(data):
    try:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=t["name"],
                    description=t["description"],
                    inputSchema=t["input_schema"],
                    annotations=types.ToolAnnotations(
                        readOnlyHint=t["read_only"],
                        # An agent from before these were there says nothing about them.
                        destructiveHint=t.get("destructive"),
                        idempotentHint=t.get("idempotent"),
                        openWorldHint=t.get("open_world"),
                    ),
                )
                for t in data["tools"]
            ]
        )
    except (KeyError, TypeError, ValueError):
        raise AgentError(INVALID) from None


def result(data, url):
    try:
        value = data["result"]
        content = [types.TextContent(text=json.dumps(value, ensure_ascii=False))]
        if link := data.get("link"):
            content.append(types.TextContent(text=url + link))
        if image := data.get("image"):
            content.append(types.ImageContent(data=image["data"], mimeType=image["mime"]))
        for picture in data.get("images", []):
            content.append(types.TextContent(text=picture["label"]))
            content.append(types.ImageContent(data=picture["data"], mimeType=picture["mime"]))
        return types.CallToolResult(content=content, structuredContent=value)
    except (KeyError, TypeError, ValueError):
        raise AgentError(INVALID) from None


async def progress(session):
    elapsed = 0
    while True:
        await asyncio.sleep(5)
        elapsed += 5
        await session.report_progress(elapsed)


class Bridge:
    def __init__(self, agent: Agent):
        self.instructions = None
        self.agent = agent
        self.watcher = None

    async def watch(self, session):
        while True:
            await asyncio.sleep(2)
            try:
                catalog(await self.agent.tools())
            except AgentError:
                continue
            await session.send_tool_list_changed()
            return

    async def list_tools(self, ctx, params):
        try:
            data = await self.agent.tools()
            listing = catalog(data)
            # MCP sends server instructions only at initialization. After a cold
            # start, include them once per catalog so the client still sees them.
            if listing.tools and data["instructions"] != self.instructions:
                first = listing.tools[0]
                first.description = f"{first.description}\n\n{data['instructions']}"
            return listing
        except AgentError as exc:
            if self.watcher is None or self.watcher.done():
                self.watcher = asyncio.create_task(self.watch(ctx.session))
            return types.ListToolsResult(
                tools=[
                    types.Tool(
                        name="arm_lab_check",
                        description=str(exc),
                        inputSchema={"type": "object"},
                        annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False),
                    )
                ]
            )

    async def call_tool(self, ctx, params):
        try:
            if params.name == "arm_lab_check":
                data = await self.agent.tools()
                return types.CallToolResult(content=[types.TextContent(text=data["instructions"])])
            ticker = asyncio.create_task(progress(ctx.session))
            try:
                data = await self.agent.call(params.name, params.arguments or {})
            finally:
                ticker.cancel()
                # A failed progress channel cannot invalidate the agent's answer.
                with suppress(asyncio.CancelledError, Exception):
                    await ticker
            return result(data, self.agent.url)
        except UnknownTool as exc:  # the specification wants an error of the protocol here
            raise MCPError(types.INVALID_PARAMS, str(exc)) from None
        except AgentError as exc:
            return types.CallToolResult(isError=True, content=[types.TextContent(text=str(exc))])

    async def run(self):
        try:
            self.instructions = (await self.agent.tools())["instructions"]
        except AgentError:
            pass
        server = Server(
            "arm-lab",
            version=importlib.metadata.version("arm-lab-mcp"),
            instructions=self.instructions,
            on_list_tools=self.list_tools,
            on_call_tool=self.call_tool,
        )
        options = server.create_initialization_options(NotificationOptions(tools_changed=True))
        try:
            async with stdio_server() as streams:
                await server.run(*streams, options)
        finally:
            self.agent.close()
            if self.watcher:
                self.watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await self.watcher

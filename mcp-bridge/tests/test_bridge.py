import asyncio
import importlib.metadata
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from mcp import ClientSession, MCPError, StdioServerParameters, stdio_client, types

KEY = "armlab_test_private"
OFFLINE = 'arm-lab is not running. Start it with "make start" or "armlab open".'
SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, body):
        self.send_response(code)
        if code == 307:
            self.send_header("Location", self.server.redirect)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self.server.requests.append((self.path, self.headers, None))
        tool = dict(
            name=self.server.name,
            description="Try it",
            input_schema=SCHEMA,
            read_only=False,
            access="act",
            **self.server.effects,
        )
        self.respond(200, {"instructions": "Follow the agent", "tools": [tool]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers, body))
        self.server.started.set()
        if self.server.disconnect:
            return
        if self.server.watch:
            self.connection.settimeout(4)
            with suppress(TimeoutError):
                with suppress(ConnectionError):  # how a killed process leaves on Windows
                    self.connection.recv(1)  # nothing more comes: this waits for the end
                self.server.left.set()
            return
        time.sleep(self.server.delay)
        self.respond(*self.server.reply)


@contextmanager
def agent(online=True):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False) as server:
        server.server_bind()
        server.url = f"http://127.0.0.1:{server.server_port}"
        server.name = "sample"
        server.requests = []
        server.effects = {}
        server.delay = 0
        server.started = threading.Event()
        server.disconnect = server.watch = False
        server.left = threading.Event()
        server.reply = (
            200,
            {
                "ok": True,
                "result": {"x": 3},
                "link": "/#/scenes",
                "image": {"mime": "image/jpeg", "data": "YWJj"},
            },
        )
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))

        def start():
            server.server_activate()
            thread.start()

        server.start = start
        if online:
            start()
        try:
            yield server
        finally:
            if thread.is_alive():
                server.shutdown()
                thread.join()


@asynccontextmanager
async def bridge(server, handler=None, modern=False, **extra):
    """``modern``: as an app of the specification of 2026-07-28 begins, without a handshake."""
    params = StdioServerParameters(
        command=shutil.which("arm-lab-mcp", path=os.path.dirname(sys.executable)),
        args=[],
        env={"ARMLAB_KEY": KEY, "ARMLAB_URL": server.url, **extra},
    )
    async with (
        stdio_client(params) as streams,
        ClientSession(*streams, message_handler=handler, read_timeout_seconds=12) as session,
    ):
        info = await (session.discover() if modern else session.initialize())
        assert modern or info.capabilities.tools.list_changed
        yield session, info


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("modern", [False, True])
async def test_live_catalog_call_and_proxy(modern):
    with agent() as server, agent() as proxy:
        async with bridge(
            server,
            modern=modern,
            HTTP_PROXY=proxy.url,
            http_proxy=proxy.url,
            NO_PROXY="",
            no_proxy="",
        ) as (client, info):
            assert info.instructions == "Follow the agent"
            assert modern or info.server_info.version == importlib.metadata.version("arm-lab-mcp")
            (tool,) = (await client.list_tools()).tools
            assert (tool.name, tool.description, tool.input_schema) == ("sample", "Try it", SCHEMA)
            assert tool.annotations.read_only_hint is False
            assert tool.annotations.destructive_hint is None  # an older agent does not say it
            server.effects = {"destructive": True, "idempotent": False, "open_world": False}
            hints = (await client.list_tools()).tools[0].annotations
            assert (hints.destructive_hint, hints.idempotent_hint) == (True, False)
            assert hints.open_world_hint is False
            server.name = "changed"
            assert (await client.list_tools()).tools[0].name == "changed"
            result = await client.call_tool("changed", {"x": 3})
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content == {"x": 3}
            assert result.content[1].text == server.url + "/#/scenes"
            assert result.content[2] == types.ImageContent(mimeType="image/jpeg", data="YWJj")
            for path, headers, body in server.requests:
                assert headers["Authorization"] == f"Bearer {KEY}"
                assert "Origin" not in headers
                assert path == "/api/assistant/" + ("call" if body else "tools")
            assert server.requests[-1][2] == {"name": "changed", "arguments": {"x": 3}}
            server.redirect = proxy.url
            for code in (200, 401, 413, 429, 307):
                server.reply = (code, {"ok": False, "error": "Try again."})
                error = await client.call_tool("changed", {})
                assert error.is_error
                if code != 307:
                    assert error.content[0].text == "Try again."
            server.reply = (401, {"ok": False, "error": f"Rejected {KEY}"})
            rejected = await client.call_tool("changed", {})
            assert rejected.is_error and KEY not in str(rejected)
            assert not proxy.requests


@pytest.mark.anyio
async def test_late_start():
    changed = asyncio.Event()

    async def receive(message):
        if isinstance(message, types.ToolListChangedNotification):
            changed.set()

    with agent(online=False) as server:
        async with bridge(server, receive) as (client, _):
            (tool,) = (await client.list_tools()).tools
            assert tool.name == "arm_lab_check"
            assert tool.description == OFFLINE
            result = await client.call_tool(tool.name, {})
            assert result.is_error and result.content[0].text == OFFLINE
            server.start()
            await asyncio.wait_for(changed.wait(), 8)
            recovered = (await client.list_tools()).tools[0]
            assert recovered.name == "sample"
            assert "Follow the agent" in recovered.description


@pytest.mark.anyio
async def test_progress():
    seen = []

    async def progress(value, total, message):
        seen.append(value)

    with agent() as server:
        server.delay = 5.5
        async with bridge(server) as (client, _):
            await client.call_tool("sample", {}, progress_callback=progress)
            assert len(seen) == 1


@pytest.mark.parametrize(
    "url,key,field",
    [
        ("http://example.com", KEY, "ARMLAB_URL"),
        ("http://127.0.0.1@example.com", KEY, "ARMLAB_URL"),
        ("http://127.0.0.1:12345", "", "ARMLAB_KEY"),
    ],
)
def test_invalid_environment(url, key, field):
    result = subprocess.run(
        [sys.executable, "-m", "arm_lab_mcp"],
        capture_output=True,
        input="",
        text=True,
        timeout=8,
        env=dict(os.environ, ARMLAB_URL=url, ARMLAB_KEY=key),
    )
    assert result.returncode and not result.stdout
    assert KEY not in result.stderr and field in result.stderr


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [True, False])
async def test_answer_interrupted(monkeypatch, disconnect):
    from arm_lab_mcp import client

    with agent() as server:
        monkeypatch.setenv("ARMLAB_URL", server.url)
        monkeypatch.setenv("ARMLAB_KEY", KEY)
        monkeypatch.setattr(client, "ANSWER_TIMEOUT", 0.05, raising=False)
        server.disconnect = disconnect
        server.delay = 0.15  # shorter than the client sleeps between two looks
        with pytest.raises(client.AgentError, match="look before you repeat it"):
            await client.Agent().call("sample", {})


@pytest.mark.anyio
async def test_failed_progress_preserves_answer(monkeypatch):
    from types import SimpleNamespace

    from arm_lab_mcp import server

    async def fail(session):
        raise BrokenPipeError

    async def answer(name, args):
        await asyncio.sleep(0.01)
        return {"result": {"done": True}}

    monkeypatch.setattr(server, "progress", fail)
    bridge = server.Bridge(SimpleNamespace(call=answer, url="http://localhost"))
    reply = await bridge.call_tool(
        SimpleNamespace(session=None), SimpleNamespace(name="sample", arguments={})
    )
    assert reply.structured_content == {"done": True}


@pytest.mark.parametrize("how", ["cancelled", "eof", "killed"])
def test_the_agent_sees_that_nobody_waits(how):
    """It then stops the arm. An AI app cancels a call when the person presses Escape."""
    with agent() as server:
        server.watch = True
        with subprocess.Popen(
            [sys.executable, "-m", "arm_lab_mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(os.environ, ARMLAB_KEY=KEY, ARMLAB_URL=server.url),
        ) as process:
            try:
                about = {"clientInfo": {"name": "test", "version": "1"}, "capabilities": {}}
                hello = {"protocolVersion": "2025-11-25", **about}
                for method, params, more in (
                    ("initialize", hello, {"id": 1}),
                    ("notifications/initialized", {}, {}),
                    ("tools/call", {"name": "sample", "arguments": {}}, {"id": 2}),
                ):
                    said = {"jsonrpc": "2.0", "method": method, "params": params, **more}
                    print(json.dumps(said), file=process.stdin, flush=True)
                assert server.started.wait(5)
                assert not server.left.is_set()
                if how == "cancelled":
                    said = {"method": "notifications/cancelled", "params": {"requestId": 2}}
                    print(json.dumps({"jsonrpc": "2.0", **said}), file=process.stdin, flush=True)
                elif how == "eof":
                    process.stdin.close()
                else:
                    process.kill()
                assert server.left.wait(2)
                assert how != "cancelled" or process.poll() is None  # the others go on
            finally:
                if process.poll() is None:
                    process.kill()


@pytest.mark.parametrize("how", ["cancelled", "closed"])
def test_a_call_that_nobody_waits_for_ends_on_windows_too(monkeypatch, how):
    """There a shutdown tells the agent, but does not wake the read that waits in this process."""
    from arm_lab_mcp import client

    monkeypatch.setattr(client.socket, "SHUT_RDWR", client.socket.SHUT_WR)
    with agent() as server:
        monkeypatch.setenv("ARMLAB_KEY", KEY)
        monkeypatch.setenv("ARMLAB_URL", server.url)
        server.delay = 4

        async def leave():
            waits = client.Agent()
            call = asyncio.create_task(waits.call("sample", {}))
            assert await asyncio.to_thread(server.started.wait, 3)
            waits.close() if how == "closed" else call.cancel()
            with pytest.raises((client.AgentError, asyncio.CancelledError)):
                await call
            return time.monotonic()

        left = asyncio.run(leave())  # ends when the thread that waited has ended
        assert time.monotonic() - left < 2


def test_eof_during_call():
    with agent() as server:
        server.delay = 10
        with subprocess.Popen(
            [sys.executable, "-m", "arm_lab_mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(os.environ, ARMLAB_KEY=KEY, ARMLAB_URL=server.url),
        ) as process:
            try:

                def send(method, params, **fields):
                    print(
                        json.dumps(dict(jsonrpc="2.0", method=method, params=params, **fields)),
                        file=process.stdin,
                        flush=True,
                    )

                send(
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                    id=1,
                )
                assert "result" in json.loads(process.stdout.readline())
                send("notifications/initialized", {})
                send("tools/call", {"name": "sample", "arguments": {}}, id=2)
                assert server.started.wait(3)
                process.stdin.close()
                assert process.wait(timeout=8) == 0  # before the answer, which takes 10 s
            finally:
                if process.poll() is None:
                    process.kill()


def test_package_metadata():
    import tomllib
    from pathlib import Path

    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]
    assert project["description"]
    assert project["readme"] == "README.md"
    assert project["license"] == "Apache-2.0"


@pytest.mark.anyio
async def test_a_tool_that_is_not_there_is_an_error_of_the_protocol():
    """As the specification wants it. What a tool refuses stays an answer for the model."""
    with agent() as server:
        why = 'There is no tool "x". Ask for the list of tools again.'
        server.reply = (200, {"ok": False, "error": why, "code": "unknown_tool"})
        async with bridge(server) as (client, _):
            with pytest.raises(MCPError, match="Ask for the list") as caught:
                await client.call_tool("x", {})
            assert caught.value.error.code == types.INVALID_PARAMS


@pytest.mark.anyio
async def test_a_request_that_is_too_large_says_so(monkeypatch):
    """The agent answers and closes before it has read everything."""
    from arm_lab_mcp import client

    def refuse(listener):
        conn, _ = listener.accept()
        with conn:
            conn.recv(1024)
            body = b'{"ok": false, "error": "request body too large"}'
            head = b"HTTP/1.1 413 Too Large\r\nConnection: close\r\nContent-Length: %d\r\n\r\n"
            conn.sendall(head % len(body) + body)
            conn.shutdown(socket.SHUT_WR)
            time.sleep(0.3)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        monkeypatch.setenv("ARMLAB_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
        monkeypatch.setenv("ARMLAB_KEY", KEY)
        thread = threading.Thread(target=refuse, args=(listener,))
        thread.start()
        with pytest.raises(client.AgentError, match="too large"):
            await client.Agent().call("scene_check", {"scene": "x" * 8_000_000})
        thread.join()


@pytest.mark.anyio
async def test_an_agent_that_hangs_does_not_hold_up_the_start(monkeypatch):
    """The port is open and nobody answers. An app gives a server some seconds to begin."""
    from arm_lab_mcp import client

    monkeypatch.setattr(client, "CATALOG_TIMEOUT", 0.2)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        monkeypatch.setenv("ARMLAB_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
        monkeypatch.setenv("ARMLAB_KEY", KEY)
        begun = time.monotonic()
        with pytest.raises(client.AgentError, match="does not answer"):
            await client.Agent().tools()
        assert time.monotonic() - begun < 2


def test_recording_pictures_follow_their_labels():
    from arm_lab_mcp.server import result

    data = {
        "result": {"episode": 1},
        "images": [
            {"mime": "image/jpeg", "data": "AAAA", "label": "0.0 s"},
            {"mime": "image/jpeg", "data": "BBBB", "label": "1.0 s"},
        ],
    }
    found = result(data, "http://127.0.0.1:8791")
    assert found.content[1:] == [
        types.TextContent(text="0.0 s"),
        types.ImageContent(data="AAAA", mimeType="image/jpeg"),
        types.TextContent(text="1.0 s"),
        types.ImageContent(data="BBBB", mimeType="image/jpeg"),
    ]
    assert len(result({"result": {}}, "").content) == 1

"""/ws/live: camera pictures and joint values for the new panel (docs/protocol.md)."""

import asyncio
import json
import struct
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from armlab.agent.runtime import AgentRuntime
from armlab.protocol import CameraKeyStatus, State, StatusSnapshot
from armlab.web import live
from armlab.web.app import create_app
from armlab.web.sessions import SUBPROTOCOL, TAB_HEADER, PanelSessions
from tests.test_panel_sessions import ORIGIN, issue, socket_for, tab, wait_role
from tests.test_web_app import FakeWorker

URL = ORIGIN.replace("http:", "ws:") + "/ws/live"
FRONT = json.dumps({"cameras": {"front": {"width": 640, "fps": 30}}})


class CameraWorker(FakeWorker):
    """One primary camera whose pictures the test makes."""

    def __init__(self) -> None:
        super().__init__()
        self.seq = 0
        self.primary_shows = True
        self.pose = None
        self.extra: dict[str, list] = {"wrist": []}
        self.asked: list[tuple[str, int, int]] = []
        self.joints = {"follower": {"shoulder_pan": 1.5}, "leader": {"shoulder_pan": 2.0}}

    def preview_active(self):
        return self.primary_shows

    def extra_preview_subscribe(self, camera, *, width, fps, callback):
        self.asked.append((camera, width, fps))
        self.extra[camera].append(callback)
        return lambda: self.extra[camera].remove(callback)

    def extra_preview_latest(self, camera):
        return (self.seq, f"{camera} {self.seq}".encode()) if self.seq else None

    def preview_latest(self):
        return (self.seq, f"jpeg {self.seq}".encode()) if self.seq else None

    def take_picture(self):
        self.seq += 1
        extra = [listener for listeners in self.extra.values() for listener in listeners]
        for listener in [*self.preview_listeners, *extra]:
            listener()

    def live_pose(self):
        return self.pose

    def snapshot(self):
        return StatusSnapshot(
            state=State.TELEOP,
            seq=self.seq,
            joints=self.joints,
            cameras={"front": CameraKeyStatus(primary=True), "wrist": CameraKeyStatus()},
        )


def unpack(message: bytes):
    version, kind, size = struct.unpack_from("<BBH", message)
    assert version == 1
    return kind, json.loads(message[4 : 4 + size]), message[4 + size :]


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    pytest.fail("did not happen in time")


@pytest.fixture
def panel():
    worker = CameraWorker()
    sessions = PanelSessions()
    with TestClient(create_app(worker, sessions=sessions), base_url=ORIGIN) as client:
        yield client, worker, sessions


def live_for(client, credentials):
    return client.websocket_connect(
        URL, headers={"Origin": ORIGIN}, subprotocols=[SUBPROTOCOL, credentials[TAB_HEADER]]
    )


def refused(client, headers, **options):
    # a copy: the test client writes the protocols into the headers it is given
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect(URL, headers=dict(headers), **options),
    ):
        pytest.fail("the socket was accepted")
    return closed.value.code


def test_live_needs_the_same_credentials_as_status(panel):
    client, _, sessions = panel
    good = {"Origin": ORIGIN}
    assert refused(client, headers=good) == 1008  # not paired
    token = tab(client, issue(client, sessions))[TAB_HEADER]
    protocols = [SUBPROTOCOL, token]
    assert refused(client, headers=good) == 1008  # no tab
    assert refused(client, headers=good, subprotocols=[SUBPROTOCOL, "wrong"]) == 1008
    assert refused(client, headers=good, subprotocols=["armlab.v2", token]) == 1008
    foreign = {"Origin": "http://evil.example"}
    assert refused(client, headers=foreign, subprotocols=protocols) == 1008
    with client.websocket_connect(URL, headers=good, subprotocols=protocols) as socket:
        assert socket.accepted_subprotocol == SUBPROTOCOL


def test_live_is_not_a_heartbeat(panel):
    client, worker, sessions = panel
    credentials = tab(client, issue(client, sessions))
    with live_for(client, credentials) as pictures:
        with socket_for(client, credentials) as status:
            status.receive_json()
            assert client.post("/api/session/take", headers=credentials).status_code == 200
            wait_role(status, True)
        # the status socket is gone, this one is open and still talking
        pictures.send_text(FRONT)
        wait_for(lambda: worker.gone == 1)
        assert sessions.operator is not None and not sessions.controls(sessions.operator)
        assert client.post("/api/session/take", headers=credentials).status_code == 409


def test_a_camera_picture_arrives_with_its_name(panel):
    client, worker, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text(FRONT)
        wait_for(lambda: worker.preview_listeners)
        worker.take_picture()
        kind, header, picture = unpack(socket.receive_bytes())
    assert kind == live.JPEG
    assert header["camera"] == "front" and header["seq"] == 1
    assert picture == b"jpeg 1"
    wait_for(lambda: not worker.preview_listeners)


def test_joints_arrive_when_they_are_asked_for(panel):
    client, worker, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text('{"joints": 30}')
        kind, header, rest = unpack(socket.receive_bytes())
    assert kind == live.JOINTS and rest == b""
    assert header["follower"] == worker.joints["follower"]
    assert header["leader"] == worker.joints["leader"]


def test_the_same_joints_of_another_arm_are_sent_again_with_its_generation():
    class Runtime(CameraWorker):
        generation = 1

        def preview_owner(self):
            return self

        extra_preview_owner = preview_owner

        def snapshot(self):
            return super().snapshot().model_copy(update={"generation": self.generation})

    runtime = Runtime()

    async def scene():
        socket = SlowSocket('{"joints": 30}')
        socket.deliver.set()
        serving = asyncio.create_task(live.serve_live(socket, runtime))
        while not socket.got:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.1)
        assert len(socket.got) == 1  # nothing changed
        runtime.generation = 2
        while len(socket.got) < 2:
            await asyncio.sleep(0.005)
        socket.gone.set()
        await asyncio.wait_for(serving, 2)
        return [unpack(message)[1] for message in socket.got]

    first, second = asyncio.run(asyncio.wait_for(scene(), 10))
    assert (first["generation"], second["generation"]) == (1, 2)
    assert first["follower"] == second["follower"] == runtime.joints["follower"]


def test_a_simulated_arm_comes_with_the_objects_on_its_table(panel):
    client, worker, sessions = panel
    objects = {"cube": [0.2, 0.0, 0.015, 1.0, 0.0, 0.0, 0.0]}
    worker.pose = {"follower": {"shoulder_pan": 9.0}, "objects": objects}
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text('{"joints": 30}')
        _, header, _ = unpack(socket.receive_bytes())
        assert header["follower"] == {"shoulder_pan": 9.0}  # not the older one of the status
        assert header["leader"] == worker.joints["leader"]
        assert header["objects"] == objects
        moved = {"cube": [0.3, 0.0, 0.015, 1.0, 0.0, 0.0, 0.0]}
        worker.pose = {"follower": {"shoulder_pan": 9.0}, "objects": moved}
        _, header, _ = unpack(socket.receive_bytes())
        assert header["objects"] == moved


def test_nothing_is_encoded_without_a_wish(panel):
    client, worker, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text("{}")
        socket.send_text('{"cameras": {"nobody": {"width": 640, "fps": 30}}}')
        socket.send_text('{"joints": 30}')
        socket.receive_bytes()  # every message above has been read
        assert not worker.preview_listeners
        socket.send_text(FRONT)
        wait_for(lambda: worker.preview_listeners)
        socket.send_text("{}")
        wait_for(lambda: not worker.preview_listeners)


@pytest.mark.parametrize(
    "wish",
    [
        "not json",
        "[]",
        '{"joints": 31}',
        '{"joints": -1}',
        '{"cameras": {"front": {"width": 159, "fps": 15}}}',
        '{"cameras": {"front": {"width": 1281, "fps": 15}}}',
        '{"cameras": {"front": {"width": 640, "fps": 0}}}',
        '{"cameras": {"front": {"width": 640}}}',
        json.dumps({"cameras": {}, "note": "x" * 4096}),
        "[" * 4000,
    ],
)
def test_a_bad_wish_closes_the_socket(panel, wish):
    client, _, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text(wish)
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_bytes()
    assert closed.value.code == 1008


def test_a_binary_wish_closes_the_socket(panel):
    client, _, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_bytes(b"{}")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_bytes()


class SlowSocket:
    """A browser that takes its time: every message is delivered only when the test lets it."""

    def __init__(self, wish: str) -> None:
        self.wish: str | None = wish
        self.got: list[bytes] = []
        self.sending = asyncio.Event()
        self.deliver = asyncio.Event()
        self.gone = asyncio.Event()

    async def receive_text(self) -> str:
        if self.wish is not None:
            wish, self.wish = self.wish, None
            return wish
        await self.gone.wait()
        raise WebSocketDisconnect(1001)

    async def send_bytes(self, data: bytes) -> None:
        self.sending.set()
        await self.deliver.wait()
        self.got.append(data)

    async def close(self, code: int = 1000) -> None: ...


def test_a_slow_viewer_gets_the_newest_frame():
    worker = CameraWorker()
    runtime = AgentRuntime(worker)

    async def scene() -> list[int]:
        socket = SlowSocket(FRONT)
        serving = asyncio.create_task(live.serve_live(socket, runtime))
        while not worker.preview_listeners:
            await asyncio.sleep(0.005)
        worker.take_picture()
        await asyncio.wait_for(socket.sending.wait(), 2)
        for _ in range(10):  # taken while the first one is still on its way
            worker.take_picture()
            await asyncio.sleep(0.002)
        socket.deliver.set()
        while len(socket.got) < 2:
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.15)
        socket.gone.set()
        await asyncio.wait_for(serving, 2)
        return [unpack(message)[1]["seq"] for message in socket.got]

    assert asyncio.run(asyncio.wait_for(scene(), 10)) == [1, 11]
    assert not worker.preview_listeners


def test_a_new_worker_takes_over():
    class Runtime:
        """Only what the stream needs; the worker is replaced as on a device or mode change."""

        def __init__(self) -> None:
            self.worker: CameraWorker | None = CameraWorker()

        def preview_owner(self):
            return self.worker

        extra_preview_owner = preview_owner

        def snapshot(self):
            return (self.worker or CameraWorker()).snapshot()

    runtime = Runtime()
    old, new = runtime.worker, CameraWorker()
    assert old is not None

    async def scene():
        socket = SlowSocket(json.dumps({"cameras": BOTH}))
        socket.deliver.set()
        serving = asyncio.create_task(live.serve_live(socket, runtime))
        while not (old.preview_listeners and old.extra["wrist"]):
            await asyncio.sleep(0.005)
        old.take_picture()
        while len(socket.got) < 2:
            await asyncio.sleep(0.005)
        runtime.worker = None  # between the two there is none
        while old.preview_listeners or old.extra["wrist"]:
            await asyncio.sleep(0.005)
        runtime.worker = new
        while not (new.preview_listeners and new.extra["wrist"]):
            await asyncio.sleep(0.005)
        new.take_picture()  # its counter starts again at 1
        while len(socket.got) < 4:
            await asyncio.sleep(0.005)
        socket.gone.set()
        await asyncio.wait_for(serving, 2)

    asyncio.run(asyncio.wait_for(scene(), 10))


def test_a_simulated_camera_shows_what_is_recorded_whatever_the_table_view_shows():
    class SimRuntime(AgentRuntime):
        def snapshot(self):
            return super().snapshot().model_copy(update={"sim": True})

    worker = CameraWorker()
    worker.extra["front"] = []

    async def scene():
        socket = SlowSocket(FRONT)
        socket.deliver.set()
        serving = asyncio.create_task(live.serve_live(socket, SimRuntime(worker)))
        while not worker.extra["front"]:
            await asyncio.sleep(0.005)
        assert not worker.preview_listeners
        worker.take_picture()
        while not socket.got:
            await asyncio.sleep(0.005)
        socket.gone.set()
        await asyncio.wait_for(serving, 2)
        return unpack(socket.got[0])

    _, header, picture = asyncio.run(asyncio.wait_for(scene(), 10))
    assert header["camera"] == "front" and picture == b"front 1"


def test_the_stream_ends_with_the_session(panel):
    client, worker, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text(FRONT)
        wait_for(lambda: worker.preview_listeners)
        sessions.clear()
        with pytest.raises(WebSocketDisconnect):
            socket.receive_bytes()
    wait_for(lambda: not worker.preview_listeners)


def test_pictures_are_not_sent_faster_than_wished():
    worker = CameraWorker()
    stop = threading.Event()

    def camera():
        while not stop.wait(0.005):
            worker.take_picture()

    async def scene() -> int:
        socket = SlowSocket('{"cameras": {"front": {"width": 640, "fps": 5}}}')
        socket.deliver.set()
        serving = asyncio.create_task(live.serve_live(socket, AgentRuntime(worker)))
        await asyncio.sleep(1.1)
        socket.gone.set()
        await serving
        return len(socket.got)

    thread = threading.Thread(target=camera)
    thread.start()
    try:
        assert 2 <= asyncio.run(scene()) <= 7
    finally:
        stop.set()
        thread.join()


BOTH = {"front": {"width": 640, "fps": 30}, "wrist": {"width": 320, "fps": 15}}


def test_every_camera_that_is_asked_for_sends_its_own_pictures(panel):
    client, worker, sessions = panel
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text(json.dumps({"cameras": {**BOTH, "unknown": BOTH["wrist"]}}))
        wait_for(lambda: worker.preview_listeners and worker.extra["wrist"])
        worker.take_picture()
        got = {}
        for _ in range(2):
            _, header, picture = unpack(socket.receive_bytes())
            got[header["camera"]] = picture
        assert got == {"front": b"jpeg 1", "wrist": b"wrist 1"}
        assert worker.asked == [("wrist", 320, 15)]
        # another size asks again, and a camera nobody wants is left
        socket.send_text(json.dumps({"cameras": {"wrist": {"width": 960, "fps": 30}}}))
        wait_for(lambda: worker.asked[-1] == ("wrist", 960, 30))
        wait_for(lambda: not worker.preview_listeners and len(worker.extra["wrist"]) == 1)
        socket.send_text("{}")
        wait_for(lambda: not worker.extra["wrist"])


def test_a_lost_primary_camera_does_not_stop_the_other_pictures(panel):
    client, worker, sessions = panel
    worker.primary_shows = False
    with live_for(client, tab(client, issue(client, sessions))) as socket:
        socket.send_text(json.dumps({"cameras": BOTH}))
        wait_for(lambda: worker.extra["wrist"])
        worker.take_picture()
        assert unpack(socket.receive_bytes())[1]["camera"] == "wrist"
    wait_for(lambda: not worker.extra["wrist"])

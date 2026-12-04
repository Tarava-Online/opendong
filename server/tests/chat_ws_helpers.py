"""An in-process WebSocket client for the chat gateway tests.

Starlette's ``TestClient`` runs the app in its own thread and event loop, which the loop-bound
fakeredis and asyncpg pool of ``make_api`` cannot follow. This client calls the ASGI app in the
test's own loop: two queues stand for the two directions of the socket.
"""

import asyncio
import contextlib
import json
import re

import pytest

from tests.chat_helpers import Chat
from tests.conftest import AuthApi
from tests.groups_helpers import User

TICKET_RE = re.compile(r"^odw1_[A-Za-z0-9_-]{43}$")


class Closed(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class WsClient:
    def __init__(self, app, path: str = "/v1/chat/ws") -> None:
        self.app = app
        self.path = path
        self.to_app: asyncio.Queue = asyncio.Queue()
        self.from_app: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.close_code: int | None = None
        self.seen: list[dict] = []  # every frame received, for "never received" checks

    async def open(self) -> "WsClient":
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": self.path,
            "raw_path": self.path.encode(),
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "client": ("203.0.113.9", 5000),
            "server": ("localhost", 80),
            "subprotocols": [],
        }
        await self.to_app.put({"type": "websocket.connect"})
        self.task = asyncio.create_task(self.app(scope, self.to_app.get, self.from_app.put))
        message = await asyncio.wait_for(self.from_app.get(), 3)
        assert message["type"] == "websocket.accept", message
        return self

    async def send(self, frame: dict | str | bytes) -> None:
        if isinstance(frame, bytes):
            message = {"type": "websocket.receive", "bytes": frame}
        else:
            text = frame if isinstance(frame, str) else json.dumps(frame)
            message = {"type": "websocket.receive", "text": text}
        await self.to_app.put(message)

    async def recv(self, wait: float = 3) -> dict:
        """The next frame; ``Closed`` when the server closed the socket instead."""
        message = await asyncio.wait_for(self.from_app.get(), wait)
        if message["type"] == "websocket.close":
            self.close_code = message.get("code", 1005)
            raise Closed(self.close_code)
        assert message["type"] == "websocket.send", message
        assert message.get("bytes") is None
        frame = json.loads(message["text"])
        self.seen.append(frame)
        return frame

    async def recv_t(self, t: str, wait: float = 3) -> dict:
        """The next frame of type ``t``; others are skipped."""
        while True:
            frame = await self.recv(wait)
            if frame["t"] == t:
                return frame

    async def close_code_of(self, wait: float = 3) -> int:
        """Drain frames until the server closes; the code."""
        while True:
            try:
                await self.recv(wait)
            except Closed as closed:
                return closed.code

    async def expect_close(self, code: int, wait: float = 3) -> None:
        assert await self.close_code_of(wait) == code

    async def expect_silence(self, seconds: float = 0.3) -> None:
        """No frame and no close within ``seconds``."""
        with pytest.raises(TimeoutError):
            await self.recv(seconds)

    async def finish(self) -> None:
        if self.task is None or self.task.done():
            return
        await self.to_app.put({"type": "websocket.disconnect", "code": 1000})
        try:
            await asyncio.wait_for(asyncio.shield(self.task), 2)
        except TimeoutError:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task


class Sockets:
    def __init__(self, api: AuthApi) -> None:
        self.api = api
        self.opened: list[WsClient] = []

    async def raw(self) -> WsClient:
        client = WsClient(self.api.app)
        self.opened.append(client)
        return await client.open()

    async def ticket(self, user: User) -> str:
        r = await user.post("/v1/chat/ws-ticket")
        assert r.status_code == 201, r.text
        return r.json()["ticket"]

    async def connect(self, user: User) -> WsClient:
        """Ticket, ``auth``, ``ready``."""
        ws = await self.raw()
        await ws.send({"t": "auth", "ticket": await self.ticket(user)})
        ready = await ws.recv()
        assert ready["t"] == "ready", ready
        return ws

    async def close_all(self) -> None:
        for client in self.opened:
            await client.finish()


def ref(chat: Chat) -> dict:
    return {"group_id": chat.group_id, "kind": "event", "subject_id": chat.event["id"]}


async def sub(ws: WsClient, chat: Chat, frame_id: str = "1") -> dict:
    """Subscribe and return the answer to it (``ack`` or ``error``)."""
    await ws.send({"t": "sub", "id": frame_id, **ref(chat)})
    while True:
        frame = await ws.recv()
        if frame["t"] in ("ack", "error") and frame.get("id") == frame_id:
            return frame

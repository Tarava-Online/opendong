"""The ASGI server's own limit on incoming WebSocket messages (contract/chat-ws.md, section 11).

The in-process tests of the gateway never touch uvicorn. This one starts the real server on a
free local port with the option of the Dockerfile and checks that a larger message closes the
socket with 1009. It needs no database: a tiny ASGI app echoes what it receives.
"""

import asyncio
import re
from pathlib import Path

import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.chat import wire

DOCKERFILE = Path(__file__).resolve().parent.parent / "Dockerfile"


def dockerfile_ws_max_size() -> int:
    command = [line for line in DOCKERFILE.read_text().splitlines() if line.startswith("CMD")]
    found = re.search(r'"--ws-max-size",\s*"(\d+)"', command[0])
    assert found, "the image command must set --ws-max-size"
    return int(found.group(1))


def test_the_image_limits_incoming_websocket_messages_to_the_client_frame_size() -> None:
    assert dockerfile_ws_max_size() == wire.MAX_CLIENT_FRAME_BYTES == 4096


def test_the_module_sql_files_are_in_the_image() -> None:
    dockerfile = DOCKERFILE.read_text()
    assert "COPY app ./app" in dockerfile  # app/chat/sql is inside app
    ignored = (DOCKERFILE.parent / ".dockerignore").read_text().split()
    assert "app" not in ignored and "sql" not in " ".join(ignored)
    assert (DOCKERFILE.parent / "app" / "chat" / "sql" / "0003_reads.sql").is_file()


async def echo(scope, receive, send) -> None:
    if scope["type"] != "websocket":
        return
    await receive()  # websocket.connect
    await send({"type": "websocket.accept"})
    while True:
        message = await receive()
        if message["type"] != "websocket.receive":
            return
        await send({"type": "websocket.send", "text": message["text"]})


async def test_a_message_over_the_limit_closes_the_real_server_socket_with_1009() -> None:
    config = uvicorn.Config(
        echo,
        host="127.0.0.1",
        port=0,
        lifespan="off",
        log_level="warning",
        ws_max_size=dockerfile_ws_max_size(),
    )
    config.load()
    # ``--ws auto`` with the locked versions is the sans-IO implementation of websockets.
    assert config.ws_protocol_class.__name__ == "WebSocketsSansIOProtocol"
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}/") as ok:
            await ok.send("x" * wire.MAX_CLIENT_FRAME_BYTES)  # exactly the limit: accepted
            assert len(await ok.recv()) == wire.MAX_CLIENT_FRAME_BYTES
        async with connect(f"ws://127.0.0.1:{port}/") as big:
            await big.send("x" * (wire.MAX_CLIENT_FRAME_BYTES + 1))
            try:
                await asyncio.wait_for(big.recv(), 5)
            except ConnectionClosed as closed:
                assert closed.rcvd is not None and closed.rcvd.code == 1009
            else:
                raise AssertionError("the oversized message was not refused")
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)

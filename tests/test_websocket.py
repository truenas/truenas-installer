import asyncio
import os
import struct

import pytest

from truenas_installer.websocket import (
    MAX_MESSAGE_SIZE, OP_BINARY, OP_CLOSE, OP_CONTINUATION, OP_PING, OP_PONG, OP_TEXT, accept,
)

# The key and the accept value from the example in RFC 6455 section 1.3.
KEY = "dGhlIHNhbXBsZSBub25jZQ=="
ACCEPT = "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
UPGRADE = (
    "GET /ws HTTP/1.1\r\n"
    "Host: localhost\r\n"
    "Upgrade: websocket\r\n"
    "Connection: keep-alive, Upgrade\r\n"
    f"Sec-WebSocket-Key: {KEY}\r\n"
    "Sec-WebSocket-Version: 13\r\n\r\n"
)


def frame(opcode, payload, fin=True, mask=True, key=None):
    first = bytes([(0x80 if fin else 0) | opcode])
    mask_bit = 0x80 if mask else 0
    if len(payload) < 126:
        head = first + bytes([mask_bit | len(payload)])
    elif len(payload) < 65536:
        head = first + struct.pack("!BH", mask_bit | 126, len(payload))
    else:
        head = first + struct.pack("!BQ", mask_bit | 127, len(payload))
    if not mask:
        return head + payload
    key = os.urandom(4) if key is None else key
    if key == bytes(4):
        # A zero mask does not change the payload, and big payloads are slow to mask here.
        return head + key + payload
    return head + key + bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))


async def read_frame(reader):
    head1, head2 = await reader.readexactly(2)
    length = head2 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", await reader.readexactly(2))
    elif length == 127:
        (length,) = struct.unpack("!Q", await reader.readexactly(8))
    return head1 & 0x0F, await reader.readexactly(length)


async def echo(reader, writer):
    if (websocket := await accept(reader, writer, "/ws")) is not None:
        async for message in websocket.messages():
            websocket.send(message)
    writer.close()


def run(client, request=UPGRADE):
    """Start an echo server, send `request` and return the result of `client` with the HTTP response."""
    async def main():
        server = await asyncio.start_server(echo, "127.0.0.1", 0)
        async with server:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
            try:
                writer.write(request.encode())
                response = (await reader.readuntil(b"\r\n\r\n")).decode()
                return response, await client(reader, writer)
            finally:
                writer.close()

    return asyncio.run(main())


async def nothing(reader, writer):
    return None


def test_handshake():
    response, _ = run(nothing)
    assert response.startswith("HTTP/1.1 101 ")
    assert f"Sec-WebSocket-Accept: {ACCEPT}\r\n" in response


@pytest.mark.parametrize("request_text,status", [
    (UPGRADE.replace("GET /ws ", "GET /other "), "404"),
    (UPGRADE.replace("GET ", "POST "), "400"),
    (UPGRADE.replace("Upgrade: websocket\r\n", ""), "400"),
    (UPGRADE.replace("Sec-WebSocket-Version: 13", "Sec-WebSocket-Version: 8"), "400"),
    (UPGRADE.replace(KEY, "not a key"), "400"),
])
def test_handshake_rejected(request_text, status):
    response, _ = run(nothing, request_text)
    assert response.startswith(f"HTTP/1.1 {status} ")


def test_messages():
    async def client(reader, writer):
        writer.write(frame(OP_TEXT, "héllo".encode()))
        # A ping between the fragments of a message gets a pong first.
        writer.write(frame(OP_TEXT, b"frag", fin=False) + frame(OP_PING, b"x") + frame(OP_CONTINUATION, b"ment"))
        writer.write(frame(OP_TEXT, b"a" * 300))
        writer.write(frame(OP_TEXT, b"b" * 70000))
        writer.write(frame(OP_BINARY, b"ignored"))
        writer.write(frame(OP_CLOSE, struct.pack("!H", 1000)))
        frames = [await read_frame(reader) for _ in range(6)]
        return frames, await reader.read()

    _, (frames, rest) = run(client)
    assert frames == [
        (OP_TEXT, "héllo".encode()),
        (OP_PONG, b"x"),
        (OP_TEXT, b"fragment"),
        (OP_TEXT, b"a" * 300),
        (OP_TEXT, b"b" * 70000),
        (OP_CLOSE, struct.pack("!H", 1000)),
    ]
    assert rest == b""


@pytest.mark.parametrize("data,code", [
    (frame(OP_TEXT, b"hi", mask=False), 1002),
    (bytes([0x80 | 0x40 | OP_TEXT]) + frame(OP_TEXT, b"hi")[1:], 1002),
    (frame(0x3, b"hi"), 1002),
    (frame(OP_CONTINUATION, b"hi"), 1002),
    (frame(OP_TEXT, b"hi", fin=False) + frame(OP_TEXT, b"hi"), 1002),
    (frame(OP_PING, b"hi", fin=False), 1002),
    (frame(OP_PING, b"x" * 126), 1002),
    (frame(OP_TEXT, b"\xff"), 1007),
    (bytes([0x80 | OP_TEXT, 0x80 | 127]) + struct.pack("!Q", MAX_MESSAGE_SIZE + 1), 1009),
    (
        frame(OP_TEXT, bytes(MAX_MESSAGE_SIZE // 2 + 1), fin=False, key=bytes(4)) +
        frame(OP_CONTINUATION, bytes(MAX_MESSAGE_SIZE // 2 + 1), key=bytes(4)),
        1009,
    ),
])
def test_protocol_errors(data, code):
    async def client(reader, writer):
        writer.write(data)
        opcode, payload = await read_frame(reader)
        return opcode, struct.unpack("!H", payload[:2])[0], await reader.read()

    _, result = run(client)
    assert result == (OP_CLOSE, code, b"")

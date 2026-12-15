# A minimal RFC 6455 WebSocket server on asyncio streams. It does what the installer API needs: one path, text
# messages, fragmented messages, ping and close. It does not do extensions or subprotocols. The checks follow the
# websockets project (https://github.com/python-websockets/websockets), which was the reference.
import asyncio
import base64
import hashlib
import http
import struct

__all__ = ["WebSocket", "accept"]

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
# The same limit as the aiohttp server that this replaces.
MAX_MESSAGE_SIZE = 4 * 1024 * 1024

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
OPCODES = {OP_CONTINUATION, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG}

CLOSE_PROTOCOL_ERROR = 1002
CLOSE_INVALID_DATA = 1007
CLOSE_MESSAGE_TOO_BIG = 1009


class ProtocolError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


async def accept(reader, writer, path):
    """
    Read the opening handshake. Return a `WebSocket`, or send an HTTP error and return `None`.

    The size of the request head is limited by the `limit` of the stream reader, 64 KiB by default.
    """
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None

    request_line, *header_lines = head.decode("latin-1").split("\r\n")[:-2]
    headers = {}
    for line in header_lines:
        name, _, value = line.partition(":")
        name = name.strip().lower()
        headers[name] = f"{headers[name]}, {value.strip()}" if name in headers else value.strip()

    method, target, version = (request_line.split(" ") + ["", "", ""])[:3]
    if target.partition("?")[0] != path:
        return reject(writer, http.HTTPStatus.NOT_FOUND)

    key = headers.get("sec-websocket-key", "")
    try:
        valid_key = len(base64.b64decode(key, validate=True)) == 16
    except ValueError:
        # binascii.Error, or a key that is not ASCII
        valid_key = False

    if not (
        method == "GET" and
        version == "HTTP/1.1" and
        "upgrade" in [token.strip().lower() for token in headers.get("connection", "").split(",")] and
        headers.get("upgrade", "").lower() == "websocket" and
        headers.get("sec-websocket-version") == "13" and
        valid_key
    ):
        return reject(writer, http.HTTPStatus.BAD_REQUEST)

    accept_key = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    writer.write(
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key}\r\n\r\n".encode()
    )
    return WebSocket(reader, writer)


def reject(writer, status):
    writer.write(f"HTTP/1.1 {status.value} {status.phrase}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
    return None


def unmask(data, mask):
    mask = mask * (len(data) // 4) + mask[:len(data) % 4]
    return (int.from_bytes(data, "little") ^ int.from_bytes(mask, "little")).to_bytes(len(data), "little")


class WebSocket:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    def send(self, text):
        self.write_frame(OP_TEXT, text.encode())

    def write_frame(self, opcode, payload):
        # One write per frame, so frames from different tasks do not mix.
        if self.writer.is_closing():
            return

        if len(payload) < 126:
            header = struct.pack("!BB", 0x80 | opcode, len(payload))
        elif len(payload) < 65536:
            header = struct.pack("!BBH", 0x80 | opcode, 126, len(payload))
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 127, len(payload))
        self.writer.write(header + payload)

    async def read_frame(self):
        head1, head2 = await self.reader.readexactly(2)
        fin = bool(head1 & 0x80)
        opcode = head1 & 0x0F
        if head1 & 0x70:
            raise ProtocolError(CLOSE_PROTOCOL_ERROR, "reserved bits must be 0")
        if opcode not in OPCODES:
            raise ProtocolError(CLOSE_PROTOCOL_ERROR, "invalid opcode")
        if not head2 & 0x80:
            raise ProtocolError(CLOSE_PROTOCOL_ERROR, "client frames must be masked")

        length = head2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", await self.reader.readexactly(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", await self.reader.readexactly(8))
        if opcode >= OP_CLOSE and (length > 125 or not fin):
            raise ProtocolError(CLOSE_PROTOCOL_ERROR, "invalid control frame")
        if length > MAX_MESSAGE_SIZE:
            raise ProtocolError(CLOSE_MESSAGE_TOO_BIG, "message too big")

        mask = await self.reader.readexactly(4)
        return fin, opcode, unmask(await self.reader.readexactly(length), mask)

    async def messages(self):
        """
        Yield the text messages until the connection closes. Answer ping and close frames, and ignore binary messages.
        """
        message = None
        try:
            while True:
                fin, opcode, payload = await self.read_frame()
                if opcode == OP_PING:
                    self.write_frame(OP_PONG, payload)
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    self.write_frame(OP_CLOSE, payload[:2])
                    return

                if opcode == OP_CONTINUATION:
                    if message is None:
                        raise ProtocolError(CLOSE_PROTOCOL_ERROR, "unexpected continuation frame")
                    message += payload
                elif message is not None:
                    raise ProtocolError(CLOSE_PROTOCOL_ERROR, "expected a continuation frame")
                else:
                    message_opcode, message = opcode, bytearray(payload)

                if len(message) > MAX_MESSAGE_SIZE:
                    raise ProtocolError(CLOSE_MESSAGE_TOO_BIG, "message too big")
                if not fin:
                    continue

                data, message = bytes(message), None
                if message_opcode == OP_TEXT:
                    try:
                        text = data.decode()
                    except UnicodeDecodeError:
                        raise ProtocolError(CLOSE_INVALID_DATA, "invalid UTF-8")
                    yield text
        except ProtocolError as e:
            self.write_frame(OP_CLOSE, struct.pack("!H", e.code) + str(e).encode())
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

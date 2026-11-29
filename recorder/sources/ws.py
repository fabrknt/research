"""A small WebSocket client (RFC 6455, text frames only) on the standard library, since the recorder installs nothing.

Enough for a JSON feed such as Hyperliquid's: connect over TLS, send text, receive text, answer pings, notice a close.
"""

import base64
import json
import os
import socket
import ssl
import struct
from urllib.parse import urlsplit

UA = "fabrknt-research"


class Closed(Exception):
    pass


class WS:
    def __init__(self, url: str, timeout: float = 30):
        u = urlsplit(url)
        host, port = u.hostname, u.port or 443
        raw = socket.create_connection((host, port), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {u.path or '/'} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: {UA}\r\n\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            b = self.sock.recv(4096)
            if not b:
                raise Closed("closed during the handshake")
            head += b
        head, self.buf = head.split(b"\r\n\r\n", 1)
        self.parts: list[bytes] = []
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise Closed("handshake refused: " + head.split(b"\r\n", 1)[0].decode(errors="replace"))

    def _send(self, op: int, data: bytes) -> None:
        n = len(data)
        head = bytes([0x80 | op])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, obj) -> None:
        self._send(0x1, json.dumps(obj).encode())

    def _frame(self):
        """One whole frame from the buffer, consumed only when all of it is there (so a timeout loses nothing)."""
        b = self.buf
        if len(b) < 2:
            return None
        n, i = b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, i = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, i = struct.unpack(">Q", b[2:10])[0], 10
        masked = b[1] & 0x80
        if len(b) < i + (4 if masked else 0) + n:
            return None
        mask = b[i:i + 4] if masked else None
        i += 4 if masked else 0
        data = b[i:i + n]
        if mask:
            data = bytes(x ^ mask[j % 4] for j, x in enumerate(data))
        self.buf = b[i + n:]
        return b[0] & 0x80, b[0] & 0x0F, data

    def recv(self):
        """The next text message as JSON. Raises TimeoutError when nothing whole came within the timeout."""
        while True:
            f = self._frame()
            if f is None:
                more = self.sock.recv(65536)
                if not more:
                    raise Closed("connection closed")
                self.buf += more
                continue
            fin, op, data = f
            if op == 0x8:
                raise Closed("closed by the server")
            if op == 0x9:
                self._send(0xA, data)
                continue
            if op == 0xA:
                continue
            self.parts.append(data)
            if fin:
                msg, self.parts = b"".join(self.parts), []
                return json.loads(msg)

    def close(self) -> None:
        try:
            self._send(0x8, b"")
        except OSError:
            pass
        self.sock.close()

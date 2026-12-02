"""RFC 6455 for one accepted HTTP request: the handshake checks, the frames of a server and the close handshake.

A frame of the client is one masked, whole text frame, or a control frame. A binary frame, a fragmented frame, a
reserved bit (no extension is agreed) and a length above the limit end the connection, and the length counts before
any byte of the payload. The socket does not block: the owner of a WebSocket waits with select, calls `receive` and
`flush`, and takes each frame from `frames`. Python 3 standard library only.
"""
import base64
import binascii
import hashlib
import socket

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
TEXT, BINARY, CLOSE, PING, PONG = 0x1, 0x2, 0x8, 0x9, 0xA
READ_BYTES = 64 * 1024


class Refused(Exception):
    """The request is no valid handshake: the status of the plain HTTP answer, its text and its extra headers."""

    def __init__(self, status, message, headers=None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers or {}


class Failure(Exception):
    """The client broke a rule of the frames: the close code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def check_close(payload):
    """Raise Failure when the payload of a Close frame breaks RFC 6455 (5.5.1 and 7.4). A valid payload is empty, or
    a status code that a Close frame can hold and then a reason in UTF-8. A code below 1000, from 1004 to 1006, from
    1015 to 2999 or above 4999 is no such code."""
    if not payload:
        return
    code = int.from_bytes(payload[:2], 'big')
    if len(payload) < 2 or not (1000 <= code <= 1003 or 1007 <= code <= 1014 or 3000 <= code <= 4999):
        raise Failure(1002)
    try:
        payload[2:].decode('utf-8')
    except UnicodeDecodeError:
        raise Failure(1007) from None


def has_token(headers, name, token):
    return any(part.strip().lower() == token for value in headers.get_all(name) or [] for part in value.split(','))


def accept_value(handler):
    """The Sec-WebSocket-Accept value for the handshake headers of `handler`. Raises Refused."""
    headers = handler.headers
    if handler.request_version != 'HTTP/1.1':
        raise Refused(400, 'A WebSocket needs HTTP/1.1.')
    if not has_token(headers, 'Upgrade', 'websocket') or not has_token(headers, 'Connection', 'upgrade'):
        raise Refused(400, 'This address is a WebSocket: it needs the Upgrade and Connection headers.')
    if [value.strip() for value in headers.get_all('Sec-WebSocket-Version') or []] != ['13']:
        raise Refused(426, 'The WebSocket version must be 13.', {'Sec-WebSocket-Version': '13'})
    keys = [value.strip() for value in headers.get_all('Sec-WebSocket-Key') or []]
    try:
        valid = len(keys) == 1 and len(base64.b64decode(keys[0], validate=True)) == 16
    except (binascii.Error, ValueError):
        valid = False
    if not valid:
        raise Refused(400, 'The Sec-WebSocket-Key header is not valid.')
    return base64.b64encode(hashlib.sha1((keys[0] + GUID).encode('ascii')).digest()).decode('ascii')


def upgrade(handler, accept, limit, headers=None):
    """Answer 101 with no extension and return the WebSocket of this connection. `limit` is the largest payload of a
    client frame; `headers` go into the answer."""
    lines = ['HTTP/1.1 101 Switching Protocols', 'Upgrade: websocket', 'Connection: Upgrade',
             'Sec-WebSocket-Accept: ' + accept, *(f'{name}: {value}' for name, value in (headers or {}).items())]
    handler.close_connection = True
    sock = handler.connection
    sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1'))
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setblocking(False)
    # The bytes after the request that the buffered reader of the handler already holds are the first frames.
    return WebSocket(sock, handler.rfile.read1(READ_BYTES) or b'', limit)


class WebSocket:
    """The open connection. `closing`: this side sent its Close frame. `ended`: the peer is gone or the close
    handshake is complete, and no more bytes go either way."""

    def __init__(self, sock, data, limit):
        self.sock, self.limit = sock, limit
        self.inbox, self.outbox = bytearray(data), bytearray()
        self.closing = self.peer_closed = self.gone = False

    @property
    def ended(self):
        return self.gone or self.peer_closed and not self.outbox

    def queue(self, opcode, payload=b''):
        """Send one unmasked, whole frame; what the socket does not take now stays in `outbox`."""
        if self.closing or self.gone:
            return
        size = len(payload)
        if size < 126:
            head = bytes((0x80 | opcode, size))
        elif size < 65536:
            head = bytes((0x80 | opcode, 126)) + size.to_bytes(2, 'big')
        else:
            head = bytes((0x80 | opcode, 127)) + size.to_bytes(8, 'big')
        self.outbox += head + payload
        self.flush()

    def close(self, code=1000):
        """Send the Close frame, one time. The connection ends with the Close frame of the peer."""
        self.queue(CLOSE, code.to_bytes(2, 'big'))
        self.closing = True

    def shut(self):
        """End the connection now."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def flush(self):
        try:
            del self.outbox[:self.sock.send(self.outbox)]
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            self.gone = True
            self.inbox.clear()

    def receive(self):
        try:
            data = self.sock.recv(READ_BYTES)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b''
        if not data:
            self.gone = True
            self.inbox.clear()
        elif not (self.peer_closed or self.gone):
            self.inbox += data

    def frames(self):
        """Yield (TEXT or PONG, payload) for each whole frame of the bytes that came. A Ping and a Close get their
        answer here. A frame that breaks a rule closes the connection; what follows it is never read as a frame."""
        try:
            while not (self.peer_closed or self.gone):
                frame = self.frame()
                if frame is None:
                    return
                opcode, payload = frame
                if opcode == CLOSE:
                    self.peer_closed = True
                    self.inbox.clear()
                    self.close()
                elif not self.closing and opcode == PING:
                    self.queue(PONG, payload)
                elif not self.closing:
                    yield opcode, payload
        except Failure as failure:
            self.close(failure.code)
            # The place of the next frame is unknown now: do not wait for a Close frame of the peer.
            self.peer_closed = True
            self.inbox.clear()

    def frame(self):
        """(opcode, payload) of the first frame in `inbox`, or None while a part of it is missing. Raises Failure from
        the header, before the payload is there."""
        data = self.inbox
        if len(data) < 2:
            return None
        opcode, size, start = data[0] & 0x0F, data[1] & 0x7F, 2
        if opcode == BINARY:
            raise Failure(1003)
        whole, reserved, masked = data[0] & 0x80, data[0] & 0x70, data[1] & 0x80
        if opcode not in (TEXT, CLOSE, PING, PONG) or not whole or reserved or not masked:
            raise Failure(1002)
        if opcode != TEXT and size > 125:
            raise Failure(1002)
        if size > 125:
            start = 4 if size == 126 else 10
            if len(data) < start:
                return None
            size = int.from_bytes(data[2:start], 'big')
            # The shortest form of the length is the only valid one, and a 64-bit length has its highest bit at 0
            # (RFC 6455, section 5.2).
            if size < (126 if start == 4 else 65536) or size >> 63:
                raise Failure(1002)
        if size > self.limit:
            raise Failure(1009)
        end = start + 4 + size
        if len(data) < end:
            return None
        mask = (bytes(data[start:start + 4]) * (size // 4 + 1))[:size]
        payload = (int.from_bytes(data[start + 4:end], 'big') ^ int.from_bytes(mask, 'big')).to_bytes(size, 'big')
        del data[:end]
        if opcode == TEXT:
            try:
                payload.decode('utf-8')
            except UnicodeDecodeError:
                raise Failure(1007) from None
        elif opcode == CLOSE:
            check_close(payload)
        return opcode, payload

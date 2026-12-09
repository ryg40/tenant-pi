"""RFC 6455 for one accepted HTTP request: the handshake checks, the frames of a server and the close handshake.

A frame of the client is one masked, whole text frame, or a control frame. A binary frame, a fragmented frame, a
reserved bit (no extension is agreed) and a length above the limit end the connection, and the length counts before
any byte of the payload. The socket does not block: the owner of a WebSocket waits with select, calls `receive` and
`flush`, and takes each frame from `frames`. Python 3 standard library only.
"""
import base64
import binascii
import email.parser
import errno
import hashlib
import os
import secrets
import select
import socket
import time

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
TEXT, BINARY, CLOSE, PING, PONG = 0x1, 0x2, 0x8, 0x9, 0xA
READ_BYTES = 64 * 1024
HANDSHAKE_BYTES = 16 * 1024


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
    # A Unix socket (the serve host) has no TCP options.
    if sock.family != socket.AF_UNIX:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setblocking(False)
    # The bytes after the request that the buffered reader of the handler already holds are the first frames.
    return WebSocket(sock, handler.rfile.read1(READ_BYTES) or b'', limit)


def frame_size(payload_len, client=False):
    """Wire size in bytes of one WebSocket frame with `payload_len` bytes of payload."""
    head = 2 if payload_len < 126 else (4 if payload_len < 65536 else 10)
    return head + (4 if client else 0) + payload_len


def connect(host, port, path, limit, timeout=5, cancel_fd=None):
    """Open a client WebSocket to `ws://<host>:<port><path>` with no Origin header and Host `<host>:<port>`, an IPv6
    host in brackets. Uses one total handshake deadline of `timeout` seconds and aborts promptly when `cancel_fd`
    becomes readable. Raises OSError on transport errors or Refused on a bad handshake response."""
    deadline = time.monotonic() + timeout

    def remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('The upstream handshake timed out.')
        return left

    def check_cancel(readable=()):
        if cancel_fd is not None and cancel_fd in readable:
            raise OSError('The upstream handshake was cancelled.')

    if cancel_fd is not None:
        readable, _, _ = select.select([cancel_fd], [], [], 0)
        check_cancel(readable)

    sock = None
    last_error = None
    for family, socktype, proto, _, sockaddr in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        candidate = socket.socket(family, socktype, proto)
        try:
            candidate.setblocking(False)
            err = candidate.connect_ex(sockaddr)
            if err in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN):
                rlist = [cancel_fd] if cancel_fd is not None else []
                while True:
                    readable, writable, _ = select.select(rlist, [candidate], [], remaining())
                    check_cancel(readable)
                    if candidate in writable:
                        err = candidate.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        break
            if err == 0:
                sock = candidate
                break
            last_error = OSError(err, os.strerror(err))
            candidate.close()
        except BaseException:
            candidate.close()
            raise
    if sock is None:
        raise last_error or OSError('Could not connect to upstream.')

    try:
        key = base64.b64encode(secrets.token_bytes(16)).decode('ascii')
        expected = base64.b64encode(hashlib.sha1((key + GUID).encode('ascii')).digest()).decode('ascii')
        authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
        request = (f'GET {path} HTTP/1.1\r\n'
                   f'Host: {authority}\r\n'
                   'Upgrade: websocket\r\n'
                   'Connection: Upgrade\r\n'
                   'Sec-WebSocket-Version: 13\r\n'
                   f'Sec-WebSocket-Key: {key}\r\n\r\n').encode('ascii')
        view = memoryview(request)
        rlist = [cancel_fd] if cancel_fd is not None else []
        while view:
            readable, writable, _ = select.select(rlist, [sock], [], remaining())
            check_cancel(readable)
            if sock in writable:
                try:
                    sent = sock.send(view)
                except (BlockingIOError, InterruptedError):
                    continue
                if sent <= 0:
                    raise Refused(502, 'The upstream closed during the handshake.')
                view = view[sent:]
        buf = bytearray()
        reads = [sock, cancel_fd] if cancel_fd is not None else [sock]
        while b'\r\n\r\n' not in buf:
            if len(buf) >= HANDSHAKE_BYTES:
                raise Refused(502, 'The upstream handshake response is too large.')
            readable, _, _ = select.select(reads, [], [], remaining())
            check_cancel(readable)
            if sock in readable:
                try:
                    chunk = sock.recv(min(4096, HANDSHAKE_BYTES - len(buf)))
                except (BlockingIOError, InterruptedError):
                    continue
                if not chunk:
                    raise Refused(502, 'The upstream closed during the handshake.')
                buf += chunk
        head_bytes, _, rest = bytes(buf).partition(b'\r\n\r\n')
        status_line, _, header_bytes = head_bytes.partition(b'\r\n')
        parts = status_line.decode('latin-1').split(None, 2)
        if len(parts) < 2 or parts[0] != 'HTTP/1.1' or parts[1] != '101':
            raise Refused(502, 'The upstream refused the WebSocket upgrade.')
        headers = email.parser.BytesParser().parsebytes(header_bytes)
        if not has_token(headers, 'Upgrade', 'websocket') or not has_token(headers, 'Connection', 'upgrade'):
            raise Refused(502, 'The upstream handshake lacks Upgrade or Connection headers.')
        accepts = [value.strip() for value in headers.get_all('Sec-WebSocket-Accept') or []]
        if accepts != [expected]:
            raise Refused(502, 'The upstream Sec-WebSocket-Accept header does not match.')
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return WebSocket(sock, rest, limit, client=True)
    except BaseException:
        sock.close()
        raise


class WebSocket:
    """The open connection. `closing`: this side sent its Close frame. `ended`: the peer is gone or the close
    handshake is complete, and no more bytes go either way. With `client=True`, outgoing frames are masked and
    incoming frames must be unmasked (RFC 6455 client role)."""

    def __init__(self, sock, data, limit, client=False):
        self.sock, self.limit, self.client = sock, limit, client
        self.inbox, self.outbox = bytearray(data), bytearray()
        self.closing = self.peer_closed = self.gone = False
        self.defer_flush = False
        self.on_before_queue = None
        self.on_after_queue = None

    @property
    def ended(self):
        return self.gone or self.peer_closed and not self.outbox

    def encode_frame(self, opcode, payload=b''):
        """Encode one whole frame (masked in client role, unmasked in server role)."""
        size = len(payload)
        mask_bit = 0x80 if self.client else 0
        if size < 126:
            head = bytes((0x80 | opcode, mask_bit | size))
        elif size < 65536:
            head = bytes((0x80 | opcode, mask_bit | 126)) + size.to_bytes(2, 'big')
        else:
            head = bytes((0x80 | opcode, mask_bit | 127)) + size.to_bytes(8, 'big')
        if self.client:
            mask = secrets.token_bytes(4)
            if size:
                rep = (mask * (size // 4 + 1))[:size]
                body = (int.from_bytes(payload, 'big') ^ int.from_bytes(rep, 'big')).to_bytes(size, 'big')
            else:
                body = b''
            return head + mask + body
        return head + payload

    def try_send(self, data):
        """Attempt one nonblocking send of `data`. Returns bytes sent (>=0), or -1 if closing/gone/error."""
        if self.closing or self.gone:
            return -1
        try:
            sent = self.sock.send(data)
        except (BlockingIOError, InterruptedError):
            return 0
        except OSError:
            self.gone = True
            self.inbox.clear()
            return -1
        return sent if sent > 0 else 0

    def queue(self, opcode, payload=b'', *, check=True):
        """Send one whole frame (masked in client role, unmasked in server role); what the socket does not take now
        stays in `outbox`. Returns True when queued, False when closing/gone or refused by `on_before_queue`."""
        if self.closing or self.gone:
            return False
        wire = self.encode_frame(opcode, payload)
        reserved = False
        if check and self.on_before_queue is not None:
            if not self.on_before_queue(opcode, len(wire)):
                return False
            reserved = True
        try:
            self.outbox += wire
            if not self.defer_flush:
                self.flush()
        finally:
            if reserved and self.on_after_queue is not None:
                self.on_after_queue(len(wire), len(self.outbox))
        return True

    def close(self, code=1000, *, check=True):
        """Send the Close frame, one time. The connection ends with the Close frame of the peer."""
        self.queue(CLOSE, code.to_bytes(2, 'big'), check=check)
        self.closing = True

    def shut(self):
        """End the connection now."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def flush(self):
        if not self.outbox or self.gone:
            return 0
        try:
            sent = self.sock.send(self.outbox)
        except (BlockingIOError, InterruptedError):
            return 0
        except OSError:
            self.gone = True
            self.inbox.clear()
            return 0
        if sent > 0:
            del self.outbox[:sent]
            return sent
        return 0

    def receive(self):
        try:
            data = self.sock.recv(READ_BYTES)
        except (BlockingIOError, InterruptedError):
            return 0
        except OSError:
            data = b''
        if not data:
            self.gone = True
            self.inbox.clear()
            return 0
        if not (self.peer_closed or self.gone):
            self.inbox += data
            return len(data)
        return 0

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
        whole, reserved, masked = data[0] & 0x80, data[0] & 0x70, bool(data[1] & 0x80)
        if opcode not in (TEXT, CLOSE, PING, PONG) or not whole or reserved or masked == self.client:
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
        if self.client:
            end = start + size
            if len(data) < end:
                return None
            payload = bytes(data[start:end])
        else:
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

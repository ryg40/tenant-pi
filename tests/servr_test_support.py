"""Shared WebSocket and owner-rail test helpers for servr contract and chat tests."""
import base64
import hashlib
import json
import secrets
import socket
import threading

from tests.test_servr import serve_headers

TEXT, CLOSE = 0x1, 0x8
WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


def masked_text(payload):
    """One masked text frame of a client, with the length form that fits the payload."""
    size, mask = len(payload), secrets.token_bytes(4)
    if size < 126:
        head = bytes((0x80 | TEXT, 0x80 | size))
    elif size < 65536:
        head = bytes((0x80 | TEXT, 0x80 | 126)) + size.to_bytes(2, 'big')
    else:
        head = bytes((0x80 | TEXT, 0x80 | 127)) + size.to_bytes(8, 'big')
    return head + mask + bytes(byte ^ mask[at % 4] for at, byte in enumerate(payload))


def _ws_unmasked(opcode, payload=b''):
    size = len(payload)
    if size < 126:
        head = bytes((0x80 | opcode, size))
    elif size < 65536:
        head = bytes((0x80 | opcode, 126)) + size.to_bytes(2, 'big')
    else:
        head = bytes((0x80 | opcode, 127)) + size.to_bytes(8, 'big')
    return head + payload


class Client:
    """One raw WebSocket client: `status` and `headers` (lower-case names) of the handshake answer, then the frames
    of the server. `key` is the Sec-WebSocket-Key of the handshake. A field of `headers` replaces the default field
    of the same name (the Host fields and the fields of the handshake): the request has each name once."""

    def __init__(self, port, address, headers, host=None, path=None, unix=None, method='GET'):
        if unix:
            self.sock = socket.socket(socket.AF_UNIX)
            self.sock.settimeout(10)
            self.sock.connect(str(unix))
        else:
            self.sock = socket.create_connection(('127.0.0.1', port), timeout=10)
        target = path or f'/chat/ws/{address}'
        self.key = next((value for name, value in headers if name.lower() == 'sec-websocket-key'),
                        base64.b64encode(secrets.token_bytes(16)).decode())
        # On the Unix socket, the headers of `tailscale serve` for a Unix backend (serve_headers).
        fields = {**(serve_headers(host) if unix else {'Host': host or f'127.0.0.1:{port}'}),
                  'Upgrade': 'websocket', 'Connection': 'Upgrade', 'Sec-WebSocket-Version': '13',
                  'Sec-WebSocket-Key': self.key}
        own = {name.lower() for name, _ in headers}
        lines = [f'{method} {target} HTTP/1.1',
                 *(f'{name}: {value}' for name, value in fields.items() if name.lower() not in own)]
        lines += [f'{name}: {value}' for name, value in headers]
        self.sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        self.file = self.sock.makefile('rb')
        self.status = int(self.file.readline().split()[1])
        self.headers = {}
        while line := self.file.readline().strip():
            name, _, value = line.decode('latin-1').partition(':')
            self.headers[name.strip().lower()] = value.strip()

    def send(self, payload):
        """One masked text frame."""
        self.sock.sendall(masked_text(payload))

    def frame(self):
        """(opcode, payload) of the next frame, or None at the end of the connection."""
        head = self.file.read(2)
        if len(head) < 2:
            return None
        size = head[1]
        if size > 125:
            size = int.from_bytes(self.file.read(2 if size == 126 else 8), 'big')
        return head[0] & 0x0F, self.file.read(size)

    def texts(self, count=None):
        """The JSON objects of the next text frames: `count` of them, or all up to the Close frame."""
        found = []
        while count is None or len(found) < count:
            frame = self.frame()
            if frame is None or frame[0] == CLOSE:
                break
            if frame[0] == TEXT:
                found.append(json.loads(frame[1]))
        return found

    def close(self):
        self.file.close()
        self.sock.close()


class FakeRailProducer:
    """Minimal loopback A2UI WebSocket server enforcing the producer's Host, Origin and path gates."""

    def __init__(self, initial_messages):
        self.initial_messages = initial_messages
        self.lock = threading.Lock()
        self.sockets = []
        self.active = 0
        self.peak = 0
        self.connects = 0
        self.received = []
        self.handshakes = []
        self.stopped = False
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.port = self.srv.getsockname()[1]
        self.srv.listen(8)
        self.srv.settimeout(0.2)
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        while not self.stopped:
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        conn.settimeout(5)
        buf = bytearray()
        try:
            while b'\r\n\r\n' not in buf and len(buf) < 8192:
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close()
                    return
                buf += chunk
            head, _, rest = bytes(buf).partition(b'\r\n\r\n')
            lines = head.decode('latin-1').split('\r\n')
            parts = lines[0].split()
            path = parts[1] if len(parts) >= 2 else ''
            headers = {}
            for line in lines[1:]:
                if ':' in line:
                    k, v = line.split(':', 1)
                    headers[k.strip().lower()] = v.strip()
            with self.lock:
                self.handshakes.append((path, headers.get('host'), headers.get('origin')))
            if headers.get('host') != f'127.0.0.1:{self.port}' or 'origin' in headers:
                conn.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
                conn.close()
                return
            if path != '/a2ui':
                conn.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n')
                conn.close()
                return
            key = headers.get('sec-websocket-key', '')
            accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode('ascii')).digest()).decode('ascii')
            conn.sendall((f'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode('ascii'))
            with self.lock:
                self.connects += 1
                self.active += 1
                self.peak = max(self.peak, self.active)
                self.sockets.append(conn)
            if self.initial_messages:
                conn.sendall(_ws_unmasked(TEXT, json.dumps(self.initial_messages).encode('utf-8')))
            inbox = bytearray(rest)
            conn.settimeout(0.2)
            while not self.stopped:
                while len(inbox) >= 2:
                    opcode = inbox[0] & 0x0F
                    size = inbox[1] & 0x7F
                    start = 2
                    if size == 126:
                        if len(inbox) < 4:
                            break
                        size = int.from_bytes(inbox[2:4], 'big')
                        start = 4
                    elif size == 127:
                        if len(inbox) < 10:
                            break
                        size = int.from_bytes(inbox[2:10], 'big')
                        start = 10
                    end = start + 4 + size
                    if len(inbox) < end:
                        break
                    mask = inbox[start:start + 4]
                    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(inbox[start + 4:end]))
                    del inbox[:end]
                    if opcode == 0x9:
                        conn.sendall(_ws_unmasked(0xA, payload))
                    elif opcode == CLOSE:
                        return
                    elif opcode == TEXT:
                        with self.lock:
                            self.received.append(payload.decode('utf-8'))
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                inbox += chunk
        except OSError:
            pass
        finally:
            with self.lock:
                if conn in self.sockets:
                    self.sockets.remove(conn)
                    self.active -= 1
            try:
                conn.close()
            except OSError:
                pass

    def broadcast(self, messages):
        frame = _ws_unmasked(TEXT, json.dumps(messages).encode('utf-8'))
        with self.lock:
            targets = list(self.sockets)
        for conn in targets:
            try:
                conn.sendall(frame)
            except OSError:
                pass

    def drop_all(self):
        with self.lock:
            targets = list(self.sockets)
        for conn in targets:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        self.stopped = True
        self.drop_all()
        try:
            self.srv.close()
        except OSError:
            pass

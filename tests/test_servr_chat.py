"""The WebSocket of a chat page of servr, with a fake chat bridge on the PATH of the server: a refused handshake starts
no bridge; a line above the limit ends the bridge and goes to no page; the bridge ends when its socket ends; a fifth
socket is refused and a closed one frees its place; a frame that names a length above the limit closes the socket and
reaches no bridge; a Close frame with a payload of one byte, and a 64-bit length with its highest bit set, get the
close code 1002; a frame that is no command
reaches no bridge; a socket whose login session ends closes at the next ping, and a command after the end reaches no
bridge. The list page answers also when the list of the bridge never ends. After the Close frame of the page, no
waiting command reaches the bridge. The thread page turns HTML in the text of a message into text, not into an
element."""
import base64
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from tests.test_servr import Scratch, request, signed
from tests.test_servr_login import cookie_of, log_in, stored_key

FAKE = Path(__file__).with_name('fake_chat_bridge.py')
WEB = Path(__file__).resolve().parents[1] / 'packages/servr/server/web'
# The Markdown step of the thread page (web/chat-markdown.js) with the vendored marked, in Node: argv is the web
# folder and the text of a message; the output is the HTML that the page puts into the thread.
RENDER = """
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const [web, text] = process.argv.slice(1);
const marked = createRequire(`${web}/`)("./vendor/marked.umd.js");
const { markdownHtml } = await import(pathToFileURL(`${web}/chat-markdown.js`).href);
process.stdout.write(markdownHtml(marked, text));
"""
TEXT, CLOSE = 0x1, 0x8


class Client:
    """One raw WebSocket client: `status` of the handshake answer, then the frames of the server."""

    def __init__(self, port, address, headers):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=10)
        lines = [f'GET /chat/ws/{address} HTTP/1.1', f'Host: 127.0.0.1:{port}', 'Upgrade: websocket',
                 'Connection: Upgrade', 'Sec-WebSocket-Version: 13',
                 'Sec-WebSocket-Key: ' + base64.b64encode(secrets.token_bytes(16)).decode()]
        lines += [f'{name}: {value}' for name, value in headers]
        self.sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        self.file = self.sock.makefile('rb')
        self.status = int(self.file.readline().split()[1])
        while self.file.readline().strip():
            pass

    def send(self, payload):
        """One masked text frame."""
        size, mask = len(payload), secrets.token_bytes(4)
        if size < 126:
            head = bytes((0x80 | TEXT, 0x80 | size))
        elif size < 65536:
            head = bytes((0x80 | TEXT, 0x80 | 126)) + size.to_bytes(2, 'big')
        else:
            head = bytes((0x80 | TEXT, 0x80 | 127)) + size.to_bytes(8, 'big')
        self.sock.sendall(head + mask + bytes(byte ^ mask[at % 4] for at, byte in enumerate(payload)))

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


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class ChatSocketTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Scratch(self)
        self.port = self.scratch.port
        tools = self.scratch.base / 'tools'
        tools.mkdir()
        program = tools / 'herdr-chat-bridge'
        program.write_text(f'#!{sys.executable}\n' + FAKE.read_text())
        program.chmod(0o755)
        self.tools = tools
        self.scratch.env['PATH'] = f'{tools}:' + self.scratch.env['PATH']
        self.scratch.servr_ok('start')
        self.session = ('Cookie', cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1]))
        self.origin = ('Origin', f'http://127.0.0.1:{self.port}')

    def client(self, address, *headers):
        client = Client(self.port, address, headers or (self.session, self.origin))
        self.addCleanup(client.close)
        return client

    def open(self, address):
        """A client whose bridge runs: both hello frames came."""
        client = self.client(address)
        self.assertEqual(101, client.status)
        self.assertEqual(['servr.hello', 'hello'], [frame['type'] for frame in client.texts(2)])
        return client

    def pids(self, name):
        path = self.tools / name
        return [int(pid) for pid in path.read_text().split()] if path.exists() else []

    def starts(self):
        """The process ID of each started bridge."""
        return self.pids('starts')

    def lines(self):
        """The lines that the bridges got on their input."""
        path = self.tools / 'lines'
        return path.read_bytes().splitlines() if path.exists() else []

    def wait(self, check, seconds=10):
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, 'the event did not come')
            time.sleep(0.05)

    def test_a_handshake_with_no_session_or_a_wrong_origin_is_refused_and_starts_no_bridge(self):
        foreign = ('Origin', 'http://' + 'example' + '.invalid')
        other_port = ('Origin', f'http://127.0.0.1:{self.port - 1}')
        token = next(iter(signed(self.port, {}).items()))
        for expected, headers in ((401, (self.origin,)), (401, (foreign,)), (401, (token, self.origin)),
                                  (403, (self.session,)), (403, (self.session, foreign)),
                                  (403, (self.session, other_port))):
            with self.subTest(expected=expected, headers=[name for name, _ in headers]):
                self.assertEqual(expected, self.client('t1', *headers).status)
        self.open('t1')
        self.assertEqual(1, len(self.starts()))

    def test_a_line_above_the_limit_ends_the_bridge_and_goes_to_no_page(self):
        client = self.open('long')
        frames = client.texts()
        self.assertEqual([('message', 2), ('servr.closed', None)],
                         [(frame['type'], frame.get('seq')) for frame in frames])
        self.assertEqual('line_too_long', frames[-1]['reason'])
        self.wait(lambda: gone(self.starts()[0]))

    def test_the_bridge_ends_when_its_socket_ends_also_a_bridge_that_ignores_the_end_of_its_input(self):
        for address in ('t1', 'stuck'):
            with self.subTest(address=address):
                client = self.open(address)
                client.close()
                pid = self.starts()[-1]
                self.wait(lambda: gone(pid))
                # The normal bridge saw the end of its input; the other one was killed.
                self.assertEqual(address == 't1', pid in self.pids('ends'))

    def test_a_fifth_socket_is_refused_with_no_bridge_and_a_closed_socket_frees_its_place(self):
        clients = [self.open(f't{n}') for n in range(4)]
        self.assertEqual(503, self.client('t5').status)
        self.assertEqual(4, len(self.starts()))
        clients[0].close()
        self.wait(lambda: self.client('t6').status == 101)
        self.wait(lambda: len(self.starts()) == 5)

    def test_a_frame_that_names_a_length_above_the_limit_closes_the_socket(self):
        client = self.open('t1')
        # The header, a zero mask and the start of a command: the server must not wait for the rest of the payload,
        # and no byte of it reaches the bridge.
        client.sock.sendall(bytes((0x80 | TEXT, 0x80 | 127)) + (64 * 1024 + 1).to_bytes(8, 'big') + bytes(4)
                            + b'{"type":"turn.stop","id":"s1"}')
        self.assertEqual(CLOSE, client.frame()[0])
        self.assertIsNone(client.frame())
        self.wait(lambda: gone(self.starts()[0]))
        self.assertEqual([], self.lines())

    def test_a_close_frame_with_a_payload_of_one_byte_gets_the_close_code_1002(self):
        client = self.open('t1')
        # A zero mask and one byte: a Close payload is empty or starts with a status code of two bytes.
        client.sock.sendall(bytes((0x80 | CLOSE, 0x80 | 1)) + bytes(4) + b'\x03')
        self.assertEqual((CLOSE, (1002).to_bytes(2, 'big')), client.frame())

    def test_a_64_bit_length_with_its_highest_bit_set_gets_the_close_code_1002(self):
        client = self.open('t1')
        # The highest bit makes the length invalid: a protocol error (1002), not a frame that is too big (1009).
        client.sock.sendall(bytes((0x80 | TEXT, 0x80 | 127)) + (1 << 63).to_bytes(8, 'big') + bytes(4))
        self.assertEqual((CLOSE, (1002).to_bytes(2, 'big')), client.frame())

    def test_a_frame_that_is_no_command_reaches_no_bridge_and_the_page_gets_an_error_frame(self):
        client = self.open('t1')
        stop = b'{"type":"turn.stop","id":"s1"}'
        # Another type, no JSON object, and a raw line end, which would make two lines of the bridge.
        for frame in (b'{"type":"turn.other","id":"o1"}', b'["turn.stop"]', b'{"type":"turn.stop",\n"id":"s2"}'):
            client.send(frame)
            self.assertEqual('servr.error', client.texts(1)[0]['type'])
        client.send(stop)
        self.wait(lambda: self.lines())
        self.assertEqual([stop], self.lines())

    def test_a_socket_whose_login_session_ends_closes_at_the_next_ping(self):
        # A short ping time through the test seam, and a new login of the new server run.
        self.scratch.servr_ok('off')
        self.scratch.env['SERVR_CHAT_PING_SECONDS'] = '0.2'
        self.scratch.servr_ok('start')
        self.session = ('Cookie', cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1]))
        # One socket stays idle; the other one sends a valid command after the logout.
        idle, sender = self.open('t1'), self.open('t2')
        status, _, _ = request(self.port, '/logout', headers=dict([self.session]), token=False)
        self.assertEqual(303, status)
        sender.send(b'{"type":"turn.stop","id":"s1"}')
        for client in (idle, sender):
            frames = client.texts()
            self.assertEqual(('servr.closed', 'session_end'), (frames[-1]['type'], frames[-1]['reason']))
        for pid in self.starts():
            self.wait(lambda: gone(pid))
        self.assertEqual([], self.lines())

    def test_the_list_page_answers_with_the_failure_line_when_the_list_of_the_bridge_never_ends(self):
        # The request has a limit of 10 seconds; the fake list would need 60.
        status, _, body = request(self.port, '/chat', headers=dict([self.session]), token=False)
        self.assertEqual(200, status)
        self.assertIn(b'id="failure"', body)
        self.wait(lambda: gone(self.pids('lists')[0]))


class SessionTurnTests(unittest.TestCase):
    """One turn of chat_front.Session in this process, with a socket pair as the page and a pipe as the input of the
    bridge."""

    def test_no_waiting_byte_goes_to_the_bridge_after_the_close_frame_of_the_page(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        # The two settings hold only for the import of the server modules.
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
            import websocket
        page, sock = socket.socketpair()
        read_end, write_end = os.pipe()
        output, writer = os.pipe()  # the bridge keeps its output open
        for end in (page, sock):
            self.addCleanup(end.close)
        for fd in (read_end, writer):
            self.addCleanup(os.close, fd)
        sock.setblocking(False)
        os.set_blocking(read_end, False)
        os.set_blocking(write_end, False)
        child = types.SimpleNamespace(stdin=open(write_end, 'wb', buffering=0), stdout=open(output, 'rb', buffering=0),
                                      poll=lambda: None)
        self.addCleanup(child.stdin.close)
        self.addCleanup(child.stdout.close)
        session = chat_front.Session('t1', chat_front.Chats(lambda line: None), lambda: True)
        session.ws, session.child = websocket.WebSocket(sock, b'', chat_front.FRAME_BYTES), child
        session.every, session.pong_at = chat_front.PING_SECONDS, time.monotonic()
        session.ping_at = session.pong_at + session.every
        # A full pipe and a waiting command; then the pipe has room again when the Close frame of the page comes.
        filled = 0
        try:
            while True:
                filled += os.write(write_end, bytes(65536))
        except BlockingIOError:
            pass
        session.input += b'{"type":"turn.stop","id":"w1"}\n'
        freed = len(os.read(read_end, 16384))
        page.sendall(bytes((0x80 | CLOSE, 0x80 | 2)) + bytes(4) + (1000).to_bytes(2, 'big'))
        session.turn()
        self.assertTrue(session.ws.peer_closed)
        left = 0
        try:
            while chunk := os.read(read_end, 65536):
                left += len(chunk)
        except BlockingIOError:
            pass
        self.assertEqual(filled - freed, left)


class Elements(HTMLParser):
    """The elements, the addresses of the links and the text that a browser makes of a piece of HTML."""

    def __init__(self):
        super().__init__()
        self.tags, self.hrefs, self.text = set(), [], ''

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        if tag == 'a':
            self.hrefs.append(dict(attrs).get('href') or '')

    def handle_data(self, data):
        self.text += data


class MessageTextTests(unittest.TestCase):
    def test_html_in_the_text_of_a_message_becomes_text_and_no_element(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        image, script = '<img src=x onerror=alert(1)>', '<script>alert(1)</script>'
        text = (f'Look: {image} and <b>bold</b>\n\n{script}\n\n[a link](javascript:alert(1)) ![a picture](x)'
                ' [a written link](&#106;avascript:alert(1))')
        result = subprocess.run([node, '--no-warnings', '--input-type=module', '-e', RENDER, str(WEB), text],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(0, result.returncode, result.stderr)
        page = Elements()
        page.feed(result.stdout)
        page.close()
        # The tags of the text are text, and no link runs a script, also when a reference writes its address.
        self.assertFalse({'img', 'script', 'b'} & page.tags)
        for href in page.hrefs:
            self.assertFalse(''.join(ch for ch in href if ch > ' ').lower().startswith('javascript'), href)
        for part in (image, script, '<b>bold</b>'):
            self.assertIn(part, page.text)


if __name__ == '__main__':
    unittest.main()
